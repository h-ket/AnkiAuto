"""Optional second-pass review for politics cards.

The reviewer sees the original chunk again plus the generated cards (including
dropped ones). It may only propose a replacement; the replacement is accepted
only after the same deterministic validators pass again. Nothing here writes
to the library or bypasses the hard gates.
"""

from __future__ import annotations

import json
from typing import Any

from .llm import LLMError, _extract_json, chat, to_cards
from .models import Card, Drop
from .profiles import Profile
from .validate import validate
from .validate import reason_label

AUDIT_SYSTEM = """你是思政教材卡片审校员。你会收到一段原文和一批初稿卡片（部分卡片在首轮校验中被丢弃）。
请逐条对照原文复核。你的目标不是尽量保留卡片，而是只留下真正值得背诵的高价值卡片：少而精。
请逐条对照原文复核，不要补充原文没有的内容，不要用同义改写。

卡片规则：
- quote：front 必须是原文中的一个完整句子，只把 1–2 个名词性关键词包进 {{c1::关键词}}；back 必须为空。
- point：back 必须用 ①②③… 编号列出原文中的全部要点，且每一点文字必须逐字来自原文；front 若写（N 点），N 必须等于编号数量。
- distinguish：back 写成 "X：原文表述 ｜ Y：原文表述"，冒号后的解释必须逐字来自原文。
- time：back 给出年份或会议名，必须是原文出现的文字。
- apply（严格变式卡）：必须保留逐字证据、原文前提与答案锚点，以及明确的变式操作；复核时只给 ok 或 drop，不要用 fixed 改写 apply 卡。
- evidence：必须是原文中完整的一句或连续多句，逐字复制，不能改写。

【记忆价值审查（质量闸门）】
即使文字与原文一致，出现以下任一情况也应建议移除（verdict="drop"），并在 issues 说明原因：
- 纯口号、背景铺陈、过渡句、举例、纯描述，缺少可考查的知识点；
- 同一个考点被拆成多张高度重复的卡，或同一句话换一个空反复出题；
- 一张 quote 挖多个空，或挖空范围过大、答案必须依赖整段才能猜出；
- 句子过长（还原后超过 120 字）或只是把整段话变成填空；
- point 超过 5 个要点、多点答案总长超过 180 字或其中任一点超过 70 字、单项结论超过 100 字；
- 问法离开原文上下文就看不懂（如“这是什么？”“这一原理……”），或考的是琐碎细节、低频表述。
核心定义、根本/本质/前提/保证/关键等常考表述、易混辨析、少量要点的清单、重要时间节点应保留为 ok。
对于原本被丢弃的卡：如果它本来就不值得出，也给 verdict="drop"（表示同意丢弃）。

对每一张卡给出结论：
- "ok"：无需修改。
- "fixed"：能从原文直接修正，返回修正后的完整卡片。
- "drop"：记忆价值低或重复，建议从牌组中移除。
- "unresolved"：无法在不编造内容的前提下修复。
只输出 JSON 对象，不要输出 markdown 或解释：
{"results":[{"id":"原卡片 id","verdict":"ok|fixed|drop|unresolved","issues":["简短原因"],
"fixed":{"kind":"quote|point|distinguish|time","front":"...","back":"...","evidence":"...","tags":["..."]}}]}
verdict 为 ok/drop/unresolved 时可省略 fixed；为 fixed 时必须给出完整 fixed（含 kind、front、back、evidence、tags）。"""


def _card_payload(card: Card) -> dict[str, Any]:
    return {
        "kind": card.kind,
        "front": card.front,
        "back": card.back,
        "evidence": card.evidence,
        "tags": list(card.tags),
    }


def _signature(card: Card) -> tuple:
    return (
        card.kind,
        card.front.strip(),
        card.back.strip(),
        card.evidence.strip(),
        tuple(tag.strip() for tag in card.tags if tag.strip()),
    )


class AuditAcceptError(ValueError):
    """A suggested adjustment cannot be safely applied to the current deck."""


_REVIEW_METADATA = (
    "_kp_id", "_kp_topic", "_kp_importance", "_expected_kind",
    "_variant_of", "_variant_operation", "_variant_basis", "_variant_answer_basis",
)


def _carry_review_fields(original: Card, new_card: Card) -> Card:
    """Keep source identity and plan/variant provenance through a review fix."""
    new_card.source, new_card.chunk = original.source, original.chunk
    for key in _REVIEW_METADATA:
        if key in original.fields:
            new_card.fields[key] = original.fields[key]
    return new_card


def apply_audit_action(
    item: dict[str, Any],
    ref: dict[str, Any] | None,
    profile: Profile,
    accepted: list[Card],
    dropped: list[Drop],
) -> tuple[list[Card], list[Drop], str]:
    """Validate and apply one review action to copies of the deck lists.

    No caller state is mutated. Raises AuditAcceptError when the action is not
    currently acceptable, so stale/conflicting/safety-blocked suggestions can
    never partially alter a deck or its downloads.
    """
    status = item.get("status")
    if status not in ("suggested", "drop_suggested"):
        raise AuditAcceptError("这条建议当前不可采纳（可能已经处理过）")
    if not isinstance(ref, dict) or ref.get("chunk") is None:
        raise AuditAcceptError("审校上下文已失效，请重新进行二次校验")
    original = ref.get("card")
    if not isinstance(original, Card):
        raise AuditAcceptError("审校上下文已失效，请重新进行二次校验")
    new_accepted = list(accepted)
    new_dropped = list(dropped)
    if status == "drop_suggested":
        if ref.get("origin") != "accepted":
            raise AuditAcceptError("只有当前在牌组中的卡片才能执行移除建议")
        index = next((i for i, card in enumerate(new_accepted) if card is original), -1)
        if index < 0:
            raise AuditAcceptError("原卡片已发生变化，请重新进行二次校验")
        if len(new_accepted) <= 1:
            raise AuditAcceptError("不能移除最后一张通过校验的卡片；如需清空请重新生成")
        removed = new_accepted.pop(index)
        detail = "；".join(item.get("issues") or [])[:240]
        reason = "removed after second-pass review" + (f": {detail}" if detail else "")
        new_dropped.append(Drop(card=removed, reason=reason))
        return new_accepted, new_dropped, "removed"
    suggestion = item.get("suggestion")
    if not isinstance(suggestion, dict):
        raise AuditAcceptError("建议卡片缺少必填字段")
    try:
        parsed = to_cards({"cards": [suggestion]}, profile)
    except LLMError as exc:
        raise AuditAcceptError(f"无法解析建议卡片：{exc}") from exc
    if not parsed:
        raise AuditAcceptError("建议卡片缺少必填字段")
    new_card = _carry_review_fields(original, parsed[0])
    failure = validate(new_card, ref["chunk"], profile)
    if failure:
        raise AuditAcceptError(f"调整后的卡片未通过原文校验：{failure}")
    current_index = next((i for i, card in enumerate(new_accepted) if card is original), -1)
    if ref.get("origin") == "accepted":
        if current_index < 0:
            raise AuditAcceptError("原卡片已发生变化，请重新进行二次校验")
        exclude = current_index
    else:
        exclude = -1
    dedupe_key = new_card.dedupe_key()
    for index, existing in enumerate(new_accepted):
        if index != exclude and existing.dedupe_key() == dedupe_key:
            raise AuditAcceptError("调整后的卡片与现有卡片重复")
    if ref.get("origin") == "accepted":
        new_accepted[current_index] = new_card
    elif ref.get("origin") == "dropped":
        drop = ref.get("drop")
        for index, existing_drop in enumerate(new_dropped):
            if existing_drop is drop:
                new_dropped.pop(index)
                break
        else:
            raise AuditAcceptError("原丢弃记录已变化，请重新进行二次校验")
        new_accepted.append(new_card)
    else:
        raise AuditAcceptError("审校上下文已失效，请重新进行二次校验")
    return new_accepted, new_dropped, "fixed"


def _normalize_verdict(raw: Any) -> tuple[str, list[str]]:
    if not isinstance(raw, dict):
        return "unresolved", ["二次校验返回的条目不是 JSON 对象"]
    verdict = str(raw.get("verdict") or "").strip().lower()
    if verdict not in ("ok", "fixed", "drop", "unresolved"):
        verdict = "unresolved"
    issues_raw = raw.get("issues")
    if isinstance(issues_raw, str):
        issues = [issues_raw.strip()] if issues_raw.strip() else []
    elif isinstance(issues_raw, list):
        issues = [str(item).strip() for item in issues_raw if str(item).strip()]
    else:
        issues = []
    return verdict, issues


def audit_chunk(
    cfg: dict[str, Any],
    profile: Profile,
    chunk_text: str,
    items: list[dict[str, Any]],
) -> list[Any]:
    """Ask the model once about all cards that came from one source chunk.

    ``items`` entries carry ``id``, ``card`` (Card) and optional ``reason``.
    The model's raw result list is returned; the caller interprets/validates it.
    Raises :class:`LLMError` for call/parse failures.
    """
    request_cards = []
    for item in items:
        payload = {"id": item["id"], **_card_payload(item["card"])}
        if item.get("reason"):
            payload["reject_reason"] = item["reason"]
        request_cards.append(payload)
    user = (
        "<source>\n"
        + chunk_text
        + "\n</source>\n<cards>\n"
        + json.dumps(request_cards, ensure_ascii=False, indent=1)
        + "\n</cards>"
    )
    audit_cfg = dict(cfg)
    audit_cfg["temperature"] = 0.0
    content = chat(audit_cfg, AUDIT_SYSTEM, user)
    payload = _extract_json(content)
    if not isinstance(payload, dict) or not isinstance(payload.get("results"), list):
        raise LLMError('二次校验返回的 JSON 缺少 "results" 列表')
    return payload["results"]


def interpret_audit(
    raw_results: list[Any],
    items: list[dict[str, Any]],
    profile: Profile,
    chunk: Any,
) -> dict[str, Any]:
    """Turn one chunk's raw model judgement into public review items.

    Returns ``{"confirmed": int, "items": [...], "unresolved": int}``.
    Suggested replacements have already passed the deterministic validators.
    """
    by_id: dict[str, Any] = {}
    for entry in raw_results:
        if isinstance(entry, dict) and entry.get("id") is not None:
            by_id[str(entry["id"])] = entry
    confirmed = 0
    unresolved = 0
    review_items: list[dict[str, Any]] = []
    for item in items:
        card: Card = item["card"]
        entry = by_id.get(item["id"])
        if entry is None:
            verdict, issues = "unresolved", ["二次校验未返回该条卡的结论"]
        else:
            verdict, issues = _normalize_verdict(entry)
        public_original = _card_payload(card)
        base = {
            "id": item["id"],
            "origin": item["origin"],
            "original": public_original,
            "reason": item.get("reason"),
            "reason_text": reason_label(item.get("reason") or "") or None,
        }
        if verdict == "ok":
            if item["origin"] == "accepted":
                confirmed += 1
                continue
            # Deterministic rejection is authoritative; an LLM "ok" cannot revive it.
            unresolved += 1
            reason = item.get("reason") or "首轮校验未通过"
            review_items.append(
                {
                    **base,
                    "issues": [f"首轮校验未通过：{reason}", *issues],
                    "status": "unresolved",
                    "suggestion": None,
                }
            )
            continue
        if verdict == "drop":
            if item["origin"] == "dropped":
                confirmed += 1
                continue
            review_items.append(
                {
                    **base,
                    "issues": issues or ["记忆价值低或重复，建议移除"],
                    "status": "drop_suggested",
                    "suggestion": None,
                }
            )
            continue
        if verdict == "fixed":
            fixed_raw = entry.get("fixed") if isinstance(entry, dict) else None
            if not isinstance(fixed_raw, dict):
                unresolved += 1
                review_items.append(
                    {**base, "issues": [*issues, "模型称可修复但没有返回 fixed 卡片"], "status": "unresolved", "suggestion": None}
                )
                continue
            if str(fixed_raw.get("kind") or "") not in profile.kinds:
                unresolved += 1
                review_items.append(
                    {**base, "issues": [*issues, "修正卡片缺少合法的 kind 字段"], "status": "unresolved", "suggestion": None}
                )
                continue
            try:
                parsed = to_cards({"cards": [fixed_raw]}, profile)
            except LLMError as exc:
                parsed = []
                issues = [*issues, f"无法解析修正卡片：{exc}"]
            if not parsed:
                unresolved += 1
                review_items.append(
                    {**base, "issues": [*issues, "修正卡片缺少必填字段（如 front）"], "status": "unresolved", "suggestion": None}
                )
                continue
            fixed = _carry_review_fields(card, parsed[0])
            failure = validate(fixed, chunk, profile)
            if failure:
                unresolved += 1
                review_items.append(
                    {
                        **base,
                        "issues": [*issues, f"调整后仍未通过原文校验：{failure}"],
                        "status": "unresolved",
                        "suggestion": None,
                    }
                )
                continue
            if _signature(fixed) == _signature(card):
                if item["origin"] == "accepted":
                    confirmed += 1
                    continue
                unresolved += 1
                review_items.append(
                    {
                        **base,
                        "issues": [*issues, "模型未给出实质修改，原卡仍不能通过校验"],
                        "status": "unresolved",
                        "suggestion": None,
                    }
                )
                continue
            review_items.append(
                {
                    **base,
                    "issues": issues or ["建议按原文调整"],
                    "status": "suggested",
                    "suggestion": _card_payload(fixed),
                }
            )
            continue
        unresolved += 1
        review_items.append(
            {
                **base,
                "issues": issues or ["无法从原文确认或修复这张卡片"],
                "status": "unresolved",
                "suggestion": None,
            }
        )
    return {"confirmed": confirmed, "items": review_items, "unresolved": unresolved}
