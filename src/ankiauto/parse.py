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
SENTENCE_END = re.compile(r"(?<=[。！？!?])|(?<=\.)\s+")


class ParseError(RuntimeError):
    pass


def normalize(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n").replace("\u3000", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def _pack(parts: list[str], max_chars: int) -> list[str]:
    chunks: list[str] = []
    current = ""
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if current and len(current) + len(part) + 2 > max_chars:
            chunks.append(current.strip())
            current = part
        else:
            current = f"{current}\n\n{part}".strip() if current else part
    if current.strip():
        chunks.append(current.strip())
    return chunks


def _hard_split(text: str, max_chars: int) -> list[str]:
    """Last resort for a block with no paragraph breaks: cut on sentence ends."""
    sentences = [s.strip() for s in SENTENCE_END.split(text) if s.strip()]
    if len(sentences) > 1:
        return _pack(sentences, max_chars)
    return [text[i : i + max_chars].strip() for i in range(0, len(text), max_chars) if text[i : i + max_chars].strip()]


def _is_plain_heading(line: str) -> bool:
    stripped = line.strip()
    if not stripped or len(stripped) > 80 or stripped.endswith(("。", "；", "！", "？", ";", "!", "?")):
        return False
    return bool(CN_HEADING.match(stripped))


def _split_sections(text: str) -> list[tuple[str, str]]:
    """Return ``(section_text, heading_path)``; recognises Markdown and textbook headings."""
    lines = text.splitlines()
    sections: list[tuple[str, str]] = []
    heading_stack: dict[int, str] = {}
    plain_title = ""
    current_path = ""
    buffer: list[str] = []

    def flush() -> None:
        nonlocal buffer
        body = "\n".join(buffer).strip()
        if body:
            sections.append((body, current_path))
        buffer = []

    for line in lines:
        stripped = line.strip()
        match = MD_HEADING.match(stripped)
        if match:
            flush()
            level = len(match.group(1))
            heading_stack = {key: value for key, value in heading_stack.items() if key < level}
            heading_stack[level] = match.group(2).strip()
            plain_title = ""
            current_path = " / ".join(heading_stack[key] for key in sorted(heading_stack))
            buffer.append(line)
            continue
        if _is_plain_heading(line):
            flush()
            plain_title = stripped
            parents = [heading_stack[key] for key in sorted(heading_stack)]
            current_path = " / ".join([*parents, plain_title])
            buffer.append(line)
            continue
        buffer.append(line)
    flush()
    return sections


def chunk_text_with_meta(text: str, max_chars: int = 3000) -> list[tuple[str, str]]:
    """Split on headings, then paragraphs, then sentences, keeping heading context."""
    text = normalize(text)
    if not text:
        return []
    chunks: list[tuple[str, str]] = []
    for section, heading in _split_sections(text):
        pieces: list[str] = []
        if len(section) <= max_chars:
            pieces.append(section)
        else:
            paragraphs = section.split("\n\n")
            if len(paragraphs) == 1:
                pieces.extend(_hard_split(section, max_chars))
            else:
                for piece in _pack(paragraphs, max_chars):
                    pieces.extend(_hard_split(piece, max_chars) if len(piece) > max_chars else [piece])
        chunks.extend((piece.strip(), heading) for piece in pieces if piece.strip())
    # A leading section without a heading may be tiny; merge it into the next chunk.
    if len(chunks) > 1 and len(chunks[0][0]) < max_chars * 0.15:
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
