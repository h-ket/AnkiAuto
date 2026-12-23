import json
from pathlib import Path

import pytest

from ankiauto.cli import main

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


@pytest.fixture
def workspace(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    return tmp_path


@pytest.mark.parametrize("profile,sample", [("stem", "stem.md"), ("politics", "politics.md"), ("lang", "lang.md")])
def test_build_mock_end_to_end(workspace, profile, sample):
    code = main(
        [
            "build",
            str(SAMPLES / sample),
            "--profile",
            profile,
            "--mock",
            "--format",
            "both",
            "--deck",
            f"Test {profile}",
            "--report",
            "report.json",
        ]
    )
    assert code == 0
    outputs = list(workspace.glob("*.apkg"))
    assert len(outputs) == 1 and outputs[0].stat().st_size > 0
    report = json.loads((workspace / "report.json").read_text(encoding="utf-8"))
    assert report["cards"] > 0
    assert report["profile"] == profile


def test_dry_run_needs_no_api_key(workspace):
    code = main(["build", str(SAMPLES / "stem.md"), "--profile", "stem", "--dry-run"])
    assert code == 0


def test_missing_input_is_an_error(workspace):
    assert main(["build", "nope.md", "--profile", "stem", "--mock"]) == 2


def test_second_run_uses_cache(workspace, capsys):
    args = ["build", str(SAMPLES / "stem.md"), "--profile", "stem", "--mock", "--format", "csv"]
    assert main(args) == 0
    capsys.readouterr()
    assert main(args) == 0
    captured = capsys.readouterr()
    assert "缓存" in captured.out


def test_profiles_and_prompt_commands(workspace, capsys):
    assert main(["profiles"]) == 0
    out = capsys.readouterr().out
    for name in ("stem", "politics", "lang"):
        assert name in out

    assert main(["prompt", "politics"]) == 0
    assert "逐字" in capsys.readouterr().out


def test_providers_lists_presets_and_key_env(workspace, capsys):
    assert main(["providers"]) == 0
    out = capsys.readouterr().out
    for name in ("deepseek", "openai", "gemini", "openrouter", "ollama"):
        assert name in out
    assert "DEEPSEEK_API_KEY" in out


def test_models_reports_unreachable_endpoint(workspace, capsys):
    code = main(["models", "--provider", "openai", "--base-url", "http://127.0.0.1:9/v1"])
    assert code == 1
    assert "无法连接" in capsys.readouterr().err


def test_opencode_go_preset_matches_live_api():
    from ankiauto.config import PROVIDER_PRESETS

    preset = PROVIDER_PRESETS["opencode-go"]
    assert preset["base_url"] == "https://opencode.ai/inference/go/openai/v1"
    assert preset["model"] == "deepseek-v4.1-flash"
    assert preset["key_env"] == "OPENCODE_API_KEY"
