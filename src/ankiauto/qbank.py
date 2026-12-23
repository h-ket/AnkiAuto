"""Question-bank import: 题目 + 【答案】 + 【解析】 → Anki cards, no model call.

For 思政 主观题 the official wording is the asset, so answers are kept verbatim;
only the numbering is put on its own line so the card is readable.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass, field
from pathlib import Path

from .apkg import ApkgWriter, Model
from .export import to_html

CHAPTER = re.compile(r"^第([一二三四五六七八九十]+)章\s*(.+)$")
SECTION = re.compile(r"^[一二三四五六七八九十]+、\s*(.+?)\s*(?:\(\s*\))?$")
QUESTION = re.compile(r"^(\d+)[.．]\s+(.*)$")
EXAM_TAG = re.compile(r"[\[［]([^\]］]*(?:年|研|真题|期末|期中)[^\]］]*)[\]］]")
CHOICE_PARTS = re.compile(
    r"A[.．、]\s*(.+?)\s*B[.．、]\s*(.+?)\s*C[.．、]\s*(.+?)\s*D[.．、]\s*(.+)$", re.S
)
ANSWER_LETTER = re.compile(r"^\s*([A-D]{1,4})\b")

SUBJECTIVE_SECTIONS = {
    "问答题",
    "简答题",
    "论述题",
    "概念题",
    "辨析题",
    "材料分析题",
}


@dataclass
class BankCard:
    front: str
    back: str
    kind: str
    tags: list[str] = field(default_factory=list)


def clean(text: str) -> str:
    from .extract import normalize_cjk

    text = text.replace("\u3000", " ").replace("\xa0", " ")
    text = re.sub(r"[ \t]+", " ", text)
    text = re.sub(r"\n{2,}", "\n", text)
    return normalize_cjk(text.strip())


def split_points(answer: str) -> str:
    """Put each (1)/(2)/① point on its own line so the card is readable in Anki."""
    answer = re.sub(r"(?<!\n)\s*[（(](\d{1,2})[)）]\s*", r"\n(\1) ", answer)
    answer = re.sub(r"\s*([①②③④⑤⑥⑦⑧⑨⑩])", r"\n\1", answer)
    answer = re.sub(r"\n{2,}", "\n", answer)
    return answer.strip()


def parse(markdown: str) -> list[BankCard]:
    lines = [line.strip() for line in markdown.splitlines()]
    chapter = ""
    part = "课后习题"
    section = ""
    section_fresh = False
    cards: list[BankCard] = []

    index = 0
    while index < len(lines):
        line = lines[index]
        if not line:
            index += 1
            continue

        match = CHAPTER.match(line)
        if match:
            chapter = f"第{match.group(1)}章"
            part = "课后习题"
            section = ""
            section_fresh = False
            index += 1
            continue

        match = SECTION.match(line)
        if match and len(line) <= 20:
            # A second "一、" with no chapter heading in between starts the 真题 part.
            if line.startswith("一、") and section and not section_fresh:
                part = "考研真题"
                chapter = ""
            section = match.group(1)
            section_fresh = True
            index += 1
            continue
        section_fresh = False

        match = QUESTION.match(line)
        if not match:
            index += 1
            continue

        stem = match.group(2)
        exam_tags = EXAM_TAG.findall(stem)
        stem = EXAM_TAG.sub("", stem).strip()
        body: list[str] = []
        index += 1

        while index < len(lines):
            peek = lines[index]
            if not peek:
                index += 1
                continue
            if peek.startswith("【答案】") or peek.startswith("【解析】"):
                break
            if QUESTION.match(peek) or CHAPTER.match(peek) or (SECTION.match(peek) and len(peek) <= 20):
                break
            body.append(peek)
            index += 1

        full_stem = clean(stem + " " + " ".join(body)) if body else clean(stem)

        answer, analysis = "", ""
        if index < len(lines) and lines[index].startswith("【答案】"):
            remainder = lines[index][len("【答案】") :].strip()
            index += 1
            parts: list[str] = [remainder] if remainder else []
            while index < len(lines):
                peek = lines[index]
                if not peek:
                    index += 1
                    continue
                if peek.startswith("【解析】"):
                    break
                if QUESTION.match(peek) or CHAPTER.match(peek) or (SECTION.match(peek) and len(peek) <= 20):
                    break
                parts.append(peek)
                index += 1
            answer = clean("\n".join(parts))

        if index < len(lines) and lines[index].startswith("【解析】"):
            remainder = lines[index][len("【解析】") :].strip()
            index += 1
            parts = [remainder] if remainder else []
            while index < len(lines):
                peek = lines[index]
                if not peek:
                    index += 1
                    continue
                if QUESTION.match(peek) or CHAPTER.match(peek) or (SECTION.match(peek) and len(peek) <= 20):
                    break
                parts.append(peek)
                index += 1
            analysis = clean("\n".join(parts))

        tags = [tag for tag in [part, chapter, section] if tag] + [
            tag.strip() for tag in exam_tags if tag.strip()
        ]
        tags = list(dict.fromkeys(tags))

        if "选择" in section:
            choice = CHOICE_PARTS.search(full_stem)
            letters = ANSWER_LETTER.match(answer or "")
            if not choice or not letters:
                continue
            stem_text = full_stem[: choice.start()].strip()
            options = [choice.group(i).strip() for i in range(1, 5)]
            picked = [
                option for i, option in enumerate(options) if "ABCD"[i] in letters.group(1)
            ]
            back = "答案：" + "".join(sorted(letters.group(1)))
            if picked:
                back += "　" + "；".join(picked)
            if analysis:
                back += "\n解析：" + analysis
            cards.append(BankCard(front=stem_text, back=back, kind="choice", tags=tags))
        else:
            if not answer:
                continue
            cards.append(
                BankCard(front=full_stem, back=split_points(answer), kind="subjective", tags=tags)
            )

    return cards


def build(cards: list[BankCard], deck_name: str, apkg: Path, csv_path: Path | None = None) -> None:
    model = Model(
        1735000105,
        "AnkiAuto 思政·题库",
        fields=["Front", "Back"],
        templates=[("Card 1", "{{Front}}", "{{FrontSide}}<hr id=answer>{{Back}}")],
        css=".card{font-family:arial;font-size:18px;text-align:left;line-height:1.6}",
    )
    writer = ApkgWriter(deck_name)
    for card in cards:
        writer.add(model, [to_html(card.front), to_html(card.back)], card.tags)
    writer.write(apkg)

    if csv_path:
        with open(csv_path, "w", encoding="utf-8", newline="") as fh:
            rows = csv.writer(fh)
            rows.writerow(["front", "back", "tags", "kind"])
            for card in cards:
                rows.writerow([card.front, card.back, " ".join(card.tags), card.kind])
