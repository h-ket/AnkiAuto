"""Failure recovery and quality-budget tests for the shared build service."""

from __future__ import annotations

import threading
import time
from pathlib import Path

from ankiauto import service
from ankiauto.llm import LLMError
from ankiauto.models import Card
from ankiauto.runtime import RunControl

BASE_CFG = {
    "chunk_size": 3000,
    "provider": "deepseek",
    "model": "deepseek-v4.1-flash",
    "base_url": "https://example.invalid/v1",
    "api_key": "test-key",
    "mock": False,
    "content_retry_delay": 0,
}


def _write(tmp_path: Path, name: str, text: str) -> Path:
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return path


def test_content_retry_recovers_from_one_malformed_reply(tmp_path, monkeypatch):
    calls = []

    def fake_generate(cfg, profile, text):
        calls.append(text)
        if len(calls) == 1:
            raise LLMError("invalid JSON", code="invalid_json")
        return [Card(kind="def", front="高斯定理的内容是什么？", back="电通量等于净电荷除以介电常数", tags=["测试"])]

    monkeypatch.setattr(service, "generate_cards", fake_generate)
    path = _write(tmp_path, "note.md", "# 高斯定理\n\n高斯定理是静电场的基本定理之一。")
    events = []
    outcome = service.build_cards([path], "stem", dict(BASE_CFG), cache_root=tmp_path, output_dir=tmp_path / "out", notify=events.append)
    assert outcome.exit_code == 0 and outcome.failures == 0
    assert len(calls) == 2
    assert [card.front for card in outcome.accepted] == ["高斯定理的内容是什么？"]
    done = [event for event in events if event.get("type") == "chunk_done"]
    assert len(done) == 1 and done[0]["status"] == "ok" and not done[0].get("recovered")


def test_truncated_reply_falls_back_to_smaller_pieces(tmp_path, monkeypatch):
    calls = []

    def fake_generate(cfg, profile, text):
        calls.append(len(text))
        if len(text) > 1500:
            raise LLMError("output truncated", code="truncated")
        return [Card(kind="def", front=f"第{len(calls)}个小分块的要点{len(text)}是什么？", back="摘自该小段的要点", tags=["恢复"])]

    monkeypatch.setattr(service, "generate_cards", fake_generate)
    paragraphs = "\n\n".join(f"第{i}段说明一个知识点，其中包含定义、条件和推导过程，需要认真理解。" * 8 for i in range(1, 7))
    path = _write(tmp_path, "long.md", "# 长章节\n\n" + paragraphs)
    assert 1200 <= len(path.read_text(encoding="utf-8")) <= 3000
    events = []
    outcome = service.build_cards([path], "stem", dict(BASE_CFG), cache_root=tmp_path, output_dir=tmp_path / "out", notify=events.append)
    assert outcome.exit_code == 0 and outcome.failures == 0
    assert len(calls) >= 4
    assert calls[:2] == [len(path.read_text(encoding="utf-8").strip()), len(path.read_text(encoding="utf-8").strip())]
    assert all(size < 1500 for size in calls[2:])
    assert len(outcome.accepted) == len(calls[2:])
    done = [event for event in events if event.get("type") == "chunk_done"]
    assert done[0]["status"] == "ok" and done[0]["recovered"] == "split"


def test_auth_failure_is_not_retried_or_split(tmp_path, monkeypatch):
    calls = []

    def fake_generate(cfg, profile, text):
        calls.append(text)
        raise LLMError("HTTP 401 invalid key", code="http_401")

    monkeypatch.setattr(service, "generate_cards", fake_generate)
    path = _write(tmp_path, "note.md", "# 标题\n\n" + "这是一段足够长的材料。" * 200)
    outcome = service.build_cards([path], "stem", dict(BASE_CFG), cache_root=tmp_path, output_dir=tmp_path / "out")
    assert outcome.exit_code == 1 and outcome.failures == 1
    assert len(calls) == 1
    assert "401" in outcome.failure_details[0]["error"]


def test_no_per_chunk_card_count_cap(tmp_path, monkeypatch):
    cards = [
        Card(kind="def", front=f"第{i}个知识点是什么？", back="这是对应知识点的说明", tags=["测试"])
        for i in range(1, 9)
    ]

    monkeypatch.setattr(service, "generate_cards", lambda cfg, profile, text: [Card(**{**c.__dict__, "tags": list(c.tags)}) for c in cards])
    path = _write(tmp_path, "note.md", "# 标题\n\n这是一段足够长的材料，包含多个知识点。")
    # Even a leftover setting from the old quality-cap version is ignored now.
    cfg = {**BASE_CFG, "max_cards_per_chunk": 2}
    outcome = service.build_cards([path], "stem", cfg, cache_root=tmp_path, output_dir=tmp_path / "out")
    assert outcome.exit_code == 0
    assert [card.front for card in outcome.accepted] == [f"第{i}个知识点是什么？" for i in range(1, 9)]
    assert outcome.dropped == []


def test_chunks_run_concurrently_and_keep_source_order(tmp_path, monkeypatch):
    import pytest

    names = "甲乙丙丁"
    text = "\n\n".join(f"# 第{i}节\n\n考点{name}包含一个核心定义，需要结合原文理解。" for i, name in enumerate(names, 1))
    path = _write(tmp_path, "parallel.md", text)
    gate = threading.Event()
    guard = threading.Lock()
    active = 0
    peak = 0
    started = []

    def fake_generate(cfg, profile, chunk):
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(peak, active)
            started.append(chunk)
            if len(started) >= 2:
                gate.set()
        if not gate.wait(timeout=3):
            raise AssertionError("chunks did not start concurrently")
        time.sleep(0.04)
        with guard:
            active -= 1
        name = next(n for n in names if f"考点{n}" in chunk)
        return [Card(kind="def", front=f"考点{name}的含义是什么？", back="核心定义", tags=["并发"])]

    monkeypatch.setattr(service, "generate_cards", fake_generate)
    cfg = {**BASE_CFG, "chunk_size": 120, "concurrency": 3}
    outcome = service.build_cards([path], "stem", cfg, cache_root=tmp_path, output_dir=tmp_path / "out")
    assert outcome.exit_code == 0
    assert len(outcome.chunks) == 4
    assert peak >= 2 and peak <= 3
    assert [card.front for card in outcome.accepted] == [f"考点{name}的含义是什么？" for name in names]
    assert [result.chunk.index for result in outcome.results] == [0, 1, 2, 3]


def test_run_control_pauses_between_chunks_until_resumed(tmp_path, monkeypatch):
    text = "\n\n".join(f"# 第{i}节\n\n考点{name}包含一个核心定义，需要结合原文理解。" for i, name in enumerate("甲乙丙", 1))
    path = _write(tmp_path, "pause.md", text)
    control = RunControl()
    guard = threading.Lock()
    first_started = threading.Event()
    release_first = threading.Event()
    calls = []

    def fake_generate(cfg, profile, chunk):
        name = next(n for n in "甲乙丙" if f"考点{n}" in chunk)
        with guard:
            calls.append(name)
        if name == "甲":
            first_started.set()
            assert release_first.wait(timeout=3)
        return [Card(kind="def", front=f"考点{name}的含义是什么？", back="核心定义", tags=["暂停"])]

    monkeypatch.setattr(service, "generate_cards", fake_generate)
    cfg = {**BASE_CFG, "chunk_size": 120, "concurrency": 1, "_control": control}
    holder = {}

    def worker():
        holder["outcome"] = service.build_cards([path], "stem", cfg, cache_root=tmp_path, output_dir=tmp_path / "out")

    control.pause()
    thread = threading.Thread(target=worker)
    thread.start()
    time.sleep(0.12)
    assert calls == [], "paused gate must prevent starting before the first chunk"
    control.resume()
    assert first_started.wait(timeout=2)
    control.pause()
    release_first.set()
    time.sleep(0.18)
    assert calls == ["甲"], "after pause only the in-flight chunk may finish"
    assert thread.is_alive() and "outcome" not in holder
    control.resume()
    thread.join(timeout=4)
    assert not thread.is_alive()
    outcome = holder["outcome"]
    assert outcome.exit_code == 0
    assert calls == ["甲", "乙", "丙"]
    assert [card.front for card in outcome.accepted] == [f"考点{name}的含义是什么？" for name in "甲乙丙"]
