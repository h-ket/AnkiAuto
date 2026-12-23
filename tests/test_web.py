"""HTTP-level tests for the local web GUI (standard library server, mock builds)."""

from __future__ import annotations

import io
import http.client
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import pytest

from ankiauto.web import AnkiAutoHTTPServer, create_server

SAMPLES = Path(__file__).resolve().parent.parent / "samples"
TOKEN = "test-session-token"
SECRET = "oc_sk_unit_test_secret_should_never_leak"


def _request(base: str, path: str, *, method: str = "GET", data: bytes | None = None, headers: dict | None = None):
    request = urllib.request.Request(base + path, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def _auth(**extra: str) -> dict[str, str]:
    return {"X-AnkiAuto-Token": TOKEN, **extra}


def _json_post(base: str, path: str, payload: dict):
    body = json.dumps(payload).encode("utf-8")
    return _request(base, path, method="POST", data=body, headers=_auth(**{"Content-Type": "application/json"}))


def _upload(base: str, filename: str, content: bytes, token: str | None = None):
    headers = {"Content-Type": "application/octet-stream"}
    if token is not False:
        headers["X-AnkiAuto-Token"] = token or TOKEN
    url = base + "/api/uploads?filename=" + urllib.parse.quote(filename)
    return _request(base, url[len(base):], method="POST", data=content, headers=headers)


@pytest.fixture
def web(tmp_path, monkeypatch):
    monkeypatch.setenv("ANKIAUTO_API_KEY", SECRET)
    monkeypatch.setattr("ankiauto.config.config_path", lambda: tmp_path / "absent-user-config.toml")
    server = AnkiAutoHTTPServer(("127.0.0.1", 0), root=tmp_path, token=TOKEN, quiet=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        yield {"server": server, "base": base, "root": tmp_path}
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        server.cleanup()


def test_index_requires_session_token_and_serves_assets(web):
    base = web["base"]
    status, _, body = _request(base, "/")
    assert status == 200
    assert "本次会话访问令牌" in body.decode("utf-8")
    assert TOKEN not in body.decode("utf-8")
    assert '<meta name="ankiauto-token"' not in body.decode("utf-8")
    status, _, _ = _request(base, "/?token=wrong")
    assert status == 403

    status, headers, body = _request(base, f"/?token={TOKEN}")
    assert status == 200
    assert headers["content-type"].startswith("text/html")
    page = body.decode("utf-8")
    assert '<meta name="ankiauto-token" content="test-session-token">' in page
    assert "__ANKIAUTO_TOKEN__" not in page
    assert "Content-Security-Policy" in headers or "content-security-policy" in headers
    csp = headers.get("content-security-policy", "")
    assert "script-src 'self'" in csp
    assert "frame-ancestors 'none'" in csp
    assert "预览切块" in page and "生成 Anki 卡片" in page

    status, headers, script = _request(base, "/static/app.js")
    assert status == 200
    assert headers["content-type"].startswith("text/javascript")
    assert b"AnkiAuto local workbench" in script
    status, headers, css = _request(base, "/static/app.css")
    assert status == 200 and headers["content-type"].startswith("text/css") and b":root" in css
    status, headers, icon = _request(base, "/static/favicon.svg")
    assert status == 200 and headers["content-type"].startswith("image/svg+xml") and b"<svg" in icon


def test_login_form_sets_httponly_session_cookie_without_token_url(web):
    port = web["server"].server_port
    body = urllib.parse.urlencode({"token": TOKEN})
    headers = {"Content-Type": "application/x-www-form-urlencoded"}
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    try:
        connection.request("POST", "/auth", body=body, headers=headers)
        response = connection.getresponse()
        response.read()
        assert response.status == 303
        assert response.getheader("Location") == "/"
        cookie_header = response.getheader("Set-Cookie") or ""
        assert "HttpOnly" in cookie_header and "SameSite=Strict" in cookie_header
        assert f"ankiauto_session={TOKEN}" in cookie_header
    finally:
        connection.close()
    status, _, page = _request(web["base"], "/", headers={"Cookie": f"ankiauto_session={TOKEN}"})
    assert status == 200
    assert f'<meta name="ankiauto-token" content="{TOKEN}">' in page.decode("utf-8")

    wrong = urllib.parse.urlencode({"token": "wrong-session-token"})
    status, _, denied = _request(web["base"], "/auth", method="POST", data=wrong.encode(), headers=headers)
    assert status == 403 and "访问令牌不正确" in denied.decode("utf-8")


def test_api_requires_header_token_and_config_hides_secret(web):
    base = web["base"]
    status, _, body = _request(base, "/api/config")
    assert status == 401
    assert json.loads(body)["error"]

    status, _, body = _request(base, "/api/config", headers={"X-AnkiAuto-Token": "wrong"})
    assert status == 401

    status, headers, body = _request(base, "/api/config", headers=_auth())
    assert status == 200
    assert headers["cache-control"] == "no-store"
    text = body.decode("utf-8")
    assert SECRET not in text
    payload = json.loads(text)
    assert "api_key" not in payload
    assert payload["has_key"] is True
    assert payload["live_ready"] is True
    assert payload["provider"] == "deepseek"
    assert {item["id"] for item in payload["profiles"]} == {"stem", "politics", "lang"}
    assert payload["chunk_size_min"] <= payload["chunk_size"] <= payload["chunk_size_max"]
    assert payload["max_uploads"] == 12
    assert any(item["name"] == "stem.md" for item in payload["samples"])

    status, _, body = _request(base, "/api/samples/stem.md", headers=_auth())
    assert status == 200
    sample = json.loads(body)
    assert sample["profile"] == "stem" and "高斯定理" in sample["content"]
    status, _, _ = _request(base, "/api/samples/../../secret", headers=_auth())
    assert status == 404


def test_upload_preview_mock_job_and_download_roundtrip(web):
    base = web["base"]
    source = (SAMPLES / "stem.md").read_bytes()
    status, _, body = _upload(base, "stem.md", source)
    assert status == 201
    uploaded = json.loads(body)
    upload_id = uploaded["id"]
    assert uploaded["name"] == "stem.md" and uploaded["size"] == len(source)
    assert web["server"].uploads[upload_id]["path"].is_file()
    assert web["root"] in web["server"].uploads[upload_id]["path"].parents

    status, _, body = _json_post(base, "/api/preview", {"upload_ids": [upload_id], "profile": "stem", "chunk_size": 3000})
    assert status == 200
    preview = json.loads(body)
    assert preview["total_chunks"] == 1 and preview["planned_chunks"] == 1
    assert preview["chunks"][0]["label"] == "stem.md#1"
    assert preview["chunks"][0]["chars"] > 100
    assert "高斯定理" in preview["chunks"][0]["preview"]

    status, _, body = _json_post(
        base,
        "/api/jobs",
        {
            "upload_ids": [upload_id],
            "profile": "stem",
            "format": "both",
            "deck": "Web 测试牌组",
            "chunk_size": 3000,
            "mock": True,
        },
    )
    assert status == 202
    job_id = json.loads(body)["job_id"]

    deadline = time.time() + 8
    snapshot = None
    while time.time() < deadline:
        status, _, body = _request(base, f"/api/jobs/{job_id}", headers=_auth())
        assert status == 200
        snapshot = json.loads(body)
        if snapshot["status"] in ("succeeded", "partial", "failed"):
            break
        time.sleep(0.04)
    assert snapshot is not None and snapshot["status"] == "succeeded", snapshot
    assert snapshot["result_ready"] is True
    assert snapshot["total"] == 1 and snapshot["completed"] == 1
    assert snapshot["failed_chunks"] == 0
    assert snapshot["chunks"][0]["status"] == "ok" and snapshot["chunks"][0]["kept"] == 2
    assert snapshot["summary"]["accepted"] == 2
    assert len(snapshot["outputs"]) == 2

    status, _, body = _request(base, f"/api/jobs/{job_id}/result", headers=_auth())
    assert status == 200
    result = json.loads(body)
    assert result["summary"]["accepted"] == 2
    assert result["summary"]["dropped"] == 0
    assert result["summary"]["deck"] == "Web 测试牌组"
    assert result["summary"]["mock"] is True and result["summary"]["exit_code"] == 0
    assert len(result["cards"]) == 2
    assert result["cards"][0]["front"] and result["cards"][0]["back"]
    assert result["cards"][0]["source"] == "stem.md"
    assert result["dropped"] == [] and result["failures"] == []
    outputs = {item["kind"]: item for item in result["outputs"]}
    assert set(outputs) == {"apkg", "csv"}
    assert outputs["apkg"]["name"].endswith(".apkg") and outputs["csv"]["name"].endswith(".csv")

    status, headers, csv_bytes = _request(base, outputs["csv"]["url"], headers=_auth())
    assert status == 200
    assert "attachment" in headers["content-disposition"]
    assert "filename*=UTF-8''" in headers["content-disposition"]
    assert csv_bytes.decode("utf-8-sig").splitlines()[0] == "front,back,tags,kind"

    status, headers, apkg_bytes = _request(base, outputs["apkg"]["url"], headers=_auth())
    assert status == 200
    assert headers["content-type"] == "application/octet-stream"
    assert apkg_bytes[:2] == b"PK"
    with zipfile.ZipFile(io.BytesIO(apkg_bytes)) as archive:
        assert "collection.anki2" in archive.namelist()

    status, _, _ = _request(base, outputs["apkg"]["url"])
    assert status == 401
    status, _, _ = _request(base, f"/api/jobs/{job_id}/files/99", headers=_auth())
    assert status == 404
    status, _, _ = _request(base, "/api/jobs/doesnotexist", headers=_auth())
    assert status == 404


def test_upload_rejects_bad_extensions_and_sanitizes_paths(web):
    base = web["base"]
    status, _, body = _upload(base, "payload.exe", b"MZ")
    assert status == 400
    assert "不支持的文件类型" in json.loads(body)["error"]

    status, _, body = _upload(base, "..\\..\\evil.md", "第一段是定义。".encode("utf-8"))
    assert status == 201
    uploaded = json.loads(body)
    assert uploaded["name"] == "evil.md"
    meta = web["server"].uploads[uploaded["id"]]
    upload_root = (web["server"].uploads_dir).resolve()
    assert upload_root in meta["path"].resolve().parents
    assert meta["path"].name == "evil.md"

    status, _, body = _upload(base, "secret.md", b"x", token=False)
    assert status == 401 and json.loads(body)["error"]


def test_live_job_needs_key_but_mock_does_not(web, monkeypatch):
    base = web["base"]
    for name in (
        "ANKIAUTO_API_KEY",
        "DEEPSEEK_API_KEY",
        "OPENAI_API_KEY",
        "GEMINI_API_KEY",
        "OPENROUTER_API_KEY",
        "OPENCODE_API_KEY",
        "OLLAMA_API_KEY",
    ):
        monkeypatch.delenv(name, raising=False)
    status, _, body = _request(base, "/api/config", headers=_auth())
    config = json.loads(body)
    assert config["has_key"] is False and config["live_ready"] is False
    assert "API key" in config["warning"]

    status, _, body = _upload(base, "notes.md", "细胞是生命活动的基本单位。".encode("utf-8"))
    upload_id = json.loads(body)["id"]

    status, _, body = _json_post(base, "/api/jobs", {"upload_ids": [upload_id], "profile": "stem"})
    assert status == 400
    assert "API key" in json.loads(body)["error"]

    status, _, body = _json_post(base, "/api/jobs", {"upload_ids": [upload_id], "profile": "stem", "mock": True})
    assert status == 202
    job_id = json.loads(body)["job_id"]
    deadline = time.time() + 8
    while time.time() < deadline:
        status, _, body = _request(base, f"/api/jobs/{job_id}", headers=_auth())
        snapshot = json.loads(body)
        if snapshot["status"] in ("succeeded", "partial", "failed"):
            break
        time.sleep(0.04)
    assert snapshot["status"] == "succeeded"
    assert snapshot["summary"]["accepted"] >= 1


def test_bad_parameters_are_rejected(web):
    base = web["base"]
    status, _, body = _upload(base, "notes.txt", "定义是指对事物本质的说明。".encode("utf-8"))
    upload_id = json.loads(body)["id"]

    status, _, body = _json_post(base, "/api/preview", {"upload_ids": [], "profile": "stem"})
    assert status == 400
    status, _, body = _json_post(base, "/api/preview", {"upload_ids": [upload_id], "profile": "nope"})
    assert status == 400
    status, _, body = _json_post(base, "/api/preview", {"upload_ids": [upload_id], "profile": "stem", "chunk_size": 5})
    assert status == 400 and "分块大小" in json.loads(body)["error"]
    status, _, body = _json_post(base, "/api/preview", {"upload_ids": [upload_id], "profile": "stem", "limit": 0})
    assert status == 400 and "最多处理" in json.loads(body)["error"]
    status, _, body = _json_post(base, "/api/preview", {"upload_ids": ["missing"], "profile": "stem"})
    assert status == 400 and "失效" in json.loads(body)["error"]
    status, _, body = _json_post(base, "/api/jobs", {"upload_ids": [upload_id], "profile": "stem", "format": "docx"})
    assert status == 400
    status, _, body = _json_post(base, "/api/jobs", {"upload_ids": [upload_id], "profile": "stem", "deck": "x" * 200, "mock": True})
    assert status == 400 and "牌组名" in json.loads(body)["error"]
    status, _, body = _request(base, "/api/preview", method="POST", data=b"{bad", headers=_auth(**{"Content-Type": "application/json"}))
    assert status == 400 and "JSON" in json.loads(body)["error"]
    status, _, body = _request(base, "/api/unknown", headers=_auth())
    assert status == 404


def test_busy_port_falls_back_and_instances_use_separate_workdirs(tmp_path):
    first = AnkiAutoHTTPServer(("127.0.0.1", 0), root=tmp_path, token="first", quiet=True)
    second = None
    try:
        second = create_server(port=first.server_port, root=tmp_path, token="second", quiet=True)
        assert second.server_port != first.server_port
        assert second.web_root != first.web_root
        assert first.uploads_dir.is_dir() and second.uploads_dir.is_dir()
    finally:
        if second is not None:
            second.server_close()
            second.cleanup()
        first.server_close()
        first.cleanup()
    assert not first.web_root.exists() and not second.web_root.exists()
    assert not (tmp_path / ".ankiauto" / "web").exists()
