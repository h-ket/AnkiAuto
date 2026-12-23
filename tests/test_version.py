"""CLI and Web have explicit independent product versions and compatibility IDs."""

from __future__ import annotations

import json
import threading
import urllib.request

import pytest

from ankiauto import __version__
from ankiauto.cache import CACHE_VERSION
from ankiauto.cli import main
from ankiauto.version import API_VERSION, CLI_VERSION, CORE_VERSION, WEB_VERSION
from ankiauto.web import AnkiAutoHTTPServer

TOKEN = "version-test-token"


def _get(url: str) -> bytes:
    with urllib.request.urlopen(url, timeout=10) as response:
        return response.read()


def test_product_versions_and_compatibility_ids_are_separate():
    assert CLI_VERSION == "0.2.0"
    assert WEB_VERSION == "0.2.0"
    assert CORE_VERSION == "0.2.0"
    assert __version__ == CORE_VERSION
    assert API_VERSION == 1
    assert CACHE_VERSION == "5"


def test_cli_version_identifies_cli_not_web(capsys):
    with pytest.raises(SystemExit) as exited:
        main(["--version"])
    assert exited.value.code == 0
    line = capsys.readouterr().out.strip()
    assert line == "AnkiAuto CLI v0.2.0 (Core v0.2.0)"
    assert "Web" not in line


def test_web_subcommand_version_identifies_web_product_and_compat_versions(capsys):
    with pytest.raises(SystemExit) as exited:
        main(["web", "--version"])
    assert exited.value.code == 0
    line = capsys.readouterr().out.strip()
    assert line == "AnkiAuto Web v0.2.0 (Core v0.2.0, API v1)"


def test_web_exposes_explicit_versions_in_health_config_and_page_metadata(tmp_path, monkeypatch):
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
        assert health == {"ok": True, "web_version": "0.2.0", "core_version": "0.2.0", "api_version": 1}
        assert "version" not in health

        req = urllib.request.Request(base + "/api/config", headers={"X-AnkiAuto-Token": TOKEN})
        with urllib.request.urlopen(req, timeout=10) as response:
            config = json.loads(response.read())
        assert config["web_version"] == WEB_VERSION == "0.2.0"
        assert config["core_version"] == CORE_VERSION == "0.2.0"
        assert config["api_version"] == API_VERSION == 1
        assert "version" not in config

        html = _get(f"{base}/?token={TOKEN}").decode("utf-8")
        assert '<meta name="ankiauto-web-version" content="0.2.0">' in html
        assert '<meta name="ankiauto-core-version" content="0.2.0">' in html
        assert '<meta name="ankiauto-api-version" content="1">' in html
        assert "__ANKIAUTO_" not in html
        assert 'name="ankiauto-version"' not in html
        # The footer is rendered by app.js from these explicit meta tags.
        assert "Web v${WEB_VERSION} · Core v${CORE_VERSION} · API v${API_VERSION}" in _get(base + "/static/app.js").decode("utf-8")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        server.cleanup()
