"""Read source material and cut it into chunks that fit one model call."""

from __future__ import annotations

import re
from pathlib import Path

from .models import Chunk

TEXT_SUFFIXES = {".md", ".markdown", ".txt", ".org", ".rst"}
RICH_SUFFIXES = {".pdf", ".docx", ".pptx", ".xlsx", ".epub", ".html", ".htm", ".rtf"}

HEADING = re.compile(r"(?m)^(?=#{1,6}\s)")
MD_HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
CN_HEADING = re.compile(r"^(?:[一二三四五六七八九十百]+、|第[一二三四五六七八九十百0-9]+[章节篇部]\s*)\S.*$")


class ParseError(RuntimeError):
    pass


def normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u3000", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _is_plain_heading(line: str) -> bool:
    stripped = line.strip()
    if not stripped or len(stripped) > 80 or stripped.endswith(("。", "；", "！", "？", ";", "!", "?")):
        return False
    return bool(CN_HEADING.match(stripped))


def _split_sections(text: str) -> list[tuple[str, str, str]]:
    """Return ``(header_lines, body, heading_path)`` for each section with content.

    Heading-only chains do not become standalone chunks. The active heading
    lines are carried separately so a long section can repeat them on every
    continuation chunk.
    """
    lines = text.splitlines()
    sections: list[tuple[str, str, str]] = []
    heading_stack: list[tuple[int, str, str]] = []
    plain_title = ""
    plain_line = ""
    buffer: list[str] = []

    def flush() -> None:
        nonlocal buffer
        body = "\n".join(buffer).strip()
        if body:
            header_parts = [raw for _level, _title, raw in sorted(heading_stack, key=lambda item: item[0])]
            if plain_line:
                header_parts.append(plain_line)
            path_parts = [title for _level, title, _raw in sorted(heading_stack, key=lambda item: item[0])]
            if plain_title:
                path_parts.append(plain_title)
            sections.append(("\n".join(header_parts), body, " / ".join(path_parts)))
        buffer = []

    for line in lines:
        stripped = line.strip()
        match = MD_HEADING.match(stripped)
        if match:
            flush()
            level = len(match.group(1))
            heading_stack = [item for item in heading_stack if item[0] < level]
            heading_stack.append((level, match.group(2).strip(), stripped))
            plain_title = ""
            plain_line = ""
            continue
        if _is_plain_heading(line):
            flush()
            plain_title = stripped
            plain_line = stripped
            continue
        buffer.append(line)
    flush()
    return sections


_CLOSERS = "”’\"'」』）)]】》"
_SENTENCE_STOPS = "。！？!?；;"


def _sentence_boundaries(text: str) -> list[int]:
    """End indices (including trailing whitespace) of safe sentence/line breaks."""
    boundaries: list[int] = []
    n = len(text)
    i = 0
    while i < n:
        char = text[i]
        candidate = None
        if char in _SENTENCE_STOPS:
            candidate = i + 1
        elif char == "." and (i + 1 == n or text[i + 1].isspace()):
            after = i + 1
            while after < n and text[after] in _CLOSERS:
                after += 1
            next_char = text[after] if after < n else ""
            # Do not break decimals, "e.g. foo", or lower-case abbreviations.
            if not next_char or next_char.isspace() or next_char in _CLOSERS:
                follow = after
                while follow < n and text[follow].isspace():
                    follow += 1
                if follow >= n or not text[follow].islower():
                    candidate = after
        elif char == "\n":
            candidate = i + 1
        if candidate is not None:
            while candidate < n and (text[candidate] in _CLOSERS or text[candidate].isspace()):
                candidate += 1
            if not boundaries or candidate > boundaries[-1]:
                boundaries.append(candidate)
            i = candidate
            continue
        i += 1
    if not boundaries or boundaries[-1] < n:
        boundaries.append(n)
    return boundaries


def _split_long_text(text: str, limit: int) -> list[str]:
    """Split oversized text at sentence/line boundaries without rewriting it."""
    if len(text) <= limit:
        return [text]
    boundaries = _sentence_boundaries(text)
    parts: list[str] = []
    start = 0
    cursor = 0
    n = len(text)
    while start < n:
        end = min(start + limit, n)
        if end >= n:
            parts.append(text[start:])
            break
        while cursor < len(boundaries) and boundaries[cursor] <= start:
            cursor += 1
        probe = cursor
        chosen = 0
        while probe < len(boundaries) and boundaries[probe] <= end:
            chosen = boundaries[probe]
            probe += 1
        if chosen > start:
            cut = chosen
        else:
            whitespace = max(text.rfind(" ", start, end), text.rfind("\n", start, end), text.rfind("\t", start, end))
            cut = whitespace + 1 if whitespace > start else end
        pieces = text[start:cut]
        if pieces:
            parts.append(pieces)
            start = cut
        else:  # pragma: no cover - defensive guard for unusual whitespace
            start = end
    return parts


def _split_section(header: str, body: str, max_chars: int) -> list[str]:
    """Pack paragraphs under ``header`` within the caller's character budget."""
    if header and len(header) + 2 + 24 > max_chars:
        header = header.splitlines()[-1].strip()
        if len(header) + 2 + 24 > max_chars:
            header = header[: max(1, max_chars // 3)].rstrip()
    prefix = f"{header}\n\n" if header else ""
    budget = max_chars - len(prefix)
    if budget < 1:
        prefix, budget = "", max_chars
    paragraphs = [paragraph.strip() for paragraph in re.split(r"\n{2,}", body.strip()) if paragraph.strip()]
    units: list[tuple[str, str]] = []
    for paragraph in paragraphs:
        pieces = _split_long_text(paragraph, budget)
        for index, piece in enumerate(pieces):
            separator = "\n\n" if index == 0 and units else ""
            units.append((piece, separator))

    chunks: list[str] = []
    current = ""
    for piece, separator in units:
        if current and len(current) + len(separator) + len(piece) > budget:
            chunks.append(current.strip())
            current = piece
        else:
            current = f"{current}{separator}{piece}" if current else piece
    if current.strip():
        chunks.append(current.strip())
    return [f"{prefix}{piece}".strip() for piece in chunks if piece.strip()]


def chunk_text_with_meta(text: str, max_chars: int = 3000) -> list[tuple[str, str]]:
    """Split on headings, paragraphs, then sentences; repeat heading context."""
    text = normalize(text)
    if not text:
        return []
    chunks: list[tuple[str, str]] = []
    for header, body, heading in _split_sections(text):
        chunks.extend((piece, heading) for piece in _split_section(header, body, max_chars) if piece.strip())
    # A tiny opening preface/heading is more useful as context for the first
    # real section than as a model request of its own.
    if len(chunks) > 1 and len(chunks[0][0]) < max_chars * 0.15:
        if len(chunks[0][0]) + 2 + len(chunks[1][0]) <= max_chars:
            chunks[1] = (f"{chunks[0][0]}\n\n{chunks[1][0]}", chunks[1][1] or chunks[0][1])
            chunks.pop(0)
    return chunks


def chunk_text(text: str, max_chars: int = 3000) -> list[str]:
    """Split on headings, then paragraphs, then sentences — never inside a heading block."""
    return [piece for piece, _heading in chunk_text_with_meta(text, max_chars)]


def read_source(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in TEXT_SUFFIXES:
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix == ".pdf":
        from .extract import PDFError, pdf_to_text

        try:
            return pdf_to_text(path)
        except PDFError as exc:
            raise ParseError(str(exc)) from exc
    if suffix in RICH_SUFFIXES:
        try:
            from markitdown import MarkItDown
        except ModuleNotFoundError as exc:  # pragma: no cover - optional extra
            raise ParseError(
                f"{path.name}: reading {suffix} needs the 'parse' extra:\n"
                f"    pip install 'ankiauto[parse]'"
            ) from exc
        result = MarkItDown().convert(str(path))
        return result.text_content
    raise ParseError(f"{path.name}: unsupported file type {suffix!r}")


def load_chunks(paths: list[Path], max_chars: int = 3000) -> list[Chunk]:
    chunks: list[Chunk] = []
    for path in paths:
        text = read_source(path)
        pieces = chunk_text_with_meta(text, max_chars)
        if not pieces:
            continue
        for index, (piece, heading) in enumerate(pieces):
            chunks.append(Chunk(text=piece, source=path.name, index=index, heading=heading))
    return chunks
