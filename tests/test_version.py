"""One repository/product version, with explicit compatibility identifiers."""

from __future__ import annotations

import json
import threading
import urllib.request

import pytest

from ankiauto import __version__
from ankiauto.cache import CACHE_VERSION
from ankiauto.cli import main
from ankiauto.version import API_VERSION, APP_VERSION
from ankiauto.web import AnkiAutoHTTPServer

TOKEN = "version-test-token"


def _get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=10) as response:
        return response.read()


def test_single_product_version_and_separate_compatibility_ids():
    assert APP_VERSION == "0.6.0"
    assert __version__ == APP_VERSION
    assert API_VERSION == 1
    assert CACHE_VERSION == "6"


def test_cli_version_has_one_product_version_and_entrypoint_label(capsys):
    with pytest.raises(SystemExit) as exited:
        main(["--version"])
    assert exited.value.code == 0
    line = capsys.readouterr().out.strip()
    assert line == "AnkiAuto v0.6.0 (CLI)"


def test_web_subcommand_version_uses_same_product_version(capsys):
    with pytest.raises(SystemExit) as exited:
        main(["web", "--version"])
    assert exited.value.code == 0
    line = capsys.readouterr().out.strip()
    assert line == "AnkiAuto v0.6.0 (Web · API v1)"


def test_web_exposes_same_product_version_in_health_config_and_page_metadata(tmp_path, monkeypatch):
    monkeypatch.setenv("ANKIAUTO_API_KEY", "dummy-version-test-key")
    monkeypatch.setattr("ankiauto.config.config_path", lambda: tmp_path / "absent-user-config.toml")
    server = AnkiAutoHTTPServer(("127.0.0.1", 0), root=tmp_path / "app", token=TOKEN, quiet=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        health_req = urllib.request.Request(base + "/api/health", headers={"X-AnkiAuto-Token": TOKEN})
        with urllib.request.urlopen(health_req, timeout=10) as response:
            health = json.loads(response.read())
        assert health == {"ok": True, "version": "0.6.0", "api_version": 1}
        assert "web_version" not in health and "core_version" not in health

        req = urllib.request.Request(base + "/api/config", headers={"X-AnkiAuto-Token": TOKEN})
        with urllib.request.urlopen(req, timeout=10) as response:
            config = json.loads(response.read())
        assert config["version"] == APP_VERSION == "0.6.0"
        assert config["api_version"] == API_VERSION == 1
        assert "web_version" not in config and "core_version" not in config

        html = _get(f"{base}/?token={TOKEN}").decode("utf-8")
        assert '<meta name="ankiauto-version" content="0.6.0">' in html
        assert '<meta name="ankiauto-api-version" content="1">' in html
        assert "__ANKIAUTO_" not in html
        assert 'name="ankiauto-web-version"' not in html
        assert 'name="ankiauto-core-version"' not in html
        # The footer is rendered by app.js from the same product version meta.
        assert "v${APP_VERSION} · Web · API v${API_VERSION}" in _get(base + "/static/app.js").decode("utf-8")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        server.cleanup()
