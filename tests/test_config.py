from __future__ import annotations

from pathlib import Path

import pytest

from ankiauto.cli import main
from ankiauto.config import ConfigError, load_config
from ankiauto.service import check_ready

ROOT = Path(__file__).resolve().parent.parent
SAMPLES = ROOT / "samples"


def _files(tmp_path: Path) -> tuple[Path, Path]:
    project = tmp_path / "project"
    project.mkdir()
    user = tmp_path / "user" / "config.toml"
    user.parent.mkdir()
    return project, user


def test_project_config_overrides_user_config_contrary_to_old_behavior(tmp_path, monkeypatch, capsys):
    project, user = _files(tmp_path)
    (project / "ankiauto.toml").write_text(
        'provider = "openai"\nmodel = "project-model"\nbase_url = "https://project.invalid/v1"\n'
        "chunk_size = 1111\ntemperature = 0.1\ntimeout = 111\nmax_retries = 2\nconcurrency = 2\n",
        encoding="utf-8",
    )
    user.write_text(
        'provider = "gemini"\nmodel = "user-model"\nbase_url = "https://user.invalid/v1"\n'
        "chunk_size = 2222\ntemperature = 0.9\ntimeout = 222\nmax_retries = 4\nconcurrency = 4\n",
        encoding="utf-8",
    )
    monkeypatch.setattr("ankiauto.config.config_path", lambda: user)
    cfg = load_config({}, project_dir=project)
    assert cfg["provider"] == "openai" and cfg["model"] == "project-model"
    assert cfg["base_url"] == "https://project.invalid/v1" and cfg["chunk_size"] == 1111
    assert cfg["temperature"] == 0.1 and cfg["timeout"] == 111
    assert cfg["max_retries"] == 2 and cfg["concurrency"] == 2
    assert len(cfg["config_warnings"]) == 1
    warning = cfg["config_warnings"][0]
    assert "项目配置优先" in warning and "provider" in warning and "model" in warning
    assert "user.invalid" not in warning and str(tmp_path) not in warning
    assert "配置冲突" in capsys.readouterr().err

    # CLI still outranks both files; fields overridden by CLI are not reported.
    cli = load_config({"model": "cli-model", "timeout": 99}, project_dir=project)
    assert cli["model"] == "cli-model" and cli["timeout"] == 99
    assert "model" not in cli["config_warnings"][0] and "timeout" not in cli["config_warnings"][0]


def test_same_project_and_user_values_need_no_warning(tmp_path, monkeypatch, capsys):
    project, user = _files(tmp_path)
    (project / "ankiauto.toml").write_text('provider = "openai"\nmodel = "m"\n', encoding="utf-8")
    user.write_text('provider = "openai"\nmodel = "m"\n', encoding="utf-8")
    monkeypatch.setattr("ankiauto.config.config_path", lambda: user)
    cfg = load_config({}, project_dir=project)
    assert cfg["config_warnings"] == []
    assert "配置冲突" not in capsys.readouterr().err


@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ('chunk_size = "abc"', "chunk_size 必须是整数"),
        ("chunk_size = 0", "chunk_size 需在 1–20000 之间"),
        ("temperature = 9.5", "temperature 需在 0–2 之间"),
        ('max_retries = "many"', "max_retries 必须是整数"),
        ("concurrency = 99", "concurrency 需在 1–8 之间"),
        ("timeout = nan", "timeout 必须是整数"),
    ],
)
def test_invalid_numeric_config_has_readable_error(tmp_path, monkeypatch, line, expected):
    project, user = _files(tmp_path)
    (project / "ankiauto.toml").write_text(line + "\n", encoding="utf-8")
    monkeypatch.setattr("ankiauto.config.config_path", lambda: user)
    with pytest.raises(ConfigError) as raised:
        load_config({}, project_dir=project)
    assert expected in str(raised.value)


def test_cli_bad_numeric_config_exits_2_without_traceback(tmp_path, monkeypatch, capsys):
    project, user = _files(tmp_path)
    (project / "ankiauto.toml").write_text('chunk_size = "abc"\n', encoding="utf-8")
    monkeypatch.chdir(project)
    monkeypatch.setattr("ankiauto.config.config_path", lambda: user)
    code = main(["build", str(SAMPLES / "stem.md"), "--profile", "stem", "--mock"])
    captured = capsys.readouterr()
    assert code == 2
    assert "chunk_size 必须是整数" in captured.err and "Traceback" not in captured.err


def test_environment_mock_satisfies_live_readiness_without_a_key(tmp_path, monkeypatch):
    project, user = _files(tmp_path)
    monkeypatch.setattr("ankiauto.config.config_path", lambda: user)
    monkeypatch.setenv("ANKIAUTO_MOCK", "1")
    monkeypatch.delenv("ANKIAUTO_API_KEY", raising=False)
    cfg = load_config({}, project_dir=project)
    cfg["mock"] = False
    check_ready(cfg)  # must not raise: env mock is effective even if the job flag is false
