"""Quality gates. Every rule here is deterministic — no second model, no guessing."""

from __future__ import annotations

import re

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


def check_back_len(card: Card, limit: int = 240) -> str | None:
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
        if len(sentence) < 8:
            return "quote sentence too short to be useful"
        if len(sentence) > 120:
            return "quote sentence too long to review"
        if len(answer) > 20:
            return "quote cloze answer too long"
        if len(answer) * 5 > len(sentence) * 3:
            return "quote cloze removes too much of the sentence"
        if ANAPHORA_START.match(restored):
            return "quote sentence depends on omitted context"
        return None
    if card.kind == "point":
        count = len(POINT_MARKERS.findall(card.back))
        if count > 5:
            return "point card has more than 5 points; split or skip it"
        if count:
            segments = [_norm_loose(part) for part in POINT_MARKERS.split(card.back)]
            segments = [part for part in segments if part]
            if any(len(part) > 70 for part in segments):
                return "point item longer than 70 chars; use a concise term or skip"
            if len(_norm_loose(card.back)) > 180:
                return "point back longer than 180 chars"
        elif len(_norm_loose(card.back)) > 100:
            return "single-point answer longer than 100 chars; use a concise conclusion or skip"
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
    if len(meaning) > 40:
        return "meaning longer than 40 chars"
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
}

_CONTEXT_VALIDATORS = {"evidence_substring", "original_verbatim", "politics_quality", "planned_type"}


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
