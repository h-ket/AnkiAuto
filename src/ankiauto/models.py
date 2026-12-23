"""Core data types shared by parsing, generation, validation and export."""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_CLOZE_MARK = re.compile(r"\{\{c\d+::(.+?)\}\}")
_LAYOUT_PUNCT = re.compile(r"[\s，。、；：！？“”‘’（）()《》〈〉·—…\-\[\]{}]")


@dataclass
class Chunk:
    """A piece of source material small enough to send to a model in one go."""

    text: str
    source: str
    index: int
    heading: str = ""

    @property
    def label(self) -> str:
        return f"{self.source}#{self.index + 1}"


@dataclass
class KnowledgePoint:
    """One planned knowledge point; an intermediate planning artifact, not a card."""

    id: str
    topic: str
    statement: str
    kind: str
    importance: str
    why: str
    route_reason: str
    evidence: str
    focus: str = ""
    contrast: list[str] = field(default_factory=list)
    miss_risk: str = ""
    source: str = ""
    chunk: int = 0


@dataclass
class Card:
    """One flashcard, in the shape the active profile produces."""

    kind: str = "def"
    front: str = ""
    back: str = ""
    tags: list[str] = field(default_factory=list)
    evidence: str = ""
    fields: dict[str, str] = field(default_factory=dict)
    source: str = ""
    chunk: int = 0

    def dedupe_key(self) -> str:
        """Identity used to drop duplicate cards within one build."""
        if self.fields.get("lemma"):
            base = f"{self.fields.get('lemma', '')}|{self.fields.get('meaning', '')}"
        elif self.kind == "quote":
            # One source sentence = one quote card, even if blanks move or
            # punctuation/line breaks differ between chunks.
            restored = _CLOZE_MARK.sub(lambda match: match.group(1), self.front)
            base = _LAYOUT_PUNCT.sub("", restored) or self.front
        else:
            base = self.front
        return " ".join(base.lower().split())

    def summary(self) -> str:
        if self.fields.get("lemma"):
            return f"[{self.kind}] {self.fields.get('lemma', '')} — {self.fields.get('meaning', '')}"
        text = f"[{self.kind}] {self.front}"
        if self.back:
            text += f" → {self.back}"
        return text[:120]


@dataclass
class Drop:
    """A card that failed validation, kept for the run report."""

    card: Card
    reason: str


@dataclass
class ChunkResult:
    chunk: Chunk
    cards: list[Card] = field(default_factory=list)
    dropped: list[Drop] = field(default_factory=list)
    cached: bool = False
    knowledge: list[KnowledgePoint] = field(default_factory=list)
    skipped: list[dict[str, str]] = field(default_factory=list)
    plan_title: str = ""
    plan_theme: str = ""
