"""PDF → clean text for Chinese textbooks and question banks.

Raw pypdf output needs three repairs before it is usable as study material:
running heads with page numbers, lines broken mid-sentence by the typesetter,
and Kangxi radical codepoints (U+2F00 block) that some PDF fonts emit instead
of 人 / 色 / 文.

pypdf is vendored under vendor/ so this works on a bare Windows Python.
"""

from __future__ import annotations

import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

DIGITS = re.compile(r"\d+")
SPACES = re.compile(r"[ \t\u3000]+")
SENT_END = re.compile(r"(?<=[。！？；])")
TOC_LEADERS = re.compile(r"(\.{3,}|…{2,}|·{3,})")
CJK = "\u4e00-\u9fff"


def normalize_cjk(text: str) -> str:
    """Chinese typography repair: these PDFs emit ASCII punctuation and stray spaces."""
    if not text:
        return text
    text = re.sub(rf"(?<=[{CJK}])[ \t]+(?=[{CJK}])", "", text)
    for half, full in ((",", "，"), (";", "；"), ("!", "！"), ("?", "？"), (":", "：")):
        text = re.sub(rf"(?<=[{CJK}]){re.escape(half)}", full, text)
        text = re.sub(rf"{re.escape(half)}(?=[{CJK}])", full, text)
    text = re.sub(rf"(?<=[{CJK}])\s*\.(?=[{CJK}]|$)", "。", text, flags=re.M)
    text = re.sub(rf"([{CJK}])\s*[（(](\d{{1,2}})[)）]", r"\1（\2）", text)
    return text

HEADING_PATTERNS = [
    re.compile(r"^第[一二三四五六七八九十百]+[章节]"),
    re.compile(r"^[一二三四五六七八九十]+、"),
    re.compile(r"^（[一二三四五六七八九十]+）"),
    re.compile(r"^导\s*论"),
    re.compile(r"^结\s*语"),
    re.compile(r"^后\s*记"),
    re.compile(r"^第[一二三四五六七八九十]+部分"),
]

BANK_MARKERS = [
    re.compile(r"^【答案】"),
    re.compile(r"^【解析】"),
    re.compile(r"^\d+[.．、]\s*"),
    re.compile(r"^[（(]\d+[)）]"),
    re.compile(r"^[①②③④⑤⑥⑦⑧⑨⑩]"),
]


class PDFError(RuntimeError):
    pass


def _ensure_pypdf():
    try:
        import pypdf  # noqa: F401

        return
    except ModuleNotFoundError:
        pass
    here = Path(__file__).resolve()
    for base in (here.parents[2] if len(here.parents) > 2 else None, here.parents[1]):
        if base is None:
            continue
        vendor = base / "vendor"
        if vendor.is_dir():
            sys.path.insert(0, str(vendor))
            break
    try:
        import pypdf  # noqa: F401
    except ModuleNotFoundError as exc:
        raise PDFError(
            "reading PDFs needs pypdf:\n    pip install pypdf\n"
            "(or use a Markdown/TXT copy of the material)"
        ) from exc


def normalize_chars(text: str) -> str:
    return unicodedata.normalize("NFKC", text)


def is_toc_page(lines: list[str]) -> bool:
    """Table-of-contents pages extract as dot leaders and bare section numbers."""
    if len(lines) < 6:
        return False
    numeric = sum(1 for line in lines if re.fullmatch(r"[\d.\s]+", line))
    leaders = sum(1 for line in lines if TOC_LEADERS.search(line))
    return numeric / len(lines) > 0.3 or leaders / len(lines) > 0.25


def strip_running_heads(pages: list[list[str]]) -> list[list[str]]:
    """A header is a short first line that repeats across pages once digits are removed."""
    counts: Counter[str] = Counter()
    for lines in pages:
        if not lines:
            continue
        key = DIGITS.sub("", lines[0]).replace(" ", "")
        if len(key) <= 40:
            counts[key] += 1
    repeated = {key for key, count in counts.items() if count >= 3 and key}

    cleaned = []
    for lines in pages:
        lines = list(lines)
        while lines:
            first = lines[0]
            key = DIGITS.sub("", first).replace(" ", "")
            is_page_number = bool(re.fullmatch(r"[\d\s]+", first))
            if is_page_number or (key in repeated and len(first) <= 40):
                lines.pop(0)
                continue
            break
        cleaned.append(lines)
    return cleaned


def is_heading(line: str) -> bool:
    return any(pattern.match(line) for pattern in HEADING_PATTERNS)


def is_bank_marker(line: str) -> bool:
    return any(pattern.match(line) for pattern in BANK_MARKERS)


def emit_paragraph(buffer: list[str], out: list[str]) -> None:
    if not buffer:
        return
    text = re.sub(r"\s+", " ", "".join(buffer)).strip()
    if not text:
        return
    sentences = [s for s in SENT_END.split(text) if s.strip()]
    paragraph: list[str] = []
    for sentence in sentences:
        paragraph.append(sentence)
        if sum(len(part) for part in paragraph) >= 220:
            out.append("".join(paragraph).strip())
            paragraph = []
    if paragraph:
        out.append("".join(paragraph).strip())
    buffer.clear()


def reflow(pages: list[list[str]], kind: str) -> list[str]:
    out: list[str] = []
    buffer: list[str] = []
    for lines in pages:
        for line in lines:
            structural = is_heading(line) or (kind == "bank" and is_bank_marker(line))
            if structural:
                emit_paragraph(buffer, out)
                out.append(line)
                out.append("")
                continue
            buffer.append(line)
            if len(line) <= 12 and line.endswith(("。", "！", "？")):
                emit_paragraph(buffer, out)
            elif len("".join(buffer)) > 900:
                emit_paragraph(buffer, out)
    emit_paragraph(buffer, out)
    cleaned: list[str] = []
    for line in out:
        if line == "" and cleaned and cleaned[-1] == "":
            continue
        cleaned.append(line)
    return cleaned


def detect_kind(text: str) -> str:
    return "bank" if text.count("【答案】") >= 3 else "book"


def pdf_to_text(path: Path, kind: str = "auto") -> str:
    _ensure_pypdf()
    from pypdf import PdfReader

    try:
        reader = PdfReader(str(path))
    except Exception as exc:
        raise PDFError(f"{path.name}: cannot open PDF ({exc})") from exc
    if reader.is_encrypted:
        raise PDFError(f"{path.name}: PDF is encrypted")

    pages: list[list[str]] = []
    for page in reader.pages:
        text = normalize_chars(page.extract_text() or "")
        lines = [SPACES.sub(" ", line).strip() for line in text.splitlines()]
        pages.append([line for line in lines if line])

    pages = [lines for lines in pages if not is_toc_page(lines)]
    pages = strip_running_heads(pages)

    joined = "\n".join("\n".join(lines) for lines in pages)
    resolved = detect_kind(joined) if kind == "auto" else kind
    lines = reflow(pages, resolved)
    return normalize_cjk("\n".join(lines).strip() + "\n")
