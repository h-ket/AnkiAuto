"""Quality gates. Every rule here is deterministic — no second model, no guessing."""

from __future__ import annotations

import re

from .constants import (
    POINT_ITEM_MAX_CHARS,
    POINT_MAX_ITEMS,
    POINT_MULTI_MAX_CHARS,
    POINT_SINGLE_MAX_CHARS,
    QUOTE_ANSWER_MAX_CHARS,
    QUOTE_MAX_CHARS,
    QUOTE_MIN_CHARS,
    STEM_BACK_MAX_CHARS,
    VOCAB_MEANING_MAX_CHARS,
)
from .models import Card, Chunk, Drop
from .profiles import Profile

BANNED_IN_FRONT = (
    "上述",
    "上文",
    "该图",
    "本图",
    "如下图",
    "如下图所示",
    "根据材料",
    "本文提到",
    "前面提到",
    "这一",
    "此图",
)

SENTENCE_SPLIT = re.compile(r"[。！？!?；;]")
POINT_MARKERS = re.compile(r"[①②③④⑤⑥⑦⑧⑨⑩]|(?:^|\n)\s*\d+[.、)]")
POINT_COUNT = re.compile(r"[（(]\s*(\d+)\s*[点条]\s*[)）]")
CJK_PUNCT = re.compile(r"[\s，。、；：！？“”‘’（）()《》〈〉·—…\-\[\]{}]")
CLOZE = re.compile(r"\{\{c\d+::.+?\}\}")
CLOZE_CONTENT = re.compile(r"\{\{c\d+::(.+?)\}\}")
DISTINGUISH_SEP = re.compile(r"[｜|]")
ANAPHORA_START = re.compile(r"^(?:这|该|其|此|上述|本文|本图|它|它们|他们)")


def _norm_loose(text: str) -> str:
    """Drop whitespace and punctuation so a quote can be matched against the source."""
    return CJK_PUNCT.sub("", text)


def _fill_cloze(text: str) -> str:
    """Restore {{c1::term}} markup to the plain sentence it represents."""
    return CLOZE_CONTENT.sub(lambda match: match.group(1), text)


def _explanation(part: str) -> str:
    for separator in ("：", ":"):
        if separator in part:
            return part.split(separator, 1)[1]
    return part


def _sentence_count(text: str) -> int:
    return len([part for part in SENTENCE_SPLIT.split(text) if re.search(r"\w", part)])


def check_common(card: Card) -> str | None:
    if not card.front.strip():
        return "empty front"
    if card.front.strip() == card.back.strip():
        return "front equals back"
    if len(card.front.strip()) < 4:
        return "front too short"
    return None


def check_banned(card: Card) -> str | None:
    for phrase in BANNED_IN_FRONT:
        if phrase in card.front:
            return f"front depends on context ({phrase!r})"
    return None


def check_atomize(card: Card) -> str | None:
    if _sentence_count(card.back) > 3:
        return "back holds more than one point"
    return None


def check_back_len(card: Card, limit: int = STEM_BACK_MAX_CHARS) -> str | None:
    if len(card.back) > limit:
        return f"back longer than {limit} chars"
    return None


def check_front_len(card: Card, limit: int = 120) -> str | None:
    if len(card.front) > limit:
        return f"front longer than {limit} chars"
    return None


def check_evidence(card: Card, chunk: Chunk) -> str | None:
    evidence = _norm_loose(card.evidence)
    if not evidence:
        return "no evidence quote"
    if evidence not in _norm_loose(chunk.text):
        return "evidence not found verbatim in source"
    return None


def check_point_count(card: Card) -> str | None:
    if card.kind != "point":
        return None
    match = POINT_COUNT.search(card.front)
    if not match:
        return None
    declared = int(match.group(1))
    actual = len(POINT_MARKERS.findall(card.back))
    if declared != actual:
        return f"front promises {declared} points, back has {actual}"
    return None


def check_quote_cloze(card: Card) -> str | None:
    if card.kind != "quote":
        return None
    if not CLOZE.search(card.front):
        return "quote has no cloze blank ({{c1::...}})"
    if card.back.strip():
        return "quote card should have an empty back"
    return None


def check_original_verbatim(card: Card, chunk: Chunk) -> str | None:
    """Politics-only hard gate: card content itself must come verbatim from evidence.

    ``evidence_substring`` proves the quoted source sentence exists in the chunk;
    this checker proves the student-facing content was not silently rewritten.
    """
    evidence = _norm_loose(card.evidence)
    if card.kind == "quote":
        restored = _norm_loose(_fill_cloze(card.front))
        if not restored or restored not in evidence:
            return "quote front is not verbatim from evidence"
        return None
    if card.kind == "point":
        segments = [_norm_loose(part) for part in POINT_MARKERS.split(card.back)]
        segments = [part for part in segments if part]
        if not segments:
            return "point back is empty"
        for part in segments:
            if part not in evidence:
                return "point back is not verbatim from evidence"
        return None
    if card.kind == "distinguish":
        parts = [part.strip() for part in DISTINGUISH_SEP.split(card.back) if part.strip()]
        if not parts:
            return "distinguish explanation is empty"
        for part in parts:
            explanation = _norm_loose(_explanation(part))
            if not explanation:
                return "distinguish explanation is missing"
            if explanation not in evidence:
                return "distinguish explanation is not verbatim from evidence"
        return None
    if card.kind == "time":
        answer = _norm_loose(card.back)
        if not answer:
            return "time answer is empty"
        if answer not in evidence:
            return "time answer is not verbatim from evidence"
        return None
    return None


def check_politics_quality(card: Card, chunk: Chunk) -> str | None:
    """Keep politics cards short, atomic and self-contained (少而精)."""
    if card.kind == "quote":
        answers = CLOZE_CONTENT.findall(card.front)
        if len(answers) != 1:
            return "quote must have exactly one cloze blank"
        restored = _fill_cloze(card.front).strip()
        sentence = _norm_loose(restored)
        answer = _norm_loose(answers[0])
        if len(sentence) < QUOTE_MIN_CHARS:
            return "quote sentence too short to be useful"
        if len(sentence) > QUOTE_MAX_CHARS:
            return "quote sentence too long to review"
        if len(answer) > QUOTE_ANSWER_MAX_CHARS:
            return "quote cloze answer too long"
        if len(answer) * 5 > len(sentence) * 3:
            return "quote cloze removes too much of the sentence"
        if ANAPHORA_START.match(restored):
            return "quote sentence depends on omitted context"
        return None
    if card.kind == "point":
        count = len(POINT_MARKERS.findall(card.back))
        if count > POINT_MAX_ITEMS:
            return "point card has more than 5 points; split or skip it"
        if count:
            segments = [_norm_loose(part) for part in POINT_MARKERS.split(card.back)]
            segments = [part for part in segments if part]
            if any(len(part) > POINT_ITEM_MAX_CHARS for part in segments):
                return "point item longer than 70 chars; use a concise term or skip"
            if len(_norm_loose(card.back)) > POINT_MULTI_MAX_CHARS:
                return "point back longer than 180 chars"
        elif len(_norm_loose(card.back)) > POINT_SINGLE_MAX_CHARS:
            return "single-point answer longer than 100 chars; use a concise conclusion or skip"
    return None


_VARIANT_OPERATIONS = {"rephrase", "application", "counterexample", "calculation", "comparison"}


def check_variant_grounding(card: Card, chunk: Chunk) -> str | None:
    """Strict gate for derived ``apply`` cards.

    The wording may change, but every premise and at least one answer anchor
    must be copied from the cited source evidence. No outside fact is allowed.
    """
    if card.kind != "apply":
        return None
    operation = card.fields.get("_variant_operation", "").strip().lower()
    if operation not in _VARIANT_OPERATIONS:
        return "apply card needs a supported variant operation"
    basis = [line.strip() for line in card.fields.get("_variant_basis", "").splitlines() if line.strip()]
    answer_basis = [line.strip() for line in card.fields.get("_variant_answer_basis", "").splitlines() if line.strip()]
    if not basis:
        return "apply card has no source premises"
    if not answer_basis:
        return "apply card has no grounded answer anchor"
    evidence = card.evidence.strip()
    if not evidence or evidence not in chunk.text:
        return "apply evidence not found verbatim in source"
    evidence_loose = _norm_loose(evidence)
    for phrase in [*basis, *answer_basis]:
        if len(_norm_loose(phrase)) < 2 or phrase not in evidence:
            return "apply premise or answer anchor not found verbatim in evidence"
        if _norm_loose(phrase) not in evidence_loose:
            return "apply premise or answer anchor not found verbatim in evidence"
    back_loose = _norm_loose(card.back)
    if not any(_norm_loose(phrase) in back_loose for phrase in answer_basis):
        return "apply answer does not contain a grounded answer anchor"
    return None


def check_planned_type(card: Card, chunk: Chunk) -> str | None:
    """Politics cards from the planned pipeline must obey their approved route."""
    rejection = card.fields.get("_plan_rejection", "")
    if rejection:
        return rejection
    expected = card.fields.get("_expected_kind", "")
    if expected and card.kind != expected:
        return f"card kind {card.kind} does not match planned kind {expected}"
    return None


def check_vocab(card: Card) -> str | None:
    fields = card.fields
    lemma = fields.get("lemma", "")
    meaning = fields.get("meaning", "")
    example = fields.get("example", "")
    cloze = fields.get("example_cloze", "")
    if not lemma or not meaning:
        return "lemma or meaning missing"
    if len(meaning) > VOCAB_MEANING_MAX_CHARS:
        return f"meaning longer than {VOCAB_MEANING_MAX_CHARS} chars"
    if lemma.lower() not in example.lower():
        return "example does not contain the lemma"
    if not CLOZE.search(cloze):
        return "example_cloze has no {{c1::...}} blank"
    return None


VALIDATORS = {
    "common": check_common,
    "no_banned_phrases": check_banned,
    "atomize": check_atomize,
    "back_len": check_back_len,
    "front_len": check_front_len,
    "evidence_substring": check_evidence,
    "point_count": check_point_count,
    "quote_cloze": check_quote_cloze,
    "original_verbatim": check_original_verbatim,
    "politics_quality": check_politics_quality,
    "planned_type": check_planned_type,
    "vocab": check_vocab,
    "variant_grounding": check_variant_grounding,
}

_CONTEXT_VALIDATORS = {
    "evidence_substring", "original_verbatim", "politics_quality", "planned_type", "variant_grounding",
}


def validate(card: Card, chunk: Chunk, profile: Profile) -> str | None:
    """Return the first failure reason, or None when the card may ship."""
    for name in profile.validators:
        checker = VALIDATORS[name]
        reason = checker(card, chunk) if name in _CONTEXT_VALIDATORS else checker(card)
        if reason:
            return reason
    return None


def validate_all(cards: list[Card], chunk: Chunk, profile: Profile) -> tuple[list[Card], list[Drop]]:
    kept: list[Card] = []
    dropped: list[Drop] = []
    for card in cards:
        reason = validate(card, chunk, profile)
        if reason:
            dropped.append(Drop(card=card, reason=reason))
        else:
            kept.append(card)
    return kept, dropped


def dedupe(cards: list[Card]) -> tuple[list[Card], list[Drop]]:
    seen: dict[str, Card] = {}
    kept: list[Card] = []
    dropped: list[Drop] = []
    for card in cards:
        key = card.dedupe_key()
        if key in seen:
            dropped.append(Drop(card=card, reason="duplicate card"))
            continue
        seen[key] = card
        kept.append(card)
    return kept, dropped


_REASON_LABELS = {
    "empty front": "正面为空",
    "front equals back": "正面与背面相同",
    "front too short": "正面太短",
    "back holds more than one point": "背面包含多个判断，不是原子卡",
    "no evidence quote": "缺少原文依据",
    "evidence not found verbatim in source": "原文依据没有逐字出现在当前分块中",
    "quote has no cloze blank": "原文填空没有挖空标记",
    "quote must have exactly one cloze blank": "原文填空必须且只能挖一个空",
    "quote card should have an empty back": "原文填空题的背面必须为空",
    "quote front is not verbatim from evidence": "还原挖空后的句子没有逐字来自原文依据",
    "point back is empty": "要点简答的背面为空",
    "point back is not verbatim from evidence": "要点简答的答案没有逐字来自原文依据",
    "distinguish explanation is empty": "易混辨析的解析为空",
    "distinguish explanation is missing": "易混辨析缺少一方解释",
    "distinguish explanation is not verbatim from evidence": "易混辨析的解释没有逐字来自原文依据",
    "time answer is empty": "时间线答案为空",
    "time answer is not verbatim from evidence": "时间线答案没有逐字来自原文依据",
    "quote sentence too short to be useful": "原文填空句子过短，缺少复习价值",
    "quote sentence too long to review": "原文填空句子过长，不适合单张复习",
    "quote cloze answer too long": "原文填空的挖空答案过长",
    "quote cloze removes too much of the sentence": "原文填空挖掉了大半句，不能只考关键词",
    "quote sentence depends on omitted context": "原句依赖未提供的上下文",
    "point card has more than 5 points": "要点超过 5 项，应拆分或跳过",
    "point item longer than 70 chars": "单个要点过长，应提炼短词或跳过",
    "point back longer than 180 chars": "多点要答案过长，应拆成更小的卡",
    "single-point answer longer than 100 chars": "单项结论过长，应改为更简洁的结论",
    "lemma or meaning missing": "单词或释义为空",
    "meaning longer than 15 chars": "释义超过 15 字",
    "example does not contain the lemma": "例句没有包含目标词",
    "example_cloze has no": "语境填空没有挖空目标词",
    "duplicate card for planned knowledge point": "同一计划知识点重复出卡",
    "duplicate card": "重复卡片",
    "apply card needs a supported variant operation": "变式卡缺少受支持的操作类型",
    "apply card has no source premises": "变式卡缺少原文前提",
    "apply card has no grounded answer anchor": "变式卡缺少原文答案锚点",
    "apply evidence not found verbatim in source": "变式卡的原文依据没有逐字出现在当前分块",
    "apply premise or answer anchor not found verbatim in evidence": "变式卡的前提或答案锚点不是依据句中的原文连续文字",
    "apply answer does not contain a grounded answer anchor": "变式卡答案没有包含原文答案锚点",
}


def reason_label(reason: str) -> str:
    """Human-readable Chinese label for a deterministic rejection reason."""
    text = str(reason or "")
    if not text:
        return ""
    if text.startswith("card kind ") and "does not match planned kind" in text:
        return "卡片类型与知识计划规定的卡型不一致"
    if text.startswith("card id ") and "is not in the approved knowledge plan" in text:
        return "卡片不在已批准的知识计划中"
    if text.startswith("removed after second-pass review"):
        return "二次校验建议移除：" + (text.split(":", 1)[1].strip() if ":" in text else "记忆价值低")
    for key, label in _REASON_LABELS.items():
        if text.startswith(key):
            return label
    if text.startswith("over per-chunk"):
        return "超过每块卡片数量限制"
    return text
