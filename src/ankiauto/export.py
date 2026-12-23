"""Write cards out: a plain CSV for inspection, or a ready-to-import .apkg.

Both use only the standard library, so the tool runs on a bare Windows Python.
"""

from __future__ import annotations

import csv
import html
import re
from pathlib import Path

from .apkg import ApkgWriter, Model
from .models import Card
from .profiles import Profile

CLOZE = re.compile(r"\{\{c\d+::(.+?)\}\}")

STEM_MODEL_ID = 1735000101
POLITICS_MODEL_ID = 1735000102
LANG_MODEL_ID = 1735000103
POLITICS_CLOZE_ID = 1735000104

STEM_CSS = ".card{font-family:arial;font-size:20px;text-align:center}"
POLITICS_CSS = ".card{font-family:arial;font-size:19px;text-align:left;line-height:1.6}"
LANG_CSS = (
    ".card{font-family:arial;font-size:19px;text-align:center}"
    ".lemma{font-size:1.6em;font-weight:600}.pos{color:#888;font-size:.85em}"
    ".ex{margin-top:.5em}.colloc{color:#666;font-size:.9em}.meaning{font-size:1.2em}"
)


def to_html(text: str) -> str:
    """Escape for Anki, keep line breaks. LaTeX delimiters pass through untouched."""
    return html.escape(text, quote=False).replace("\n", "<br>")


def blank_out(text: str) -> str:
    """Turn {{c1::term}} into a visible underscore blank (for non-cloze note types)."""
    return CLOZE.sub("____", text)


def write_csv(cards: list[Card], profile: Profile, path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(profile.csv_columns))
        writer.writeheader()
        for card in cards:
            row = {column: "" for column in profile.csv_columns}
            if profile.name == "lang":
                row.update({k: v for k, v in card.fields.items() if k in row})
                row["tags"] = " ".join(card.tags)
            else:
                row.update(
                    {"front": card.front, "back": card.back, "tags": " ".join(card.tags), "kind": card.kind}
                )
            writer.writerow(row)
    return path


def _stem_model() -> Model:
    return Model(
        STEM_MODEL_ID,
        "AnkiAuto STEM",
        fields=["Front", "Back"],
        templates=[("Card 1", "{{Front}}", "{{FrontSide}}<hr id=answer>{{Back}}")],
        css=STEM_CSS,
    )


def _politics_basic() -> Model:
    return Model(
        POLITICS_MODEL_ID,
        "AnkiAuto 思政·要点",
        fields=["Front", "Back"],
        templates=[("Card 1", "{{Front}}", "{{FrontSide}}<hr id=answer>{{Back}}")],
        css=POLITICS_CSS,
    )


def _politics_cloze() -> Model:
    return Model(
        POLITICS_CLOZE_ID,
        "AnkiAuto 思政·原文",
        fields=["Text", "Back Extra"],
        templates=[("Cloze", "{{cloze:Text}}", "{{cloze:Text}}<br>{{Back Extra}}")],
        css=POLITICS_CSS,
        cloze=True,
        req=[[0, "all", [0]]],
    )


def _lang_model() -> Model:
    return Model(
        LANG_MODEL_ID,
        "AnkiAuto Lang",
        fields=["Lemma", "Pos", "Reading", "Meaning", "Example", "ExampleBlank", "Collocation"],
        templates=[
            (
                "1 认词",
                "<div class=lemma>{{Lemma}}</div><div class=pos>{{Pos}}</div>",
                "{{FrontSide}}<hr id=answer>{{Meaning}}<div class=ex>{{Example}}</div>"
                "<div class=colloc>{{Collocation}}</div>",
            ),
            (
                "2 产出",
                "<div class=meaning>{{Meaning}}</div>",
                "{{FrontSide}}<hr id=answer><div class=lemma>{{Lemma}}</div>{{Reading}}"
                "<div class=ex>{{Example}}</div>",
            ),
            (
                "3 语境填空",
                "<div class=ex>{{ExampleBlank}}</div>",
                "{{FrontSide}}<hr id=answer>{{Meaning}}<div class=ex>{{Example}}</div>",
            ),
        ],
        css=LANG_CSS,
        req=[[0, "all", [0]], [1, "all", [3]], [2, "all", [5]]],
    )


def build_apkg(cards: list[Card], profile: Profile, deck_name: str, path: Path) -> Path:
    writer = ApkgWriter(deck_name)

    if profile.name == "stem":
        model = _stem_model()
        for card in cards:
            writer.add(model, [to_html(card.front), to_html(card.back)], card.tags)

    elif profile.name == "politics":
        basic, cloze = _politics_basic(), _politics_cloze()
        for card in cards:
            if card.kind == "quote":
                writer.add(cloze, [to_html(card.front), ""], card.tags, ords=[0])
            else:
                writer.add(basic, [to_html(card.front), to_html(card.back)], card.tags)

    elif profile.name == "lang":
        model = _lang_model()
        for card in cards:
            fields = card.fields
            writer.add(
                model,
                [
                    to_html(fields.get("lemma", "")),
                    to_html(fields.get("pos", "")),
                    to_html(fields.get("reading", "")),
                    to_html(fields.get("meaning", "")),
                    to_html(fields.get("example", "")),
                    to_html(blank_out(fields.get("example_cloze", ""))),
                    to_html(fields.get("collocation", "")),
                ],
                card.tags,
            )
    else:  # pragma: no cover - profiles are a closed set
        raise SystemExit(f"no exporter for profile {profile.name}")

    return writer.write(path)
