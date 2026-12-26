"""Phase 2 完整测试：Word Run 级替换与原生批注、双向简繁 6 预设、保护与混用扫描、SQLite 5 表及全量 REST API。"""

from __future__ import annotations

import zipfile
from pathlib import Path

from docx import Document
from docx.shared import RGBColor
from fastapi.testclient import TestClient

from app.activation.hash_verifier import compute_key_hash
from app.converter.mixed_scanner import MixedScriptScanner
from app.converter.opencc_bidirectional import BidirectionalConverter
from app.main import AppState, create_app
from app.parsers.docx_parser import export_docx_with_edits, parse_docx_file
from app.parsers.md_parser import parse_md_text
from app.parsers.txt_parser import parse_txt_text
from app.storage.config_manager import ConfigManager
from app.storage.sqlite_repo import SQLiteRepository


def test_docx_run_level_replace_and_native_comments(tmp_path: Path) -> None:
    src = tmp_path / "sample.docx"
    doc = Document()
    p = doc.add_paragraph()
    r1 = p.add_run("这里有")
    r2 = p.add_run("散部")
    r2.bold = True
    r2.font.color.rgb = RGBColor(0xE5, 0x39, 0x35)
    r3 = p.add_run("错字。")

    table = doc.add_table(rows=1, cols=1)
    tp = table.cell(0, 0).paragraphs[0]
    tr = tp.add_run("表格内有電映。")
    tr.italic = True
    doc.save(str(src))

    parsed = parse_docx_file(src)
    assert len(parsed.blocks) == 2
    assert "散部" in parsed.blocks[0].check_text
    assert "電映" in parsed.blocks[1].check_text

    # 1. 原生批注导出（不破坏正文与样式，不含水印）
    commented = tmp_path / "sample_校对版.docx"
    count = export_docx_with_edits(
        source_path=src,
        target_path=commented,
        edits_by_block={
            0: [{"start": 3, "end": 5, "original": "散部", "suggested": "散步", "note": "同音字误用"}],
        },
        export_mode="comment",
    )
    assert count == 1
    with zipfile.ZipFile(commented) as zf:
        assert "word/comments.xml" in zf.namelist()
        xml = zf.read("word/comments.xml").decode("utf-8")
        assert "散步" in xml
        assert "未激活" not in xml
    d_comment = Document(str(commented))
    assert d_comment.paragraphs[0].text == "这里有散部错字。"
    assert d_comment.paragraphs[0].runs[1].bold is True

    # 2. Run 级直接替换（保留加粗/变色/斜体）
    replaced = tmp_path / "sample_替换版.docx"
    export_docx_with_edits(
        source_path=src,
        target_path=replaced,
        edits_by_block={
            0: [{"start": 3, "end": 5, "replacement": "散步"}],
            1: [{"start": 4, "end": 6, "replacement": "电影"}],
        },
        export_mode="replace",
    )
    d_rep = Document(str(replaced))
    assert d_rep.paragraphs[0].text == "这里有散步错字。"
    assert d_rep.paragraphs[0].runs[1].bold is True
    assert d_rep.paragraphs[0].runs[1].font.color.rgb == RGBColor(0xE5, 0x39, 0x35)
    assert d_rep.tables[0].cell(0, 0).paragraphs[0].text == "表格内有电影。"
    assert d_rep.tables[0].cell(0, 0).paragraphs[0].runs[0].italic is True


def test_bidirectional_t2s_and_s2t_all_presets() -> None:
    conv = BidirectionalConverter()

    # --- 繁转简：台湾（含地区词 + 专名保护 + 日文隔离）---
    tw_text = "軟體、硬碟、記憶體、滑鼠、乾坤、著作、慰藉、覆蓋、於先生、東京のソフト"
    tw_doc = parse_txt_text(tw_text)
    res_tw = conv.convert_blocks([b.to_dict() for b in tw_doc.blocks], direction="t2s", rule="tw2s")
    out_tw = res_tw["target_blocks"][0]["raw_text"]
    assert res_tw["html_lang"] == "zh-CN"
    for expect in ("软件", "硬盘", "内存", "鼠标", "乾坤", "著作", "慰藉", "覆盖", "於先生", "東京のソフト"):
        assert expect in out_tw, f"tw2s 缺少 {expect}: {out_tw}"
    assert any(it["type"] == "regional_term" and it["original"] == "軟體" and it["suggested"] == "软件" for it in res_tw["review_items"])
    assert any(it["type"] == "protected_term" and it["original"] == "乾坤" for it in res_tw["review_items"])

    # --- 繁转简：香港 ---
    hk_text = "私隱、網誌、單車、打印機"
    hk_doc = parse_txt_text(hk_text)
    res_hk = conv.convert_blocks([b.to_dict() for b in hk_doc.blocks], direction="t2s", rule="hk2s")
    out_hk = res_hk["target_blocks"][0]["raw_text"]
    for expect in ("隐私", "博客", "自行车", "打印机"):
        assert expect in out_hk, f"hk2s 缺少 {expect}: {out_hk}"

    # --- 繁转简：通用繁体（零地区词替换）---
    gen_doc = parse_txt_text("軟體、私隱")
    res_gen = conv.convert_blocks([b.to_dict() for b in gen_doc.blocks], direction="t2s", rule="t2s")
    assert res_gen["target_blocks"][0]["raw_text"] == "软体、私隐"
    assert not any(it["type"] == "regional_term" for it in res_gen["review_items"])

    # --- 简转繁：台湾 / 香港 / 通用繁体 + 一简多繁 + 姓氏保护 + Markdown 隔离 ---
    sc_md = "里面有**软件**、隐私、博客、范仲淹、姜子牙、发、江干与<!-- noconv -->简体保留<!-- /noconv -->。"
    sc_doc = parse_md_text(sc_md)
    res_s2tw = conv.convert_blocks([b.to_dict() for b in sc_doc.blocks], direction="s2t", rule="s2tw")
    out_s2tw = res_s2tw["target_blocks"][0]["raw_text"]
    assert res_s2tw["html_lang"] == "zh-TW"
    assert "裡面" in out_s2tw
    assert "**軟體**" in out_s2tw
    assert "范仲淹" in out_s2tw and "姜子牙" in out_s2tw
    assert "<!-- noconv -->简体保留<!-- /noconv -->" in out_s2tw
    assert any(it["type"] == "one_to_many" and it["original"] == "发" and len(it["candidates"]) >= 2 for it in res_s2tw["review_items"])

    res_s2hk = conv.convert_blocks([b.to_dict() for b in sc_doc.blocks], direction="s2t", rule="s2hk")
    out_s2hk = res_s2hk["target_blocks"][0]["raw_text"]
    assert res_s2hk["html_lang"] == "zh-HK"
    assert "裏面" in out_s2hk
    assert "私隱" in out_s2hk
    assert "網誌" in out_s2hk

    res_s2t = conv.convert_blocks([b.to_dict() for b in sc_doc.blocks], direction="s2t", rule="s2t")
    assert res_s2t["html_lang"] == "zh-Hant"
    assert "**軟件**" in res_s2t["target_blocks"][0]["raw_text"]
    assert not any(it["type"] == "regional_term" for it in res_s2t["review_items"])


def test_mixed_script_scanner() -> None:
    scanner = MixedScriptScanner()
    # 简转繁后残留 3 个孤立简体字：国 / 语 / 学
    doc_s2t = parse_txt_text("這是一段測試，裡面殘留了国语学三個簡體字。")
    scan_res = scanner.scan_blocks([b.to_dict() for b in doc_s2t.blocks], direction="s2t", rule="s2tw")
    assert scan_res["mixed_count"] == 3
    chars = {item["original"] for item in scan_res["residual_items"]}
    assert chars == {"国", "语", "学"}


def test_sqlite_five_tables_and_full_api(tmp_path: Path) -> None:
    cfg = ConfigManager(data_dir=tmp_path)
    repo = SQLiteRepository(db_path=tmp_path / "custom_dict.db")
    assert set(repo.list_tables()) == {
        "whitelist_terms",
        "custom_typos",
        "convert_protected_terms",
        "convert_regional_overrides",
        "feedback_logs",
    }

    # 测试词库 CRUD 与导入导出
    repo.add_whitelist("极客专名", "name")
    repo.upsert_custom_typo("错词甲", "正词甲")
    repo.upsert_protected_term("自定义品牌", "自定义品牌", "all", "all", "brand")
    repo.upsert_regional_override("软件", "軟件", "s2t", "tw", "keep_original")
    exported = repo.export_all_dicts()
    repo.reset_to_builtin_defaults()
    assert repo.list_whitelist() == []
    repo.import_all_dicts(exported)
    assert any(r["term"] == "极客专名" for r in repo.list_whitelist())

    # 全量 REST API 集成验证（含离线激活容错：空格/换行/小写）
    test_code = "SC-7K#M-P2@4-cineloom365.com"
    state = AppState(config_manager=cfg, repo=repo, hash_pool={compute_key_hash(test_code)})
    state.opencc_ready = True
    app = create_app(state=state, session_token="tok", auto_load_model=False)
    client = TestClient(app)
    headers = {"X-Local-Token": "tok"}

    # 激活状态与容错校验 + Tauri 跨源预检（OPTIONS + X-Local-Token）
    r_pre = client.options(
        "/api/v1/doc/parse",
        headers={
            "Origin": "http://tauri.localhost",
            "Access-Control-Request-Method": "POST",
            "Access-Control-Request-Headers": "content-type,x-local-token",
        },
    )
    assert r_pre.status_code == 200
    assert r_pre.headers.get("access-control-allow-origin") == "http://tauri.localhost"

    # 外部网页源绝不放行 CORS
    r_ext = client.options(
        "/api/v1/doc/parse",
        headers={
            "Origin": "https://evil.example.com",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert r_ext.headers.get("access-control-allow-origin") is None

    st0 = client.get("/api/v1/activation/status", headers=headers).json()
    assert st0["is_activated"] is False and st0["should_show_modal"] is True
    bad = client.post("/api/v1/activation/verify", json={"action": "verify", "license_key": "WRONG"}, headers=headers).json()
    assert bad["success"] is False
    ok = client.post(
        "/api/v1/activation/verify",
        json={"action": "verify", "license_key": "  sc-7k#m-p2@4 -cineloom365.com  "},
        headers=headers,
    ).json()
    assert ok["success"] is True and ok["is_activated"] is True

    # 设置读写
    r_set = client.put("/api/v1/settings", json={"ui_language": "zh-HK", "theme": "dark", "font_size": 18}, headers=headers)
    assert r_set.status_code == 200
    assert r_set.json()["settings_obj"]["ui_language"] == "zh-HK"

    # 解析 -> 转换 -> 混用扫描 -> 导出 TXT
    r_parse = client.post("/api/v1/doc/parse", json={"raw_content": "软件与里面", "format": "txt"}, headers=headers)
    assert r_parse.status_code == 200
    doc_data = r_parse.json()

    r_conv = client.post(
        "/api/v1/convert/run",
        json={"doc_id": doc_data["doc_id"], "direction": "s2t", "rule": "s2tw"},
        headers=headers,
    )
    assert r_conv.status_code == 200
    tgt_blocks = r_conv.json()["target_blocks"]
    # 由于上面把「软件」在 tw 覆盖为 keep_original，转换结果保持字形「軟件」
    assert "軟件" in tgt_blocks[0]["raw_text"]
    assert "裡面" in tgt_blocks[0]["raw_text"]

    r_mix = client.post(
        "/api/v1/convert/check-mixed",
        json={"current_blocks": tgt_blocks, "direction": "s2t", "rule": "s2tw"},
        headers=headers,
    )
    assert r_mix.status_code == 200 and r_mix.json()["mixed_count"] == 0

    out_txt = tmp_path / "exported_繁体版.txt"
    r_exp = client.post(
        "/api/v1/doc/export",
        json={
            "doc_id": doc_data["doc_id"],
            "target_path": str(out_txt),
            "converted_blocks": tgt_blocks,
            "export_mode": "s2t",
        },
        headers=headers,
    )
    assert r_exp.status_code == 200 and out_txt.is_file()
    assert "未激活" not in out_txt.read_text(encoding="utf-8")

    # 手动更新检查（传入非 HTTPS 地址，验证离线安全拦截且不发网络请求）
    r_upd = client.post("/api/v1/update/check", json={"custom_url": "http://example.invalid/updates.json"}, headers=headers)
    assert r_upd.status_code == 200 and r_upd.json()["has_app_update"] is False
