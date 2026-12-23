"""HTTP tests for model configuration persistence and cooperative task pause."""

from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request

from ankiauto import service
from ankiauto.models import Card
from ankiauto.web import AnkiAutoHTTPServer

TOKEN = "controls-test-token"


def _request(base, path, *, method="GET", data=None, headers=None):
    req = urllib.request.Request(base + path, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


def _json(base, path, payload=None, method=None):
    headers = {"X-AnkiAuto-Token": TOKEN}
    if payload is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        method = method or "POST"
    else:
        data, method = None, method or "GET"
    status, body = _request(base, path, method=method, data=data, headers=headers)
    return status, json.loads(body.decode("utf-8"))


def _start_server(tmp_path, monkeypatch):
    monkeypatch.setenv("ANKIAUTO_API_KEY", "dummy-secret-value")
    monkeypatch.setattr("ankiauto.config.config_path", lambda: tmp_path / "absent-user-config.toml")
    root = tmp_path / "app"
    root.mkdir()
    server = AnkiAutoHTTPServer(("127.0.0.1", 0), root=root, token=TOKEN, quiet=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
    thread.start()
    return server, thread, f"http://127.0.0.1:{server.server_port}", root


def _stop(server, thread):
    server.shutdown()
    server.server_close()
    thread.join(timeout=5)
    server.cleanup()


def test_config_page_api_persists_runtime_settings_without_touching_secret_or_comments(tmp_path, monkeypatch):
    server, thread, base, root = _start_server(tmp_path, monkeypatch)
    try:
        project = root / "ankiauto.toml"
        original = (
            "# 用户自己的注释，必须保留\n"
            'provider = "opencode-go"\n'
            'model = "old-model"\n'
            'base_url = "https://old.example/v1"\n'
            "chunk_size = 2500\n"
            "unknown_user_flag = true\n"
        )
        project.write_text(original, encoding="utf-8")
        status, cfg = _json(base, "/api/config")
        assert status == 200
        assert cfg["provider"] == "opencode-go" and cfg["chunk_size"] == 2500
        assert cfg["concurrency"] == 3
        assert cfg["providers"] and any(p["id"] == "ollama" and p["key_optional"] for p in cfg["providers"])
        assert cfg["config_file"] == "ankiauto.toml"
        assert "dummy-secret-value" not in json.dumps(cfg)

        status, updated = _json(
            base,
            "/api/config",
            {
                "provider": "deepseek",
                "model": "deepseek-chat",
                "base_url": "https://api.deepseek.com/v1/",
                "temperature": 0.35,
                "timeout": 240,
                "concurrency": 4,
            },
        )
        assert status == 200
        assert updated["provider"] == "deepseek" and updated["model"] == "deepseek-chat"
        assert updated["base_url"] == "https://api.deepseek.com/v1"
        assert updated["temperature"] == 0.35 and updated["timeout"] == 240
        assert updated["concurrency"] == 4 and updated["live_ready"] is True
        assert updated["has_key"] is True
        assert "dummy-secret-value" not in json.dumps(updated)
        saved = project.read_text(encoding="utf-8")
        assert "# 用户自己的注释，必须保留" in saved
        assert "chunk_size = 2500" in saved and "unknown_user_flag = true" in saved
        assert 'provider = "deepseek"' in saved and 'model = "deepseek-chat"' in saved
        assert 'base_url = "https://api.deepseek.com/v1"' in saved
        assert "temperature = 0.35" in saved and "timeout = 240" in saved and "concurrency = 4" in saved
        assert "dummy-secret-value" not in saved and "api_key" not in saved

        status, cfg_again = _json(base, "/api/config")
        assert cfg_again["provider"] == "deepseek" and cfg_again["concurrency"] == 4
        status, error = _json(base, "/api/config", {"api_key": "should-never-be-accepted"})
        assert status == 400 and "密钥" in error["error"]
        status, error = _json(base, "/api/config", {"provider": "unknown"})
        assert status == 400
        status, error = _json(base, "/api/config", {"base_url": "ftp://example.com", "model": "x"})
        assert status == 400
        status, error = _json(base, "/api/config", {"concurrency": 99, "model": "x"})
        assert status == 400
        assert "should-never-be-accepted" not in project.read_text(encoding="utf-8")
    finally:
        _stop(server, thread)


def test_gui_saved_model_wins_over_existing_user_config_and_warning_is_exposed(tmp_path, monkeypatch):
    server, thread, base, root = _start_server(tmp_path, monkeypatch)
    try:
        user = tmp_path / "user-ankiauto.toml"
        user.write_text('provider = "deepseek"\nmodel = "old-user-model"\n', encoding="utf-8")
        (root / "ankiauto.toml").write_text('provider = "openai"\nmodel = "project-model"\n', encoding="utf-8")
        monkeypatch.setattr("ankiauto.config.config_path", lambda: user)

        status, cfg = _json(base, "/api/config")
        assert status == 200
        assert cfg["provider"] == "openai" and cfg["model"] == "project-model"
        assert cfg["config_warnings"] and "项目配置优先" in cfg["config_warnings"][0]

        status, updated = _json(base, "/api/config", {"provider": "openai", "model": "gui-saved-model"})
        assert status == 200 and updated["model"] == "gui-saved-model"
        status, again = _json(base, "/api/config")
        assert status == 200 and again["provider"] == "openai" and again["model"] == "gui-saved-model"
        assert again["config_warnings"]
    finally:
        _stop(server, thread)


def test_env_mock_without_key_can_create_web_job_and_effective_mock_is_reported(tmp_path, monkeypatch):
    server, thread, base, root = _start_server(tmp_path, monkeypatch)
    try:
        monkeypatch.delenv("ANKIAUTO_API_KEY", raising=False)
        monkeypatch.setenv("ANKIAUTO_MOCK", "1")
        status, cfg = _json(base, "/api/config")
        assert status == 200 and cfg["has_key"] is False and cfg["live_ready"] is True
        status, raw = _request(
            base,
            "/api/uploads?filename=env-mock.md",
            method="POST",
            data="高斯定理说明电场是有源的。".encode("utf-8"),
            headers={"X-AnkiAuto-Token": TOKEN, "Content-Type": "application/octet-stream"},
        )
        assert status == 201
        upload_id = json.loads(raw.decode("utf-8"))["id"]
        status, created = _json(
            base,
            "/api/jobs",
            {"upload_ids": [upload_id], "profile": "stem", "format": "apkg", "mock": False, "no_cache": True},
        )
        assert status == 202, created
        job_id = created["job_id"]
        deadline = time.time() + 8
        while time.time() < deadline:
            status, snapshot = _json(base, f"/api/jobs/{job_id}")
            if snapshot["status"] in ("done", "failed"):
                break
            time.sleep(0.04)
        assert snapshot["status"] == "succeeded", snapshot
        assert snapshot["mock"] is True
    finally:
        _stop(server, thread)


def test_http_pause_finishes_inflight_chunk_then_resume_continues(tmp_path, monkeypatch):
    text = "\n\n".join(
        f"# 第{i}节\n\n考点{name}包含一个核心定义，需要结合原文理解并准确复述，这是重要知识点。" for i, name in enumerate("甲乙丙", 1)
    )
    first_started = threading.Event()
    release_first = threading.Event()
    calls = []
    guard = threading.Lock()

    def fake_generate(cfg, profile, chunk):
        name = next(n for n in "甲乙丙" if f"考点{n}" in chunk)
        with guard:
            calls.append(name)
        if name == "甲":
            first_started.set()
            assert release_first.wait(timeout=4)
        return [Card(kind="def", front=f"考点{name}的含义是什么？", back="核心定义", tags=["控制"])]

    monkeypatch.setattr(service, "generate_cards", fake_generate)
    server, thread, base, root = _start_server(tmp_path, monkeypatch)
    try:
        status, raw = _request(
            base,
            "/api/uploads?filename=controls.md",
            method="POST",
            data=text.encode("utf-8"),
            headers={"X-AnkiAuto-Token": TOKEN, "Content-Type": "application/octet-stream"},
        )
        assert status == 201
        upload_id = json.loads(raw.decode("utf-8"))["id"]
        status, created = _json(
            base,
            "/api/jobs",
            {
                "upload_ids": [upload_id], "profile": "stem", "format": "apkg",
                "chunk_size": 200, "concurrency": 1, "mock": False, "no_cache": True,
            },
        )
        assert status == 202
        job_id = created["job_id"]
        assert first_started.wait(timeout=4)
        status, snap = _json(base, f"/api/jobs/{job_id}")
        assert snap["status"] == "running" and snap["concurrency"] == 1 and snap["total"] == 3

        status, paused = _json(base, f"/api/jobs/{job_id}/pause", {})
        assert status == 200 and paused["job"]["status"] == "paused"
        release_first.set()
        deadline = time.time() + 4
        while time.time() < deadline:
            snap = _json(base, f"/api/jobs/{job_id}")[1]
            if snap["completed"] == 1:
                break
            time.sleep(0.03)
        time.sleep(0.12)
        snap = _json(base, f"/api/jobs/{job_id}")[1]
        assert snap["status"] == "paused"
        assert snap["completed"] == 1 and calls == ["甲"]
        assert snap["chunks"][0]["status"] == "ok" and snap["chunks"][1]["status"] == "pending"
        assert snap["result_ready"] is False

        status, resumed = _json(base, f"/api/jobs/{job_id}/resume", {})
        assert status == 200 and resumed["job"]["status"] == "running"
        deadline = time.time() + 5
        while time.time() < deadline:
            snap = _json(base, f"/api/jobs/{job_id}")[1]
            if snap["status"] in ("succeeded", "partial", "failed"):
                break
            time.sleep(0.03)
        assert snap["status"] == "succeeded", snap
        assert calls == ["甲", "乙", "丙"]
        status, result = _json(base, f"/api/jobs/{job_id}/result")
        assert status == 200 and result["summary"]["accepted"] == 3
        assert [card["front"] for card in result["cards"]] == [f"考点{n}的含义是什么？" for n in "甲乙丙"]
        status, error = _json(base, f"/api/jobs/{job_id}/pause", {})
        assert status == 409
        status, error = _json(base, f"/api/jobs/{job_id}/resume", {})
        assert status == 409
    finally:
        release_first.set()
        _stop(server, thread)
