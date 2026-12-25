"""Two-stage politics generator.

Stage 1 builds an explicit knowledge-point plan (what is worth learning and
why each point suits one card type). Stage 2 only turns approved points into
pure Anki cards. The plan is an intermediate artifact: it never changes the
exported card schema or injects metadata into Anki notes.
"""

from __future__ import annotations

import json
import re
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .llm import LLMError, _as_str, _as_tags, _extract_json, chat, variant_fields
from .constants import (
    IMPORTANCE_LABELS,
    KIND_LABELS,
    QUOTE_FOCUS_MAX_CHARS,
    QUOTE_FOCUS_MIN_CHARS,
)
from .models import Card, Chunk, Drop, KnowledgePoint
from .profiles import PROMPT_DIR, get_profile
from .validate import _norm_loose

_CLOZE_FOCUS = re.compile(r"\{\{c\d+::(.+?)\}\}")
_TIME_CUE = re.compile(
    r"(\d{4}|[〇零一二三四五六七八九十百千]+年|\d+月|[〇零一二三四五六七八九十百]+大|代表大会|全会|会议|革命|战争|成立|诞生|召开|签订|发表)"
)
_IMPORTANCE = {"core": "core", "核心": "core", "必背": "core", "important": "important", "重要": "important"}


def _prompt_path(name: str) -> Path:
    for base in (PROMPT_DIR, Path(__file__).resolve().parent / "prompts"):
        path = base / name
        if path.exists():
            return path
    raise FileNotFoundError(f"prompt file missing: {name}")


def plan_prompt() -> str:
    return _prompt_path("politics_plan.md").read_text(encoding="utf-8")


def cards_prompt() -> str:
    return _prompt_path("politics_cards.md").read_text(encoding="utf-8")


def prompt_fingerprint() -> str:
    return plan_prompt() + "\n\n---cards---\n\n" + cards_prompt()


def _clean_skipped(payload: Any) -> list[dict[str, str]]:
    skipped: list[dict[str, str]] = []
    if not isinstance(payload, list):
        return skipped
    for raw in payload[:80]:
        if not isinstance(raw, dict):
            continue
        topic = _as_str(raw.get("topic"))
        reason = _as_str(raw.get("reason")) or "未说明原因"
        if topic:
            skipped.append({"topic": topic, "reason": reason})
    return skipped


def interpret_plan(payload: dict[str, Any], chunk: Chunk) -> tuple[list[KnowledgePoint], list[dict[str, str]], str, str]:
    """Validate the planning response; invalid entries are kept only as skipped notes."""
    profile = get_profile("politics")
    raw_points = payload.get("knowledge_points")
    if not isinstance(raw_points, list):
        raise LLMError('model JSON has no "knowledge_points" list', code="bad_shape")
    title = _as_str(payload.get("section_title")) or chunk.heading or chunk.label
    theme = _as_str(payload.get("theme"))
    skipped = _clean_skipped(payload.get("skipped"))
    source_norm = _norm_loose(chunk.text)
    points: list[KnowledgePoint] = []
    seen_ids: set[str] = set()

    def reject(topic: str, reason: str) -> None:
        skipped.append({"topic": topic or "未命名知识点", "reason": f"计划未采纳：{reason}"})

    for index, raw in enumerate(raw_points, start=1):
        if not isinstance(raw, dict):
            reject("", "条目不是对象")
            continue
        raw_id = _as_str(raw.get("id")) or f"kp{index}"
        topic = _as_str(raw.get("topic"))
        if raw_id in seen_ids:
            reject(topic, f"知识点 id 重复：{raw_id}")
            continue
        kind = _as_str(raw.get("kind")).lower()
        if kind == "apply":
            reject(topic, "apply 变式只能作为已批准知识点的附加卡，不能作为主路线")
            continue
        if kind not in profile.kinds:
            reject(topic, f"未知卡型 {kind or '(空)'}")
            continue
        importance = _IMPORTANCE.get(_as_str(raw.get("importance")).lower())
        if not importance:
            reject(topic, "importance 不是 core / important（价值不足的内容不进入计划）")
            continue
        evidence = _as_str(raw.get("evidence"))
        evidence_norm = _norm_loose(evidence)
        if not evidence_norm or evidence_norm not in source_norm:
            reject(topic, "evidence 不是当前分块的原文连续文字")
            continue
        statement = _as_str(raw.get("statement"))
        if not statement or _norm_loose(statement) not in evidence_norm:
            reject(topic, "statement 不是 evidence 中的原文")
            continue
        why = _as_str(raw.get("why"))
        route_reason = _as_str(raw.get("route_reason"))
        if not topic or not why or not route_reason:
            reject(topic, "缺少 topic / why / route_reason，价值或卡型理由不完整")
            continue
        focus = _as_str(raw.get("focus")).strip()
        match = _CLOZE_FOCUS.fullmatch(focus)
        if match:
            focus = match.group(1).strip()
        raw_contrast = raw.get("contrast")
        contrast: list[str] = []
        if isinstance(raw_contrast, list):
            contrast = [_as_str(item) for item in raw_contrast if _as_str(item)]
        elif isinstance(raw_contrast, str) and raw_contrast.strip():
            contrast = [item.strip() for item in re.split(r"[、,，/｜|]", raw_contrast) if item.strip()]
        if kind == "quote":
            focus_norm = _norm_loose(focus)
            if not focus_norm or focus_norm not in evidence_norm:
                reject(topic, "quote 缺少可在原文定位的 focus 关键词")
                continue
            if not QUOTE_FOCUS_MIN_CHARS <= len(focus_norm) <= QUOTE_FOCUS_MAX_CHARS:
                reject(topic, f"quote 的 focus 应为 {QUOTE_FOCUS_MIN_CHARS}–{QUOTE_FOCUS_MAX_CHARS} 字的精确关键词，而非整句或单字")
                continue
        elif kind == "distinguish":
            if len(contrast) != 2 or any(_norm_loose(item) not in evidence_norm for item in contrast):
                reject(topic, "distinguish 必须给出原文中的两个易混概念名称 contrast")
                continue
        elif kind == "time":
            if not _norm_loose(focus) or _norm_loose(focus) not in evidence_norm:
                reject(topic, "time 缺少原文中的时间/会议/事件答案 focus")
                continue
            if not _TIME_CUE.search(evidence) or not _TIME_CUE.search(focus):
                reject(topic, "time 缺少明确年份、会议或事件线索")
                continue
        seen_ids.add(raw_id)
        points.append(
            KnowledgePoint(
                id=raw_id,
                topic=topic,
                statement=statement,
                kind=kind,
                importance=importance,
                why=why,
                route_reason=route_reason,
                evidence=evidence,
                focus=focus,
                contrast=contrast if kind == "distinguish" else [],
                miss_risk=_as_str(raw.get("miss_risk")),
                source=chunk.source,
                chunk=chunk.index,
            )
        )
    return points, skipped, title, theme


def plan_chunk(cfg: dict, chunk: Chunk) -> tuple[list[KnowledgePoint], list[dict[str, str]], str, str]:
    heading = chunk.heading or "（未提供章节标题）"
    user = (
        f"<heading>\n{heading}\n</heading>\n\n"
        f"<source>\n{chunk.text}\n</source>\n\n"
        f"章节标识：{chunk.label}；字符数：{len(chunk.text)}。"
    )
    content = chat(cfg, plan_prompt(), user)
    return interpret_plan(_extract_json(content), chunk)


def cards_from_plan_payload(
    payload: dict[str, Any], points: list[KnowledgePoint]
) -> tuple[list[Card], list[dict[str, str]]]:
    """Attach stage-2 cards to their approved plan entries.

    Invalid/mismatched/extra outputs become normal cards carrying a plan defect,
    so the deterministic validator reports them in the dropped list instead of
    silently accepting an off-plan card.
    """
    raw_cards = payload.get("cards")
    if not isinstance(raw_cards, list):
        raise LLMError('model JSON has no "cards" list', code="bad_shape")
    plan = {point.id: point for point in points}
    seen: set[str] = set()
    cards: list[Card] = []
    for raw in raw_cards:
        if not isinstance(raw, dict):
            continue
        raw_id = _as_str(raw.get("id"))
        is_variant = raw_id.endswith("::apply")
        kp_id = raw_id[: -len("::apply")] if is_variant else raw_id
        kind = _as_str(raw.get("kind")).lower()
        front = _as_str(raw.get("front"))
        back = _as_str(raw.get("back"))
        evidence = _as_str(raw.get("evidence"))
        tags = _as_tags(raw.get("tags"))
        point = plan.get(kp_id)
        fields: dict[str, str] = {"_kp_id": kp_id}
        fields.update(variant_fields(raw))
        rejection = ""
        if point is None:
            rejection = f"card id {raw_id or '(empty)'} is not in the approved knowledge plan"
        else:
            fields.update(
                {
                    "_expected_kind": point.kind,
                    "_kp_topic": point.topic,
                    "_kp_importance": point.importance,
                }
            )
            if is_variant:
                fields["_expected_kind"] = "apply"
                fields["_variant_of"] = kp_id
                if kind != "apply":
                    rejection = f"variant card kind {kind} must be apply"
                elif raw_id in seen:
                    rejection = f"duplicate card for planned knowledge point {raw_id}"
                else:
                    seen.add(raw_id)
            elif kind != point.kind:
                rejection = f"card kind {kind} does not match planned kind {point.kind}"
            elif raw_id in seen:
                rejection = f"duplicate card for planned knowledge point {raw_id}"
            else:
                seen.add(raw_id)
        if rejection:
            fields["_plan_rejection"] = rejection
        if not kind:
            kind = "__missing__"
        cards.append(
            Card(
                kind=kind,
                front=front,
                back=back,
                tags=tags,
                evidence=evidence,
                fields=fields,
            )
        )
    # Defective cards are intentionally returned; validate.py converts plan
    # defects and kind mismatches into ordinary dropped reasons.
    return cards, []


def write_planned_cards(cfg: dict, chunk: Chunk, points: list[KnowledgePoint]) -> list[Card]:
    if not points:
        return []
    plan_payload = [
        {
            "id": point.id,
            "topic": point.topic,
            "statement": point.statement,
            "kind": point.kind,
            "importance": point.importance,
            "why": point.why,
            "route_reason": point.route_reason,
            "evidence": point.evidence,
            "focus": point.focus,
            "contrast": point.contrast,
            "miss_risk": point.miss_risk,
        }
        for point in points
    ]
    user = (
        f"<heading>\n{chunk.heading or '（未提供章节标题）'}\n</heading>\n\n"
        f"<source>\n{chunk.text}\n</source>\n\n"
        f"<approved_plan>\n{json.dumps(plan_payload, ensure_ascii=False, indent=2)}\n</approved_plan>"
    )
    content = chat(cfg, cards_prompt(), user)
    cards, _issues = cards_from_plan_payload(_extract_json(content), points)
    return cards


def knowledge_from_meta(meta: dict[str, Any] | None) -> list[KnowledgePoint]:
    if not isinstance(meta, dict):
        return []
    result: list[KnowledgePoint] = []
    for raw in meta.get("knowledge_points") or []:
        if not isinstance(raw, dict):
            continue
        try:
            result.append(
                KnowledgePoint(
                    id=str(raw.get("id", "")),
                    topic=str(raw.get("topic", "")),
                    statement=str(raw.get("statement", "")),
                    kind=str(raw.get("kind", "")),
                    importance=str(raw.get("importance", "")),
                    why=str(raw.get("why", "")),
                    route_reason=str(raw.get("route_reason", "")),
                    evidence=str(raw.get("evidence", "")),
                    focus=str(raw.get("focus", "")),
                    contrast=[str(item) for item in raw.get("contrast") or []],
                    miss_risk=str(raw.get("miss_risk", "")),
                    source=str(raw.get("source", "")),
                    chunk=int(raw.get("chunk", 0) or 0),
                )
            )
        except (TypeError, ValueError):
            continue
    return result


def generate_politics_chunk(cfg: dict, chunk: Chunk) -> tuple[list[Card], dict[str, Any]]:
    points, skipped, title, theme = plan_chunk(cfg, chunk)
    control = cfg.get("_control")
    if control is not None:
        control.wait_if_paused()
    cards = write_planned_cards(cfg, chunk, points)
    meta = {
        "section_title": title,
        "theme": theme,
        "knowledge_points": [asdict(point) for point in points],
        "skipped": skipped,
    }
    return cards, meta


def build_study_map(
    results: list[Any], accepted: list[Card], dropped: list[Drop]
) -> dict[str, Any]:
    """Join validated cards back to the approved knowledge plan for display/guide."""
    ready: dict[tuple[str, int, str], Card] = {}
    for card in accepted:
        kp_id = card.fields.get("_kp_id")
        if kp_id:
            ready[(card.source, card.chunk, kp_id)] = card
    rejected: dict[tuple[str, int, str], Drop] = {}
    for drop in dropped:
        kp_id = drop.card.fields.get("_kp_id")
        key = (drop.card.source, drop.card.chunk, kp_id or "")
        if kp_id and key not in rejected:
            rejected[key] = drop
    sections: list[dict[str, Any]] = []
    totals = {"points": 0, "core": 0, "important": 0, "cards": 0, "by_kind": {}}
    for result in results:
        if not result.knowledge and not result.skipped:
            continue
        entries: list[dict[str, Any]] = []
        for point in result.knowledge:
            key = (point.source, point.chunk, point.id)
            card = ready.get(key)
            drop = rejected.get(key)
            entry: dict[str, Any] = {
                "id": point.id,
                "topic": point.topic,
                "statement": point.statement,
                "kind": point.kind,
                "importance": point.importance,
                "why": point.why,
                "route_reason": point.route_reason,
                "evidence": point.evidence,
                "focus": point.focus,
                "contrast": list(point.contrast),
                "miss_risk": point.miss_risk,
                "status": "ready" if card is not None else "rejected",
                "reason": drop.reason if drop is not None else ("" if card is not None else "制卡阶段未返回该知识点"),
            }
            if card is not None:
                entry["card"] = {
                    "front": card.front,
                    "back": card.back,
                    "kind": card.kind,
                    "tags": list(card.tags),
                }
                totals["cards"] += 1
            entries.append(entry)
            totals["points"] += 1
            totals[point.importance] = totals.get(point.importance, 0) + 1
            totals["by_kind"][point.kind] = totals["by_kind"].get(point.kind, 0) + 1
        sections.append(
            {
                "source": result.chunk.source,
                "chunk": result.chunk.index + 1,
                "label": result.chunk.label,
                "heading": result.chunk.heading,
                "plan_title": result.plan_title,
                "theme": result.plan_theme,
                "points": entries,
                "skipped": list(result.skipped),
            }
        )
    return {"sections": sections, "totals": totals}


def render_study_guide(study_map: dict[str, Any], deck_name: str, model: str) -> str:
    totals = study_map.get("totals") or {}
    by_kind = totals.get("by_kind") or {}
    kind_summary = " / ".join(f"{KIND_LABELS.get(kind, kind)} {count}" for kind, count in by_kind.items()) or "无"
    lines = [
        f"# {deck_name} · 学习地图",
        "",
        "> 中间学习资料，用于查看知识筛选、价值判断和卡型安排；不是 Anki 卡片，不会导入牌组。",
        f"> 模型：{model} · 计划知识点 {totals.get('points', 0)} 条（核心必背 {totals.get('core', 0)}，重要理解 {totals.get('important', 0)}）· 已生成卡片 {totals.get('cards', 0)} 张",
        f"> 卡型分布：{kind_summary}",
        "",
    ]
    for section_index, section in enumerate(study_map.get("sections") or [], start=1):
        heading = section.get("heading") or section.get("plan_title") or section.get("label") or f"第 {section_index} 块"
        lines.append(f"## {heading}")
        lines.append("")
        meta_bits = [f"来源 {section.get('label', '')}"]
        if section.get("plan_title") and section.get("plan_title") != heading:
            meta_bits.append(f"本节主题：{section['plan_title']}")
        if section.get("theme"):
            meta_bits.append(f"主线：{section['theme']}")
        lines.append(" · ".join(meta_bits))
        lines.append("")
        points = section.get("points") or []
        if not points:
            lines.append("_本节没有值得进入学习计划的知识点。_")
            lines.append("")
        for point in sorted(points, key=lambda item: 0 if item.get("importance") == "core" else 1):
            level = IMPORTANCE_LABELS.get(point.get("importance"), "重要理解")
            lines.append(
                f"### [{level} · {KIND_LABELS.get(point.get('kind'), point.get('kind'))}] {point.get('topic', '')}"
            )
            lines.append(f"- **学什么**：{point.get('statement', '')}")
            lines.append(f"- **为什么值得学**：{point.get('why', '')}")
            lines.append(f"- **为什么用这种卡型**：{point.get('route_reason', '')}")
            if point.get("miss_risk"):
                lines.append(f"- **易漏/易混**：{point['miss_risk']}")
            if point.get("focus"):
                lines.append(f"- **精确记忆焦点**：`{point['focus']}`")
            if point.get("contrast"):
                lines.append(f"- **辨析对象**：{' / '.join(point['contrast'])}")
            lines.append("")
            lines.append("  > 原文依据：" + point.get("evidence", "").replace("\n", " "))
            lines.append("")
            if point.get("status") == "ready" and point.get("card"):
                card = point["card"]
                lines.append(f"- **已生成卡片**：{card.get('front', '')}")
                if card.get("back"):
                    lines.append(f"  - 背面：{card.get('back', '')}")
            else:
                lines.append(f"- **未生成卡片**：{point.get('reason') or '未通过校验'}")
            lines.append("")
        skipped = section.get("skipped") or []
        if skipped:
            lines.append("<details><summary>未进入计划的内容（背景/举例/重复等）</summary>")
            lines.append("")
            for item in skipped:
                lines.append(f"- {item.get('topic', '')}：{item.get('reason', '')}")
            lines.append("")
            lines.append("</details>")
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"
