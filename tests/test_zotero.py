"""Tests for the read-only Zotero local API client and its web endpoints."""

from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest

from ankiauto.web import AnkiAutoHTTPServer
from ankiauto.zotero import ZoteroClient, ZoteroError, _file_url_to_path

TOKEN = "zotero-web-test-token"


def _item(key: str, data: dict, meta: dict | None = None) -> dict:
    return {
        "key": key,
        "version": 1,
        "library": {"type": "user", "id": 0, "name": "My Library"},
        "meta": meta or {},
        "data": {"key": key, "version": 1, **data},
    }


def _attachment(key: str, parent: str, filename: str, title: str, content_type: str, link_mode: str = "imported_file") -> dict:
    data = {
        "itemType": "attachment",
        "parentItem": parent,
        "title": title,
        "filename": filename,
        "contentType": content_type,
        "linkMode": link_mode,
    }
    return _item(key, data)


class _FakeZoteroHandler(BaseHTTPRequestHandler):
    server: "FakeZoteroServer"

    def log_message(self, fmt, *args):  # noqa: A003
        pass

    def _json(self, status: int, payload) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Zotero-API-Version", "3")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):  # noqa: N802
        state = self.server.state
        parsed = urllib.parse.urlsplit(self.path)
        query = urllib.parse.parse_qs(parsed.query)
        state.requests.append(self.path)
        if state.mode == "forbid":
            self._json(403, {"error": "Local API is not enabled"})
            return
        if parsed.path == "/api/":
            body = b'{"version":"fake-zotero"}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Zotero-API-Version", "3")
            self.send_header("Zotero-Schema-Version", "1001")
            self.send_header("Zotero-Server-ID", "fake-zotero-server")
            self.end_headers()
            self.wfile.write(body)
            return
        if parsed.path == "/api/users/0/items/top":
            text = (query.get("q") or [""])[0].strip().lower()
            start = int((query.get("start") or ["0"])[0])
            limit = int((query.get("limit") or ["25"])[0])
            items = list(state.top_items)
            if text:
                items = [raw for raw in items if text in state.search_text(raw)]
            self._json(200, items[start : start + limit])
            return
        if parsed.path == "/api/users/0/items":
            item_type = (query.get("itemType") or [""])[0]
            if item_type == "attachment":
                self._json(200, state.attachments)
            else:
                self._json(200, state.top_items + state.attachments)
            return
        prefix = "/api/users/0/items/"
        if parsed.path.startswith(prefix):
            rest = urllib.parse.unquote(parsed.path[len(prefix) :])
            key, _, action = rest.partition("/")
            if action == "file":
                target = state.files.get(key)
                if target is None:
                    self._json(404, {"error": "not found"})
                    return
                self.send_response(302)
                self.send_header("Location", target.as_uri())
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            raw = state.by_key.get(key)
            if raw is None:
                self._json(404, {"error": "not found"})
            else:
                self._json(200, raw)
            return
        self._json(404, {"error": "not found"})


class FakeZoteroServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, state):
        self.state = state
        super().__init__(address, _FakeZoteroHandler)


@pytest.fixture
def fake_zotero(tmp_path):
    storage = tmp_path / "zotero-storage"
    storage.mkdir()

    def write_file(key: str, filename: str, content: bytes) -> Path:
        path = storage / key / filename
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(content)
        return path

    pdf_a = write_file("PDFA0001", "Zhang - 2024 - Deep Learning.pdf", b"%PDF-1.4\n% fake Zotero PDF bytes\n")
    notes_md = write_file("MDNOTE01", "reading-notes.md", "# 深度学习\n\n深度学习是机器学习的一个分支。".encode("utf-8"))
    pdf_b = write_file("PDFB0002", "统计学习方法.pdf", b"%PDF-1.4\n% book attachment\n")
    standalone = write_file("STAND005", "独立附件.pdf", b"%PDF-1.4\n% standalone\n")

    article = _item(
        "ARTJ0001",
        {
            "itemType": "journalArticle",
            "title": "深度学习在医学影像中的应用",
            "creators": [{"creatorType": "author", "lastName": "张", "firstName": "三"}],
            "date": "2024-05-01",
        },
        {"creatorSummary": "张 等", "parsedDate": "2024-05-01"},
    )
    book = _item(
        "BOOK0002",
        {
            "itemType": "book",
            "title": "统计学习方法",
            "creators": [{"creatorType": "author", "lastName": "李", "firstName": "航"}],
            "date": "2012",
        },
        {"creatorSummary": "李航", "parsedDate": "2012"},
    )
    no_attachments = _item("NOATT003", {"itemType": "journalArticle", "title": "没有附件的论文", "date": "2020"})
    note = _item("NOTE0004", {"itemType": "note", "note": "<p>只是一条笔记</p>"})
    image_only = _item("IMGONLY6", {"itemType": "journalArticle", "title": "只有图片附件的论文", "date": "2021"})
    standalone_raw = _item(
        "STAND005",
        {
            "itemType": "attachment",
            "title": "独立附件论文",
            "filename": "独立附件.pdf",
            "contentType": "application/pdf",
            "linkMode": "imported_file",
        },
    )

    attachments = [
        _attachment("PDFA0001", "ARTJ0001", "Zhang - 2024 - Deep Learning.pdf", "Full Text PDF", "application/pdf"),
        _attachment("SNAP0001", "ARTJ0001", "Snapshot.html", "Snapshot", "text/html", "imported_url"),
        _attachment("MDNOTE01", "ARTJ0001", "reading-notes.md", "Zotero reading notes", "text/markdown"),
        _attachment("MISS0001", "ARTJ0001", "missing-file.pdf", "Missing PDF", "application/pdf"),
        _attachment("IMGA0001", "ARTJ0001", "figure.png", "Figure", "image/png"),
        _attachment("LINK0001", "ARTJ0001", "Web Link", "Web Link", "text/html", "linked_url"),
        _attachment("PDFB0002", "BOOK0002", "统计学习方法.pdf", "Full Text PDF", "application/pdf"),
        _attachment("IMGA0002", "IMGONLY6", "only-image.png", "Image", "image/png"),
        standalone_raw,
    ]
    top_items = [article, book, no_attachments, note, standalone_raw, image_only]
    by_key = {raw["key"]: raw for raw in top_items + attachments}
    state = SimpleNamespace(
        top_items=top_items,
        attachments=attachments,
        by_key=by_key,
        files={"PDFA0001": pdf_a, "MDNOTE01": notes_md, "PDFB0002": pdf_b, "STAND005": standalone},
        mode="ok",
        requests=[],
    )

    def search_text(raw: dict) -> str:
        data = raw.get("data") or {}
        meta = raw.get("meta") or {}
        creators = " ".join(str(c.get("lastName") or c.get("name") or "") for c in data.get("creators") or [])
        return " ".join(
            str(part or "")
            for part in (data.get("title"), creators, meta.get("creatorSummary"), data.get("date"), meta.get("parsedDate"))
        ).lower()

    state.search_text = search_text
    server = FakeZoteroServer(("127.0.0.1", 0), state)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
    thread.start()
    info = {
        "url": f"http://127.0.0.1:{server.server_port}/api",
        "state": state,
        "files": {"PDFA0001": pdf_a, "MDNOTE01": notes_md, "PDFB0002": pdf_b, "STAND005": standalone},
    }
    try:
        yield info
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)


def test_zotero_status_and_listing_maps_only_importable_attachments(fake_zotero):
    client = ZoteroClient(fake_zotero["url"], timeout=3)
    status = client.status()
    assert status["connected"] is True
    assert status["api_version"] == "3"
    assert status["schema_version"] == "1001"
    assert status["server_id"] == "fake-zotero-server"

    data = client.list_items(limit=20)
    keys = [item["key"] for item in data["items"]]
    assert keys == ["ARTJ0001", "BOOK0002", "STAND005"]
    assert data["next_start"] is None
    article = data["items"][0]
    assert article["title"] == "深度学习在医学影像中的应用"
    assert article["creators"] == "张 等"
    assert article["year"] == "2024"
    att_keys = [att["key"] for att in article["attachments"]]
    assert att_keys == ["PDFA0001", "SNAP0001", "MDNOTE01", "MISS0001"]
    assert article["attachments"][0]["filename"] == "Zhang - 2024 - Deep Learning.pdf"
    assert article["attachments"][0]["suffix"] == "pdf"
    assert article["attachments"][1]["suffix"] == "html"
    book = data["items"][1]
    assert book["year"] == "2012" and book["creators"] == "李航"
    standalone_item = data["items"][2]
    assert standalone_item["itemType"] == "attachment"
    assert standalone_item["attachments"][0]["key"] == "STAND005"

    searched = client.list_items("统计", limit=20)
    assert [item["key"] for item in searched["items"]] == ["BOOK0002"]
    by_year = client.list_items("2024", limit=20)
    assert [item["key"] for item in by_year["items"]] == ["ARTJ0001"]
    assert client.list_items("完全不存在xyz", limit=20)["items"] == []

    page1 = client.list_items(limit=1)
    assert [item["key"] for item in page1["items"]] == ["ARTJ0001"]
    assert page1["next_start"] == 1
    page2 = client.list_items(start=1, limit=1)
    assert [item["key"] for item in page2["items"]] == ["BOOK0002"]
    assert page2["next_start"] == 2


def test_zotero_download_follows_file_redirect_and_validates(fake_zotero, tmp_path):
    client = ZoteroClient(fake_zotero["url"], timeout=3)
    info = client.attachment_info("PDFA0001")
    assert info["title"] == "Full Text PDF"
    assert info["filename"] == "Zhang - 2024 - Deep Learning.pdf"
    assert info["suffix"] == "pdf"

    destination = tmp_path / "copied.pdf"
    size = client.download_attachment("PDFA0001", destination)
    assert size == destination.stat().st_size
    assert destination.read_bytes() == fake_zotero["files"]["PDFA0001"].read_bytes()

    with pytest.raises(ZoteroError) as unsupported:
        client.attachment_info("IMGA0001")
    assert unsupported.value.code == "unsupported"
    with pytest.raises(ZoteroError) as link_only:
        client.attachment_info("LINK0001")
    assert link_only.value.code == "unsupported"
    with pytest.raises(ZoteroError) as bad_key:
        client.attachment_info("../secret")
    assert bad_key.value.code == "invalid_key"
    with pytest.raises(ZoteroError) as missing:
        client.download_attachment("MISS0001", tmp_path / "missing.pdf")
    assert missing.value.code == "file_missing"

    limited = tmp_path / "too-big.pdf"
    with pytest.raises(ZoteroError) as too_large:
        client.download_attachment("PDFA0001", limited, max_bytes=4)
    assert too_large.value.code == "too_large"
    assert not limited.exists()


def test_zotero_status_guides_when_stopped_or_disabled(fake_zotero):
    state = fake_zotero["state"]
    state.mode = "forbid"
    client = ZoteroClient(fake_zotero["url"], timeout=3)
    status = client.status()
    assert status["connected"] is False
    assert status["code"] == "api_disabled"
    assert "本地 API" in status["message"]
    with pytest.raises(ZoteroError) as disabled:
        client.list_items()
    assert disabled.value.code == "api_disabled" and disabled.value.status == 403

    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    # Windows may retry a refused loopback connection for ~2s before reporting it.
    stopped = ZoteroClient(f"http://127.0.0.1:{port}/api", timeout=4.0).status()
    assert stopped["connected"] is False
    assert stopped["code"] == "not_running"
    assert "Zotero" in stopped["message"]


def _request(base: str, path: str, *, method: str = "GET", data: bytes | None = None, headers: dict | None = None):
    request = urllib.request.Request(base + path, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def _auth(**extra: str) -> dict[str, str]:
    return {"X-AnkiAuto-Token": TOKEN, **extra}


def _json(base: str, path: str, payload: dict | None = None):
    if payload is None:
        return _request(base, path, headers=_auth())
    body = json.dumps(payload).encode("utf-8")
    return _request(base, path, method="POST", data=body, headers=_auth(**{"Content-Type": "application/json"}))


@pytest.fixture
def zotero_app(fake_zotero, tmp_path, monkeypatch):
    monkeypatch.setenv("ANKIAUTO_API_KEY", "dummy-zotero-app-key")
    monkeypatch.setattr("ankiauto.config.config_path", lambda: tmp_path / "absent-user-config.toml")
    server = AnkiAutoHTTPServer(
        ("127.0.0.1", 0),
        root=tmp_path / "app",
        token=TOKEN,
        quiet=True,
        zotero_url=fake_zotero["url"],
    )
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}", server
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        server.cleanup()


def test_web_zotero_status_items_and_import_flow(zotero_app, fake_zotero):
    base, server = zotero_app
    status, _, body = _request(base, "/api/zotero/status")
    assert status == 401

    status, _, body = _json(base, "/api/zotero/status")
    assert status == 200
    status_payload = json.loads(body)
    assert status_payload["connected"] is True and status_payload["api_version"] == "3"

    status, _, body = _json(base, "/api/zotero/items?limit=20")
    assert status == 200
    data = json.loads(body)
    assert [item["key"] for item in data["items"]] == ["ARTJ0001", "BOOK0002", "STAND005"]
    assert data["items"][0]["attachments"][0]["filename"].endswith(".pdf")

    query = urllib.parse.quote("统计")
    status, _, body = _json(base, f"/api/zotero/items?q={query}&limit=20")
    assert [item["key"] for item in json.loads(body)["items"]] == ["BOOK0002"]
    status, _, body = _json(base, "/api/zotero/items?limit=1")
    assert json.loads(body)["next_start"] == 1
    status, _, body = _json(base, "/api/zotero/items?limit=nope")
    assert status == 400
    status, _, body = _json(base, "/api/zotero/items?start=-1")
    assert status == 400

    # Import both a PDF and a Markdown note; bytes should land in local upload storage.
    status, _, body = _json(base, "/api/zotero/import", {"attachment_keys": ["PDFA0001", "MDNOTE01"]})
    assert status == 200
    imported = json.loads(body)
    assert imported["errors"] == []
    uploads = {item["name"]: item for item in imported["uploads"]}
    assert set(uploads) == {"Zhang - 2024 - Deep Learning.pdf", "reading-notes.md"}
    assert all(item["source"] == "zotero" for item in imported["uploads"])
    for name, item in uploads.items():
        meta = server.uploads[item["id"]]
        assert meta["source"] == "zotero"
        assert meta["path"].is_file() and meta["path"].name == name
        assert server.web_root in meta["path"].parents
    pdf_meta = server.uploads[uploads["Zhang - 2024 - Deep Learning.pdf"]["id"]]
    assert pdf_meta["path"].read_bytes() == fake_zotero["files"]["PDFA0001"].read_bytes()

    # An imported Zotero file feeds the normal preview/build pipeline.
    md_id = uploads["reading-notes.md"]["id"]
    status, _, body = _json(base, "/api/preview", {"upload_ids": [md_id], "profile": "stem", "chunk_size": 3000})
    assert status == 200 and json.loads(body)["chunks"][0]["label"] == "reading-notes.md#1"
    status, _, body = _json(
        base,
        "/api/jobs",
        {"upload_ids": [md_id], "profile": "stem", "format": "apkg", "mock": True, "deck": "Zotero 测试牌组"},
    )
    assert status == 202
    job_id = json.loads(body)["job_id"]
    snapshot = None
    deadline = time.time() + 8
    while time.time() < deadline:
        status, _, body = _json(base, f"/api/jobs/{job_id}")
        snapshot = json.loads(body)
        if snapshot["status"] in ("succeeded", "partial", "failed"):
            break
        time.sleep(0.04)
    assert snapshot["status"] == "succeeded", snapshot
    assert snapshot["summary"]["accepted"] >= 1
    result = json.loads(_json(base, f"/api/jobs/{job_id}/result")[2])
    assert result["cards"][0]["source"] == "reading-notes.md"

    # Unsupported / missing files fail individually without losing the response shape.
    status, _, body = _json(base, "/api/zotero/import", {"attachment_keys": ["IMGA0001", "MISS0001", "LINK0001", "bad key"]})
    assert status == 200
    failed = json.loads(body)
    assert failed["uploads"] == [] and len(failed["errors"]) == 4
    joined = " ".join(item["error"] for item in failed["errors"])
    assert "不支持" in joined or "可导入" in joined
    assert "没有本地文件" in joined or "不存在" in joined
    status, _, body = _json(base, "/api/zotero/import", {"attachment_keys": []})
    assert status == 400
    status, _, body = _json(base, "/api/zotero/import", {"attachment_keys": [f"KEY{i:05d}" for i in range(13)]})
    assert status == 400


def test_web_zotero_offline_and_disabled_messages(zotero_app, fake_zotero):
    base, _ = zotero_app
    fake_zotero["state"].mode = "forbid"
    status, _, body = _json(base, "/api/zotero/status")
    assert status == 200
    payload = json.loads(body)
    assert payload["connected"] is False and payload["code"] == "api_disabled"
    status, _, body = _json(base, "/api/zotero/items")
    assert status == 503
    error = json.loads(body)["error"]
    assert "允许此计算机上的其他应用程序与 Zotero 通信" in error or "本地 API" in error
    status, _, body = _json(base, "/api/zotero/import", {"attachment_keys": ["PDFA0001"]})
    assert status == 503
    assert "本地 API" in json.loads(body)["error"]


@pytest.mark.parametrize(
    "url",
    [
        "https://127.0.0.1:23119/api",
        "http://192.168.1.20:23119/api",
        "http://127.0.0.1.evil.example/api",
        "http://user:pass@127.0.0.1:23119/api",
        "http://127.0.0.1:23119/api?next=http://evil.example",
        "http://127.0.0.1:23119/api#fragment",
        "file:///C:/sensitive/api",
        "http://localhost:99999/api",
    ],
)
def test_zotero_rejects_non_loopback_or_malformed_base_url_without_network(url):
    client = ZoteroClient(url, timeout=1)
    status = client.status()
    assert status["connected"] is False and status["code"] == "invalid_config"
    with pytest.raises(ZoteroError) as raised:
        client.list_items()
    assert raised.value.code == "invalid_config"
    assert str(raised.value) and url not in str(raised.value)


@pytest.mark.parametrize(
    "location",
    [
        "file://server/share/secret.pdf",
        "file://evil.example/share/secret.pdf",
        "file:////server/share/secret.pdf",
        "file:relative.pdf",
        "file:///tmp/../secret.pdf",
        "file:///tmp/%00secret.pdf",
        "https://127.0.0.1/secret.pdf",
    ],
)
def test_zotero_download_rejects_unc_relative_traversal_and_non_file_redirects(location, tmp_path):
    with pytest.raises(ZoteroError) as raised:
        _file_url_to_path(location)
    assert raised.value.code == "unsupported_redirect"


def test_zotero_file_redirect_accepts_only_local_absolute_path(tmp_path):
    local = tmp_path / "paper.pdf"
    assert _file_url_to_path(local.as_uri()) == local


def test_zotero_api_json_does_not_follow_redirect_to_foreign_host():
    class RedirectHandler(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_response(302)
            self.send_header("Location", "http://192.0.2.1/not-local")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, format, *args):  # noqa: A002
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), RedirectHandler)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
    thread.start()
    try:
        client = ZoteroClient(f"http://127.0.0.1:{server.server_port}/api", timeout=3)
        with pytest.raises(ZoteroError) as raised:
            client.list_items()
        assert raised.value.code == "http_error" and raised.value.status == 302
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
