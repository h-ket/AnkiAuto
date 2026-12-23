"""Focused tests for the shared service layer used by CLI and web GUI."""

from __future__ import annotations

from pathlib import Path

from ankiauto import service
from ankiauto.models import Card

SAMPLES = Path(__file__).resolve().parent.parent / "samples"


def test_mock_and_live_cache_entries_never_mix(tmp_path, monkeypatch):
    original_generate = service.generate_cards
    modes: list[bool] = []

    def fake_generate(cfg, profile, text):
        modes.append(bool(cfg.get("mock")))
        if cfg.get("mock"):
            return original_generate(cfg, profile, text)
        return [Card(kind="def", front="真实模型生成的问题是什么？", back="真实回答", tags=["live"])]

    monkeypatch.setattr(service, "generate_cards", fake_generate)
    live_cfg = {
        "chunk_size": 3000,
        "provider": "deepseek",
        "model": "deepseek-v4.1-flash",
        "base_url": "https://example.invalid/v1",
        "api_key": "test-key",
        "mock": False,
    }
    mock_cfg = {"chunk_size": 3000, "model": "deepseek-v4.1-flash", "mock": True}
    input_path = SAMPLES / "stem.md"

    live = service.build_cards([input_path], "stem", live_cfg, cache_root=tmp_path, output_dir=tmp_path / "live")
    assert live.exit_code == 0
    assert [card.tags for card in live.accepted] == [["live"]]
    assert live.cached_count == 0
    assert modes == [False]

    again = service.build_cards([input_path], "stem", live_cfg, cache_root=tmp_path, output_dir=tmp_path / "live2")
    assert again.cached_count == 1
    assert [card.tags for card in again.accepted] == [["live"]]
    assert modes == [False], "real cached chunk should not call the model again"

    mocked = service.build_cards([input_path], "stem", mock_cfg, cache_root=tmp_path, output_dir=tmp_path / "mock")
    assert mocked.exit_code == 0
    assert len(mocked.accepted) == 2
    assert all("mock" in card.tags for card in mocked.accepted)
    assert mocked.cached_count == 0
    assert modes == [False, True], "mock build must not serve a real cached result"

    mocked_again = service.build_cards([input_path], "stem", mock_cfg, cache_root=tmp_path, output_dir=tmp_path / "mock2")
    assert mocked_again.cached_count == 1
    assert len(mocked_again.accepted) == 2
    assert modes == [False, True], "repeat mock build hits its own cache"
