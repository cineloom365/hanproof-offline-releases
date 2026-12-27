"""公开源码快照与 GitHub Releases 发行仓库更新检查单元测试。"""

from __future__ import annotations

import json
import sys
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.activation.hash_verifier import (
    ABOUT_BLOG_URL,
    GITHUB_REPO_URL,
    ONBOARD_BLOG_URL,
    RELEASES_REPO_URL,
    TUTORIAL_URL,
)
from app.updater import github_updater

EXPECTED_PUBLIC_REPO = "https://github.com/cineloom365/hanproof-offline-releases"
EXPECTED_ACT_URL = "https://cineloom365.com/articledetail.html?slug=hanproof-offline-chinese-typo-checker"
EXPECTED_GUIDE_URL = "https://cineloom365.com/articledetail.html?slug=hanproof-offline-guide"
REPO_ROOT = Path(__file__).resolve().parents[2]


def _mock_urlopen_json(payload: dict):
    resp = MagicMock()
    resp.read.return_value = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


def test_repo_urls_unified_to_public_releases_repo():
    assert GITHUB_REPO_URL == EXPECTED_PUBLIC_REPO
    assert RELEASES_REPO_URL == EXPECTED_PUBLIC_REPO
    assert github_updater.DEFAULT_RELEASES_PAGE_URL == f"{EXPECTED_PUBLIC_REPO}/releases/latest"
    assert (
        github_updater.DEFAULT_UPDATES_URL
        == f"{EXPECTED_PUBLIC_REPO}/releases/latest/download/updates.json"
    )


def test_blog_and_tutorial_urls():
    assert ONBOARD_BLOG_URL == EXPECTED_ACT_URL
    assert ABOUT_BLOG_URL == EXPECTED_ACT_URL
    assert TUTORIAL_URL == EXPECTED_GUIDE_URL


def test_check_for_update_newer_version():
    payload = {
        "app": {
            "version": "v1.1.2",
            "notes": "正式版本 v1.1.2：修复若干问题。",
            "download_url": f"{EXPECTED_PUBLIC_REPO}/releases/latest",
        }
    }
    with patch("urllib.request.urlopen", return_value=_mock_urlopen_json(payload)):
        res = github_updater.check_for_update()
    assert res["has_app_update"] is True
    assert res["current_version"] == "1.1.1"
    assert res["message"] == "发现新版本 v1.1.2"
    assert res["app_info"]["notes"] == "正式版本 v1.1.2：修复若干问题。"
    assert res["app_info"]["download_url"] == f"{EXPECTED_PUBLIC_REPO}/releases/latest"


def test_check_for_update_same_and_older_version():
    for ver in ("1.1.1", "1.1.0"):
        payload = {"app": {"version": ver, "notes": "非更新版本"}}
        with patch("urllib.request.urlopen", return_value=_mock_urlopen_json(payload)):
            res = github_updater.check_for_update()
        assert res["has_app_update"] is False
        assert res["message"] == "当前已是最新版本"


def test_check_for_update_sanitizes_unsafe_or_missing_download_url():
    for bad_url in ("http://example.com/evil.exe", "javascript:alert(1)", "", None):
        app_entry = {"version": "1.1.3", "notes": "回退校验"}
        if bad_url is not None:
            app_entry["download_url"] = bad_url
        with patch("urllib.request.urlopen", return_value=_mock_urlopen_json({"app": app_entry})):
            res = github_updater.check_for_update()
        assert res["has_app_update"] is True
        assert res["app_info"]["download_url"] == github_updater.DEFAULT_RELEASES_PAGE_URL


def test_check_for_update_handles_non_https_and_network_errors():
    res_http = github_updater.check_for_update(custom_url="http://example.com/updates.json")
    assert res_http["has_app_update"] is False
    assert "HTTPS" in res_http["message"]

    with patch("urllib.request.urlopen", side_effect=urllib.error.URLError("offline")):
        res_err = github_updater.check_for_update()
    assert res_err["has_app_update"] is False
    assert "无法读取更新索引" in res_err["message"]


def test_check_for_update_handles_invalid_payload():
    with patch("urllib.request.urlopen", return_value=_mock_urlopen_json({"wrong": {}})):
        res = github_updater.check_for_update()
    assert res["has_app_update"] is False
    assert res["message"] == "更新索引格式无效"


def test_verify_sha256_match_and_mismatch(tmp_path: Path):
    sample = tmp_path / "sample.bin"
    sample.write_bytes(b"hanproof-offline-releases")
    import hashlib

    expected = hashlib.sha256(b"hanproof-offline-releases").hexdigest()
    assert github_updater.verify_sha256(sample, expected) is True
    assert github_updater.verify_sha256(sample, expected.upper()) is True
    assert github_updater.verify_sha256(sample, "0" * 64) is False


def test_release_workflow_and_frontend_urls_in_sync():
    workflow = (REPO_ROOT / ".github" / "workflows" / "release.yml").read_text("utf-8")
    assert "PUBLIC_REPO: cineloom365/hanproof-offline-releases" in workflow
    assert "git archive --format=tar HEAD" in workflow
    assert "updates.json" in workflow
    assert "SHA256SUMS.txt" in workflow
    assert "RELEASE_REPO_TOKEN" in workflow

    index_html = (REPO_ROOT / "frontend" / "index.html").read_text("utf-8")
    assert index_html.count(EXPECTED_PUBLIC_REPO) >= 2
    assert 'https://github.com/cineloom365/hanproof-offline"' not in index_html
    assert "https://github.com/cineloom365/hanproof-offline<" not in index_html

    app_js = (REPO_ROOT / "frontend" / "js" / "app.js").read_text("utf-8")
    assert f'githubUrl: "{EXPECTED_PUBLIC_REPO}"' in app_js

    tauri_rs = (REPO_ROOT / "src-tauri" / "src" / "main.rs").read_text("utf-8")
    assert f'"{EXPECTED_PUBLIC_REPO}"' in tauri_rs
    assert "test-upload" not in tauri_rs
    assert "apply_patch_and_exit" in tauri_rs


def test_patch_url_and_sha256_validation():
    good_url = f"{EXPECTED_PUBLIC_REPO}/releases/download/v1.1.2/hanproof-offline-update.exe"
    good_sha = "a" * 64
    assert github_updater.is_allowed_patch_url(good_url) is True
    assert github_updater.is_allowed_patch_url("http://127.0.0.1:8080/update.exe") is True
    assert github_updater.is_allowed_patch_url("https://evil.example.com/update.exe") is False
    assert github_updater.is_allowed_patch_url(f"{EXPECTED_PUBLIC_REPO}/releases/download/v1.1.2/a.zip") is False
    assert github_updater.is_allowed_patch_url(f"{good_url}?x=1") is False

    assert github_updater.is_valid_sha256(good_sha) is True
    assert github_updater.is_valid_sha256("A" * 64) is True
    assert github_updater.is_valid_sha256("xyz") is False
    assert github_updater.is_valid_sha256("a" * 63) is False


def test_check_for_update_filters_invalid_patch_fields():
    valid_payload = {
        "app": {
            "version": "1.1.2",
            "patch_url": f"{EXPECTED_PUBLIC_REPO}/releases/download/v1.1.2/hanproof-offline-update.exe",
            "patch_sha256": "b" * 64,
        }
    }
    with patch("urllib.request.urlopen", return_value=_mock_urlopen_json(valid_payload)):
        res = github_updater.check_for_update()
    assert res["app_info"]["patch_url"].endswith("hanproof-offline-update.exe")
    assert res["app_info"]["patch_sha256"] == "b" * 64

    bad_payload = {
        "app": {
            "version": "1.1.2",
            "patch_url": "https://evil.example.com/p.exe",
            "patch_sha256": "b" * 64,
        }
    }
    with patch("urllib.request.urlopen", return_value=_mock_urlopen_json(bad_payload)):
        res_bad = github_updater.check_for_update()
    assert "patch_url" not in res_bad["app_info"]
    assert "patch_sha256" not in res_bad["app_info"]


def test_patch_downloader_end_to_end(tmp_path: Path):
    import hashlib
    import http.server
    import threading
    import time

    valid_bytes = b"MZ" + (b"hanproof-patch-data" * 1024)
    valid_sha = hashlib.sha256(valid_bytes).hexdigest()
    non_pe_bytes = b"NOPE" + b"x" * 200
    non_pe_sha = hashlib.sha256(non_pe_bytes).hexdigest()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/valid.exe":
                body = valid_bytes
            elif self.path == "/nonpe.exe":
                body = non_pe_bytes
            else:
                self.send_response(404)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, format, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        dl = github_updater.PatchDownloader(temp_root=tmp_path)

        def wait_done():
            for _ in range(100):
                st = dl.get_status()
                if st["status"] in ("ready", "error", "cancelled"):
                    return st
                time.sleep(0.05)
            return dl.get_status()

        # 1) 正常下载并通过 MZ + SHA-256 校验
        dl.start_download("1.1.1", f"http://127.0.0.1:{port}/valid.exe", valid_sha)
        st = wait_done()
        assert st["status"] == "ready"
        assert st["percent"] == 100
        assert Path(st["patch_path"]).read_bytes() == valid_bytes

        # 2) SHA-256 不匹配必须拦截并清理 .part
        dl.start_download("1.1.2", f"http://127.0.0.1:{port}/valid.exe", "0" * 64)
        st_bad = wait_done()
        assert st_bad["status"] == "error"
        assert "SHA-256" in st_bad["error"]
        assert not (tmp_path / "1.1.2" / "hanproof-offline-update.exe.part").exists()

        # 3) 非 PE 文件必须拦截并清理 .part
        dl.start_download("1.1.3", f"http://127.0.0.1:{port}/nonpe.exe", non_pe_sha)
        st_nope = wait_done()
        assert st_nope["status"] == "error"
        assert "有效" in st_nope["error"]
        assert not (tmp_path / "1.1.3" / "hanproof-offline-update.exe.part").exists()
    finally:
        srv.shutdown()
        srv.server_close()


def test_patch_downloader_cancel_and_immediate_retry_isolation(tmp_path: Path):
    """验证取消后立即重试时，旧下载线程不会覆写新任务状态或临时/目标文件。"""
    import hashlib
    import http.server
    import threading
    import time

    first_started = threading.Event()
    release_first = threading.Event()
    first_chunk_a = b"MZ" + (b"OLD" * 200000)
    first_chunk_b = b"STALE-OLD-TAIL" * 2000
    first_sha = hashlib.sha256(first_chunk_a + first_chunk_b).hexdigest()

    second_bytes = b"MZ" + (b"NEW" * 200000)
    second_sha = hashlib.sha256(second_bytes).hexdigest()

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/old.exe":
                total = len(first_chunk_a) + len(first_chunk_b)
                self.send_response(200)
                self.send_header("Content-Length", str(total))
                self.end_headers()
                self.wfile.write(first_chunk_a)
                self.wfile.flush()
                first_started.set()
                release_first.wait(timeout=5.0)
                try:
                    self.wfile.write(first_chunk_b)
                    self.wfile.flush()
                except OSError:
                    pass
                return
            if self.path == "/new.exe":
                self.send_response(200)
                self.send_header("Content-Length", str(len(second_bytes)))
                self.end_headers()
                self.wfile.write(second_bytes)
                return
            self.send_response(404)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    try:
        dl = github_updater.PatchDownloader(temp_root=tmp_path)
        dl.start_download("1.2.0", f"http://127.0.0.1:{port}/old.exe", first_sha)
        assert first_started.wait(timeout=3.0)

        # 取消旧任务（此时旧线程仍阻塞在服务器端）并立即发起同版本新任务
        cancelled_st = dl.cancel_download()
        assert cancelled_st["status"] == "cancelled"
        dl.start_download("1.2.0", f"http://127.0.0.1:{port}/new.exe", second_sha)

        # 等新任务完成
        final_st = None
        for _ in range(100):
            st = dl.get_status()
            if st["status"] in ("ready", "error"):
                final_st = st
                break
            time.sleep(0.05)
        assert final_st is not None and final_st["status"] == "ready"

        # 释放旧线程并等待其彻底退出，确认它没有覆盖新任务状态或目标文件
        release_first.set()
        time.sleep(0.3)

        after_st = dl.get_status()
        assert after_st["status"] == "ready"
        assert Path(after_st["patch_path"]).read_bytes() == second_bytes
        leftover_parts = list((tmp_path / "1.2.0").glob("*.part"))
        assert leftover_parts == []
    finally:
        release_first.set()
        srv.shutdown()
        srv.server_close()
