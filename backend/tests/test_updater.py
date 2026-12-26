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
            "version": "v1.1.1",
            "notes": "正式版本 v1.1.1：修复若干问题。",
            "download_url": f"{EXPECTED_PUBLIC_REPO}/releases/latest",
        }
    }
    with patch("urllib.request.urlopen", return_value=_mock_urlopen_json(payload)):
        res = github_updater.check_for_update()
    assert res["has_app_update"] is True
    assert res["current_version"] == "1.1.0"
    assert res["message"] == "发现新版本 v1.1.1"
    assert res["app_info"]["notes"] == "正式版本 v1.1.1：修复若干问题。"
    assert res["app_info"]["download_url"] == f"{EXPECTED_PUBLIC_REPO}/releases/latest"


def test_check_for_update_same_and_older_version():
    for ver in ("1.1.0", "1.0.9"):
        payload = {"app": {"version": ver, "notes": "非更新版本"}}
        with patch("urllib.request.urlopen", return_value=_mock_urlopen_json(payload)):
            res = github_updater.check_for_update()
        assert res["has_app_update"] is False
        assert res["message"] == "当前已是最新版本"


def test_check_for_update_sanitizes_unsafe_or_missing_download_url():
    for bad_url in ("http://example.com/evil.exe", "javascript:alert(1)", "", None):
        app_entry = {"version": "1.1.2", "notes": "回退校验"}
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
