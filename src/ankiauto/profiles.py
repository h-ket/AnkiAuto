"""The three subject profiles: card kinds, prompt files, validators, note models.

A profile is the whole difference between subjects. The pipeline (parse → chunk →
model → validate → export) is shared; only these declarations change.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

PROMPT_DIR = Path(__file__).resolve().parent.parent.parent / "prompts"

# Where prompts live once installed as a wheel (bundled next to the package).
_BUNDLED_PROMPT_DIR = Path(__file__).resolve().parent / "prompts"


@dataclass(frozen=True)
class Profile:
    name: str
    title: str
    kinds: tuple[str, ...]
    prompt_file: str
    validators: tuple[str, ...]
    csv_columns: tuple[str, ...]
    deck_suffix: str = ""
    notes: str = ""
    extra: dict[str, str] = field(default_factory=dict)

    def prompt(self) -> str:
        for base in (_BUNDLED_PROMPT_DIR, PROMPT_DIR):
            path = base / self.prompt_file
            if path.exists():
                return path.read_text(encoding="utf-8")
        raise FileNotFoundError(f"prompt file missing: {self.prompt_file}")


PROFILES: dict[str, Profile] = {
    "stem": Profile(
        name="stem",
        title="理工科：定义 / 条件 / 推导 / 反例 / 算例 / 严格变式出题",
        kinds=("def", "cond", "step", "trap", "calc", "apply"),
        prompt_file="stem.md",
        validators=("common", "no_banned_phrases", "atomize", "back_len", "variant_grounding"),
        csv_columns=("front", "back", "tags", "kind"),
        deck_suffix="STEM",
    ),
    "politics": Profile(
        name="politics",
        title="思政：原文填空 / 要点简答 / 易混辨析 / 时间线 / 附加变式",
        kinds=("quote", "point", "distinguish", "time", "apply"),
        prompt_file="politics.md",
        validators=(
            "common",
            "planned_type",
            "no_banned_phrases",
            "evidence_substring",
            "original_verbatim",
            "politics_quality",
            "point_count",
            "quote_cloze",
            "variant_grounding",
        ),
        csv_columns=("front", "back", "tags", "kind"),
        deck_suffix="思政",
    ),
    "lang": Profile(
        name="lang",
        title="语言：认词 / 产出 / 语境填空",
        kinds=("vocab",),
        prompt_file="lang.md",
        validators=("vocab",),
        csv_columns=(
            "lemma",
            "pos",
            "reading",
            "meaning",
            "example",
            "example_cloze",
            "collocation",
            "tags",
        ),
        deck_suffix="Lang",
    ),
}


def get_profile(name: str) -> Profile:
    try:
        return PROFILES[name]
    except KeyError:
        choices = ", ".join(PROFILES)
        raise SystemExit(f"unknown profile {name!r}; choose one of: {choices}") from None


def model_instructions(profile: Profile) -> str:
    """The JSON contract appended to every prompt, kept identical across subjects."""
    if profile.name == "lang":
        return (
            'Output JSON only: {"cards": [{"kind": "vocab", "lemma": str, "pos": str, '
            '"reading": str, "meaning": str, "example": str, "example_cloze": str, '
            '"collocation": str, "tags": [str]}]}'
        )
    kinds = " | ".join(profile.kinds)
    return (
        'Output JSON only: {"cards": [{"kind": kind, "front": str, "back": str, '
        f'"tags": [str], "evidence": str, "operation": str (apply only), '
        '"basis": [str] (apply only), "answer_basis": [str] (apply only)}]}  '
        f'where kind is one of: {kinds}.'
    )
