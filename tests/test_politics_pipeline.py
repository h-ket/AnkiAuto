"""Tests for the two-stage politics pipeline: knowledge plan → typed cards → guide."""

from __future__ import annotations

import json
import sqlite3
import zipfile
from dataclasses import asdict
from pathlib import Path

from ankiauto import politics_pipeline, service
from ankiauto.models import Card, Chunk, KnowledgePoint
from ankiauto.politics_pipeline import generate_politics_chunk, interpret_plan
from ankiauto.profiles import PROFILES
from ankiauto.validate import validate_all
from ankiauto.web import serialize_outcome

POLITICS = PROFILES["politics"]
TEXT = (
    "社会存在决定社会意识，社会意识对社会存在具有能动的反作用。"
    "2017年10月，党的十九大把习近平新时代中国特色社会主义思想确立为党的指导思想。"
)
BASE_CFG = {
    "chunk_size": 3000,
    "provider": "deepseek",
    "model": "deepseek-v4.1-flash",
    "base_url": "https://example.invalid/v1",
    "api_key": "test-key",
    "mock": False,
    "content_retry_delay": 0,
}


def _chunk(text: str = TEXT) -> Chunk:
    return Chunk(text=text, source="politics.md", index=0, heading="一、社会历史观")


def _plan_payload() -> dict:
    first, second = TEXT.split("。", 1)
    first += "。"
    second = second.strip()
    common = {"importance": "core", "why": "这是常考核心考点，也是后续理解的基础。", "miss_risk": "容易记反方向或漏掉限定词。"}
    return {
        "section_title": "一、社会历史观的基本问题",
        "theme": "说明社会存在与社会意识的辩证关系，以及新时代指导思想的确立。",
        "knowledge_points": [
            {
                "id": "kp_point",
                "topic": "社会存在与社会意识的辩证关系",
                "statement": "社会存在决定社会意识，社会意识对社会存在具有能动的反作用",
                "kind": "point",
                "route_reason": "这是需要完整理解和回答的核心原理，适合要点简答。",
                "evidence": first,
                "focus": "",
                "contrast": [],
                **common,
            },
            {
                "id": "kp_quote",
                "topic": "社会意识的能动反作用",
                "statement": "社会意识对社会存在具有能动的反作用",
                "kind": "quote",
                "route_reason": "“能动的”是容易漏掉的精确限定词，适合原文填空。",
                "evidence": first,
                "focus": "能动的反作用",
                "contrast": [],
                **common,
            },
            {
                "id": "kp_dist",
                "topic": "社会存在与社会意识的不同作用",
                "statement": "社会存在决定社会意识，社会意识对社会存在具有能动的反作用",
                "kind": "distinguish",
                "route_reason": "两个概念的作用方向容易混淆，原文同时给出双方解释。",
                "evidence": first,
                "focus": "",
                "contrast": ["社会存在", "社会意识"],
                **common,
            },
            {
                "id": "kp_time",
                "topic": "党的十九大确立指导思想",
                "statement": "党的十九大把习近平新时代中国特色社会主义思想确立为党的指导思想",
                "kind": "time",
                "route_reason": "这是明确的会议与理论地位对应关系，适合时间线。",
                "evidence": second,
                "focus": "党的十九大",
                "contrast": [],
                **common,
            },
        ],
        "skipped": [
            {"topic": "会议召开的季节描述", "reason": "背景铺陈，对考试和理解没有独立价值"},
        ],
    }


def _writer_payload() -> dict:
    # Use full source as evidence so each valid card can satisfy verbatim gates.
    return {
        "cards": [
            {
                "id": "kp_point",
                "kind": "point",
                "front": "社会存在和社会意识是什么关系？",
                "back": "社会存在决定社会意识，社会意识对社会存在具有能动的反作用。",
                "evidence": TEXT.split("。", 1)[0] + "。",
                "tags": ["唯物史观"],
            },
            {
                "id": "kp_quote",
                "kind": "quote",
                "front": "社会意识对社会存在具有{{c1::能动的反作用}}。",
                "back": "",
                "evidence": TEXT.split("。", 1)[0] + "。",
                "tags": ["唯物史观", "易漏词"],
            },
            {
                "id": "kp_dist",
                "kind": "distinguish",
                "front": "社会存在和社会意识的作用有什么不同？",
                "back": "社会存在：决定社会意识 ｜ 社会意识：对社会存在具有能动的反作用",
                "evidence": TEXT.split("。", 1)[0] + "。",
                "tags": ["唯物史观", "易混辨析"],
            },
            {
                "id": "kp_time",
                "kind": "time",
                "front": "习近平新时代中国特色社会主义思想是在哪次会议上被确立为党的指导思想的？",
                "back": "党的十九大",
                "evidence": TEXT.split("。", 1)[1].strip(),
                "tags": ["习思想"],
            },
            {
                "id": "kp_point",
                "kind": "quote",
                "front": "错误的卡型也应该被拒绝？",
                "back": "",
                "evidence": TEXT,
                "tags": [],
            },
            {
                "id": "ghost",
                "kind": "quote",
                "front": "不在计划里的卡应该被拒绝？",
                "back": "",
                "evidence": TEXT,
                "tags": [],
            },
        ]
    }


def test_interpret_plan_enforces_value_evidence_and_route_metadata():
    payload = _plan_payload()
    payload["knowledge_points"].extend(
        [
            {
                "id": "bad_quote",
                "topic": "没有关键词的填空",
                "statement": "社会存在决定社会意识",
                "kind": "quote",
                "importance": "important",
                "why": "有用",
                "route_reason": "适合填空",
                "evidence": TEXT,
                "focus": "",
            },
            {
                "id": "fake",
                "topic": "编造知识点",
                "statement": "社会意识决定社会存在",
                "kind": "point",
                "importance": "core",
                "why": "常考",
                "route_reason": "问答",
                "evidence": "原文根本没有这句话。",
                "focus": "",
            },
            {
                "id": "low_value",
                "topic": "普通背景",
                "statement": "社会存在决定社会意识",
                "kind": "point",
                "importance": "nice-to-have",
                "why": "随便看看",
                "route_reason": "问答",
                "evidence": TEXT,
                "focus": "",
            },
        ]
    )
    points, skipped, title, theme = interpret_plan(payload, _chunk())
    assert [point.id for point in points] == ["kp_point", "kp_quote", "kp_dist", "kp_time"]
    assert [point.kind for point in points] == ["point", "quote", "distinguish", "time"]
    assert points[1].focus == "能动的反作用"
    assert points[2].contrast == ["社会存在", "社会意识"]
    assert title.startswith("一、社会历史观")
    assert "社会存在" in theme
    reasons = " ".join(item["reason"] for item in skipped)
    assert "focus" in reasons and "evidence" in reasons and "importance" in reasons
    assert any(item["topic"] == "会议召开的季节描述" for item in skipped)


def test_two_stage_generation_forces_declared_types_and_rejects_off_plan_cards(monkeypatch):
    calls = []

    def fake_chat(cfg, system, user):
        calls.append((system, user))
        if len(calls) == 1:
            assert "knowledge_points" in system and "不出题" in system and "不写卡片" in system
            return json.dumps(_plan_payload(), ensure_ascii=False)
        assert "approved_plan" in user and "不要重新挑选知识点" in system
        return json.dumps(_writer_payload(), ensure_ascii=False)

    monkeypatch.setattr(politics_pipeline, "chat", fake_chat)
    cards, meta = generate_politics_chunk(dict(BASE_CFG), _chunk())
    assert len(calls) == 2
    assert len(cards) == 6
    assert [point["id"] for point in meta["knowledge_points"]] == ["kp_point", "kp_quote", "kp_dist", "kp_time"]
    chunk = _chunk()
    kept, dropped = validate_all(cards, chunk, POLITICS)
    assert [card.kind for card in kept] == ["point", "quote", "distinguish", "time"]
    assert len(dropped) == 2
    reasons = " | ".join(drop.reason for drop in dropped)
    assert "does not match planned kind point" in reasons
    assert "not in the approved knowledge plan" in reasons
    # Internal plan metadata travels with the card object only; exported card
    # fields (front/back/tags/kind) are left untouched.
    assert kept[0].fields["_kp_id"] == "kp_point"
    assert kept[0].front == "社会存在和社会意识是什么关系？"


def _fake_generate(cfg, chunk):
    cards, meta = [], _plan_payload()
    # Feed writer output through the real parser and validators? Service will
    # validate; here simply build equivalent raw cards with plan metadata.
    parsed, _issues = politics_pipeline.cards_from_plan_payload(_writer_payload(), interpret_plan(meta, chunk)[0])
    meta_data = {
        "section_title": "一、社会历史观的基本问题",
        "theme": "社会存在与社会意识的辩证关系",
        "knowledge_points": [asdict(point) for point in interpret_plan(meta, chunk)[0]],
        "skipped": meta["skipped"],
    }
    # Keep the four valid candidates; parser rejects wrong/ghost via fields.
    return parsed, meta_data


def test_build_writes_pure_anki_exports_plus_intermediate_guide_and_reuses_meta_cache(tmp_path, monkeypatch):
    monkeypatch.setattr(service, "generate_politics_chunk", _fake_generate)
    source = tmp_path / "politics.md"
    source.write_text("# 一、社会历史观\n\n" + TEXT, encoding="utf-8")
    first = service.build_cards(
        [source],
        "politics",
        {**BASE_CFG, "content_retries": 0},
        fmt="both",
        cache_root=tmp_path / "cache",
        output_dir=tmp_path / "out1",
    )
    assert first.exit_code == 0
    assert [card.kind for card in first.accepted] == ["point", "quote", "distinguish", "time"]
    kinds = [path.suffix for path in first.outputs]
    assert kinds == [".csv", ".apkg", ".md"]
    guide = next(path for path in first.outputs if path.suffix == ".md")
    guide_text = guide.read_text(encoding="utf-8")
    assert "中间学习资料" in guide_text and "为什么值得学" in guide_text and "为什么用这种卡型" in guide_text
    assert "社会存在与社会意识的辩证关系" in guide_text
    assert "原文依据" in guide_text and "未进入计划的内容" in guide_text
    assert "_kp_id" not in guide_text and "计划元数据" not in guide_text
    serialized = serialize_outcome("guide-job", first)
    serialized_guide = next(item for item in serialized["outputs"] if item["kind"] == "md")
    assert serialized_guide["role"] == "intermediate"
    assert serialized_guide["preview_url"] == f"/api/jobs/guide-job/files/{serialized_guide['index']}/text"
    assert all("preview_url" not in item for item in serialized["outputs"] if item["kind"] != "md")

    csv_text = next(path for path in first.outputs if path.suffix == ".csv").read_text(encoding="utf-8-sig")
    assert csv_text.splitlines()[0] == "front,back,tags,kind"
    assert "_kp_" not in csv_text and "为什么值得学" not in csv_text

    apkg = next(path for path in first.outputs if path.suffix == ".apkg")
    with zipfile.ZipFile(apkg) as archive:
        raw_db = archive.read("collection.anki2")
    db = sqlite3.connect(":memory:")
    try:
        db.deserialize(raw_db)
        rows = db.execute("select flds, tags from notes order by id").fetchall()
        assert len(rows) == 4
        for flds, tags in rows:
            assert len(flds.split("\x1f")) == 2
            assert "_kp_" not in flds and "_kp_" not in tags
            assert "为什么值得学" not in flds
    finally:
        db.close()

    assert first.study_map is not None
    assert first.study_map["totals"] == {
        "points": 4,
        "core": 4,
        "important": 0,
        "cards": 4,
        "by_kind": {"point": 1, "quote": 1, "distinguish": 1, "time": 1},
    }
    assert first.results[0].knowledge[0].topic == "社会存在与社会意识的辩证关系"

    second = service.build_cards(
        [source],
        "politics",
        BASE_CFG,
        fmt="apkg",
        cache_root=tmp_path / "cache",
        output_dir=tmp_path / "out2",
    )
    assert second.exit_code == 0 and second.cached_count == 1
    assert len(second.accepted) == 4
    assert len(second.results[0].knowledge) == 4
    assert second.results[0].plan_theme == "社会存在与社会意识的辩证关系"
    assert next(path for path in second.outputs if path.suffix == ".md").exists()


def test_politics_quality_allows_single_core_point_statement_but_keeps_type_route():
    chunk = _chunk()
    single = Card(
        kind="point",
        front="社会存在和社会意识是什么关系？",
        back="社会存在决定社会意识，社会意识对社会存在具有能动的反作用。",
        evidence=TEXT.split("。", 1)[0] + "。",
        fields={"_expected_kind": "point", "_kp_id": "kp_point"},
    )
    wrong = Card(
        kind="quote",
        front="社会存在决定{{c1::社会意识}}。",
        back="",
        evidence=TEXT.split("。", 1)[0] + "。",
        fields={"_expected_kind": "point", "_kp_id": "kp_point"},
    )
    kept, dropped = validate_all([single, wrong], chunk, POLITICS)
    assert kept == [single]
    assert dropped[0].reason == "card kind quote does not match planned kind point"


def test_apply_is_an_optional_grounded_extra_card_for_an_approved_point():
    point = KnowledgePoint(
        id="p1", topic="社会存在与社会意识的关系", statement="社会存在决定社会意识",
        kind="point", importance="core", why="核心原理", route_reason="适合简答",
        evidence="社会存在决定社会意识", source="politics.md", chunk=0,
    )
    payload = {"cards": [
        {"id": "p1", "kind": "point", "front": "社会存在和社会意识的关系是什么？", "back": "社会存在决定社会意识", "evidence": "社会存在决定社会意识", "tags": ["唯物史观"]},
        {"id": "p1::apply", "kind": "apply", "front": "根据社会存在与社会意识的关系，社会存在发生变化时，社会意识最终会怎样？", "back": "社会存在决定社会意识", "evidence": "社会存在决定社会意识", "tags": ["唯物史观"], "operation": "application", "basis": ["社会存在决定社会意识"], "answer_basis": ["社会存在决定社会意识"]},
    ]}
    cards, _issues = politics_pipeline.cards_from_plan_payload(payload, [point])
    assert [card.kind for card in cards] == ["point", "apply"]
    variant = cards[1]
    assert variant.fields["_kp_id"] == "p1" and variant.fields["_variant_of"] == "p1"
    assert variant.fields["_expected_kind"] == "apply" and variant.fields["_variant_operation"] == "application"
    kept, dropped = validate_all(cards, _chunk("社会存在决定社会意识"), POLITICS)
    assert len(kept) == 2 and dropped == []
    rejected = politics_pipeline.interpret_plan({"knowledge_points": [{
        "id": "p1", "topic": "x", "statement": "社会存在决定社会意识", "kind": "apply",
        "importance": "core", "why": "x", "route_reason": "x", "evidence": "社会存在决定社会意识",
    }]}, _chunk("社会存在决定社会意识"))
    assert rejected[0] == [] and "附加卡" in rejected[1][0]["reason"]
