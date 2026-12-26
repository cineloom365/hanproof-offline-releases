"""HTML 排版导出与白名单 XSS 净化单元测试。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.main import AppState, create_app
from app.parsers.exporter import build_standalone_html, export_document, sanitize_html_fragment
from app.storage.config_manager import ConfigManager
from app.storage.sqlite_repo import SQLiteRepository


def test_sanitize_html_fragment_strips_scripts_and_unsafe_urls() -> None:
    dirty = (
        '<h1 style="color: #dc2626; background-image: url(https://evil.test/x.png);" onclick="alert(1)">标题</h1>'
        '<script>alert("xss")</script>'
        '<iframe src="https://evil.test"></iframe>'
        '<p><a href="javascript:alert(1)">坏链接</a> '
        '<a href="https://example.com/a">好链接</a> '
        '<span style="font-size: 18px; background-color: #fef08a;">高亮</span></p>'
        '<hr><p>###NextPage###</p>'
    )
    clean = sanitize_html_fragment(dirty)
    assert "<script" not in clean.lower()
    assert "alert(" not in clean.lower()
    assert "<iframe" not in clean.lower()
    assert "onclick" not in clean.lower()
    assert "javascript:" not in clean.lower()
    assert "evil.test" not in clean.lower()
    assert 'style="color: #dc2626"' in clean
    assert 'href="https://example.com/a" target="_blank" rel="noopener noreferrer"' in clean
    assert 'style="font-size: 18px; background-color: #fef08a"' in clean
    assert "<hr />" in clean
    assert "###NextPage###" in clean


def test_export_standalone_html_no_watermark(tmp_path: Path) -> None:
    out_file = tmp_path / "article_排版版.html"
    count = export_document(
        format_name="html",
        target_path=out_file,
        blocks=[],
        html_content='<p><strong>加粗</strong>与<span style="color:#2563eb;">蓝色</span></p><script>bad()</script>',
    )
    assert count == 1
    content = out_file.read_text(encoding="utf-8")
    assert "<!DOCTYPE html>" in content
    assert "<strong>加粗</strong>" in content
    assert "color: #2563eb" in content
    assert "<script" not in content.lower()
    assert "未激活" not in content
    assert build_standalone_html("<p>测试</p>", "标题<script>").count("<script") == 0


def test_api_export_html_without_doc_id(tmp_path: Path) -> None:
    cfg = ConfigManager(data_dir=tmp_path / "data")
    repo = SQLiteRepository(tmp_path / "data" / "custom_dict.db")
    app = create_app(AppState(config_manager=cfg, repo=repo), session_token="tok", auto_load_model=False)
    client = TestClient(app)

    out_file = tmp_path / "draft_排版版.html"
    resp = client.post(
        "/api/v1/doc/export",
        headers={"X-Local-Token": "tok"},
        json={
            "target_path": str(out_file),
            "format": "html",
            "export_mode": "html",
            "html_content": '<h2>小标题</h2><ul><li>第一项</li></ul><img src=x onerror=alert(1)>',
        },
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["success"] is True
    saved = out_file.read_text(encoding="utf-8")
    assert "<h2>小标题</h2>" in saved
    assert "<ul><li>第一项</li></ul>" in saved
    assert "onerror" not in saved.lower()
    assert "<img" not in saved.lower()
