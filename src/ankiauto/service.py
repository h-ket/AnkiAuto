"""Shared build pipeline used by the CLI and the local web interface.

The engine is deliberately UI-agnostic: callers pass settings, receive a
:class:`BuildOutcome`, and may supply a ``notify`` callback for live progress.
"""

from __future__ import annotations

import time
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

from .cache import CardCache
from .config import PROVIDER_PRESETS
from .export import build_apkg, write_csv
from .llm import MOCK_ENV, LLMError, generate_cards
from .models import Card, Chunk, ChunkResult, Drop
from .parse import ParseError, chunk_text, load_chunks
from .politics_pipeline import (
    build_study_map,
    generate_politics_chunk,
    knowledge_from_meta,
    prompt_fingerprint as politics_prompt_fingerprint,
    render_study_guide,
)
from .profiles import Profile, get_profile, model_instructions
from .validate import dedupe, validate_all

Notify = Callable[[dict[str, Any]], None]
FORMATS = ("apkg", "csv", "both")
CONTENT_RETRY_CODES = frozenset({"invalid_json", "bad_shape", "truncated", "empty_response"})


class BuildError(RuntimeError):
    """A setup/input problem; ``code`` mirrors the CLI exit code (usually 2)."""

    def __init__(self, message: str, code: int = 2) -> None:
        super().__init__(message)
        self.code = code


@dataclass
class BuildOutcome:
    profile: Profile
    cfg: dict
    chunks: list[Chunk]
    total: int
    results: list[ChunkResult] = field(default_factory=list)
    accepted: list[Card] = field(default_factory=list)
    dropped: list[Drop] = field(default_factory=list)
    failures: int = 0
    elapsed: float = 0.0
    deck_name: str = ""
    outputs: list[Path] = field(default_factory=list)
    failure_details: list[dict[str, Any]] = field(default_factory=list)
    study_map: dict[str, Any] | None = None

    @property
    def cached_count(self) -> int:
        return sum(1 for result in self.results if result.cached)

    @property
    def exit_code(self) -> int:
        """0 only when every chunk succeeded and at least one card survived."""
        return 0 if self.accepted and not self.failures else 1


def slugify(text: str) -> str:
    """Safe file/deck stem: keep Unicode letters and digits, collapse the rest."""
    keep = [ch if ch.isalnum() or ch in "-_" else "_" for ch in text]
    return "".join(keep).strip("_") or "deck"


def check_ready(cfg: dict, *, dry_run: bool = False) -> None:
    """Validate the live-call settings, raising BuildError with a clear reason."""
    if dry_run or cfg.get("mock"):
        return
    if not cfg.get("base_url"):
        raise BuildError(f"provider {cfg.get('provider')!r} 没有 base_url，请加 --base-url")
    if not cfg.get("model"):
        raise BuildError("没有配置模型，请加 --model（用 ankiauto models 可以看到可用 id）")
    if not cfg.get("api_key") and cfg.get("provider") != "ollama":
        key_env = PROVIDER_PRESETS.get(cfg.get("provider"), {}).get("key_env", "ANKIAUTO_API_KEY")
        raise BuildError(f"没有 API key。设置环境变量 {key_env}，或用 ankiauto-key.cmd run 注入")


def planned_outputs(
    deck_name: str,
    fmt: str,
    output: Path | None = None,
    *,
    output_dir: Path | None = None,
) -> list[tuple[str, Path]]:
    """Return ``[(format, path)]`` in the same order the CLI has always written."""
    if fmt not in FORMATS:
        raise BuildError(f"unknown output format {fmt!r}; choose apkg, csv or both")
    base = Path(output_dir) if output_dir is not None else Path(".")
    planned: list[tuple[str, Path]] = []
    if fmt in ("csv", "both"):
        target = Path(output) if output is not None and fmt == "csv" else base / f"{slugify(deck_name)}.csv"
        planned.append(("csv", target))
    if fmt in ("apkg", "both"):
        target = Path(output) if output is not None and fmt == "apkg" else base / f"{slugify(deck_name)}.apkg"
        planned.append(("apkg", target))
    return planned


def _is_mock(cfg: dict) -> bool:
    return bool(cfg.get("mock") or os.environ.get(MOCK_ENV) == "1")


def _generate_once(cfg: dict, profile: Profile, chunk: Chunk) -> tuple[list[Card], dict[str, Any]]:
    if profile.name == "politics" and not _is_mock(cfg):
        return generate_politics_chunk(cfg, chunk)
    return generate_cards(cfg, profile, chunk.text), {}


def _merge_meta(metas: list[dict[str, Any]], chunk: Chunk) -> dict[str, Any]:
    active = [meta for meta in metas if meta]
    if not active:
        return {}
    if len(active) == 1:
        return active[0]
    points: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    themes: list[str] = []
    for meta in active:
        points.extend(meta.get("knowledge_points") or [])
        skipped.extend(meta.get("skipped") or [])
        theme = str(meta.get("theme") or "").strip()
        if theme and theme not in themes:
            themes.append(theme)
    return {
        "section_title": chunk.heading or chunk.label,
        "theme": "；".join(themes),
        "knowledge_points": points,
        "skipped": skipped,
    }


def _generate_with_recovery(
    cfg: dict, profile: Profile, chunk: Chunk, depth: int = 1
) -> tuple[list[Card], dict[str, Any], str | None]:
    """Generate one chunk, retrying malformed/truncated replies and splitting if needed.

    Returns ``(cards, meta, recovery)`` where recovery is ``None`` or ``"split"``.
    HTTP/auth failures propagate immediately; content-shape failures get one
    clean retry and then a smaller-chunk fallback.
    """
    attempts = 1 + max(0, int(cfg.get("content_retries", 1)))
    last_error: LLMError | None = None
    for attempt in range(attempts):
        try:
            cards, meta = _generate_once(cfg, profile, chunk)
            return cards, meta, None
        except LLMError as exc:
            last_error = exc
            if exc.code not in CONTENT_RETRY_CODES:
                raise
            if attempt + 1 < attempts:
                delay = float(cfg.get("content_retry_delay", 0.6))
                if delay > 0:
                    time.sleep(delay * (attempt + 1))
    text = chunk.text
    if depth > 0 and len(text) >= 1200 and last_error is not None:
        max_piece = max(500, int(len(text) * 0.55))
        pieces = chunk_text(text, max_chars=max_piece)
        if len(pieces) >= 2 and all(len(piece) < len(text) for piece in pieces):
            combined: list[Card] = []
            metas: list[dict[str, Any]] = []
            for piece in pieces:
                subchunk = Chunk(text=piece, source=chunk.source, index=chunk.index, heading=chunk.heading)
                cards, meta, _nested = _generate_with_recovery(cfg, profile, subchunk, depth - 1)
                combined.extend(cards)
                if meta:
                    metas.append(meta)
            return combined, _merge_meta(metas, chunk), "split"
    if last_error is not None:
        raise last_error
    return [], {}, None  # pragma: no cover - attempts >= 1


def build_cards(
    inputs: list[Path] | list[str],
    profile_name: str,
    cfg: dict,
    *,
    deck: str | None = None,
    fmt: str = "apkg",
    output: Path | None = None,
    limit: int | None = None,
    dry_run: bool = False,
    no_cache: bool = False,
    cache_root: Path | None = None,
    output_dir: Path | None = None,
    notify: Notify | None = None,
) -> BuildOutcome:
    """Run parse → chunk → model → validate → export and report progress events.

    Raises :class:`BuildError` for bad settings or unreadable input. A run in
    which no card passes validation is returned normally with an empty
    ``accepted`` list and ``exit_code == 1`` so callers can show the dropped
    reasons.
    """
    profile = get_profile(profile_name)
    sink: Notify = notify or (lambda _event: None)
    emit_lock = threading.Lock()

    def emit(event: dict[str, Any]) -> None:
        # Worker chunks may finish concurrently; callers receive whole events one at a time.
        with emit_lock:
            sink(event)
    if fmt not in FORMATS:
        raise BuildError(f"unknown output format {fmt!r}; choose apkg, csv or both")
    if limit is not None:
        limit = int(limit)
        if limit < 1:
            raise BuildError("--limit 必须为正整数")
    try:
        workers = int(cfg.get("concurrency", 3))
    except (TypeError, ValueError) as exc:
        raise BuildError("并发分块数 concurrency 必须是整数") from exc
    if workers < 1:
        raise BuildError("并发分块数 concurrency 至少为 1")
    workers = min(workers, 8)
    check_ready(cfg, dry_run=dry_run)

    paths = [Path(item) for item in inputs]
    if not paths:
        raise BuildError("没有输入文件")
    for path in paths:
        if not path.exists():
            raise BuildError(f"找不到文件：{path}")

    started = time.time()
    try:
        chunks = load_chunks(paths, max_chars=int(cfg["chunk_size"]))
    except ParseError as exc:
        raise BuildError(str(exc)) from exc
    if not chunks:
        raise BuildError("输入里没有可读内容")

    total = min(len(chunks), limit) if limit else len(chunks)
    deck_name = deck or f"{paths[0].stem}·{profile.deck_suffix or profile.name}"

    if dry_run:
        return BuildOutcome(
            profile=profile,
            cfg=dict(cfg),
            chunks=chunks,
            total=total,
            elapsed=time.time() - started,
            deck_name=deck_name,
        )

    planned = chunks[:total]
    emit(
        {
            "type": "prepared",
            "total": total,
            "chunks": [
                {"index": position, "label": chunk.label, "chars": len(chunk.text)}
                for position, chunk in enumerate(planned, start=1)
            ],
        }
    )

    is_mock = _is_mock(cfg)
    if profile.name == "politics" and not is_mock:
        prompt_fingerprint = politics_prompt_fingerprint()
    else:
        prompt_fingerprint = profile.prompt() + model_instructions(profile)
    cache = CardCache(cache_root or Path.cwd(), enabled=not no_cache)
    # Mock output must never be served as a real (paid) model result, or vice versa.
    cache_model = f"mock::{cfg['model']}" if is_mock else cfg["model"]
    results: list[ChunkResult] = []
    failures = 0
    failure_details: list[dict[str, Any]] = []


    control = cfg.get("_control")

    def run_chunk(index: int, chunk: Chunk) -> tuple[int, ChunkResult | None, dict[str, Any] | None]:
        if control is not None:
            control.wait_if_paused()
        emit(
            {
                "type": "chunk_start",
                "index": index,
                "total": total,
                "label": chunk.label,
                "chars": len(chunk.text),
            }
        )
        chunk_started = time.time()
        key = cache.key(profile, cache_model, prompt_fingerprint, chunk.text)
        cached = cache.get_entry(key)
        if cached is not None:
            raw_cards, meta, from_cache = cached["cards"], cached["meta"], True
            recovery = None
        else:
            try:
                raw_cards, meta, recovery = _generate_with_recovery(cfg, profile, chunk)
            except LLMError as exc:
                message = str(exc)
                detail = {"index": index, "label": chunk.label, "error": message}
                emit(
                    {
                        "type": "chunk_done",
                        "index": index,
                        "total": total,
                        "label": chunk.label,
                        "status": "failed",
                        "error": message,
                        "duration": round(time.time() - chunk_started, 2),
                    }
                )
                return index, None, detail
            cache.put_entry(key, raw_cards, meta)
            from_cache = False

        for card in raw_cards:
            card.source, card.chunk = chunk.source, chunk.index
        kept, dropped = validate_all(raw_cards, chunk, profile)
        knowledge = knowledge_from_meta(meta)
        result = ChunkResult(
            chunk=chunk,
            cards=kept,
            dropped=dropped,
            cached=from_cache,
            knowledge=knowledge,
            skipped=list(meta.get("skipped") or []),
            plan_title=str(meta.get("section_title") or ""),
            plan_theme=str(meta.get("theme") or ""),
        )
        emit(
            {
                "type": "chunk_done",
                "index": index,
                "total": total,
                "label": chunk.label,
                "status": "ok",
                "kept": len(kept),
                "dropped": len(dropped),
                "points": len(knowledge),
                "cached": from_cache,
                "recovered": recovery,
                "duration": round(time.time() - chunk_started, 2),
            }
        )
        return index, result, None

    work = list(enumerate(planned, start=1))
    if workers > 1 and len(work) > 1:
        with ThreadPoolExecutor(max_workers=min(workers, len(work)), thread_name_prefix="ankiauto-chunk") as pool:
            completed = list(pool.map(lambda pair: run_chunk(pair[0], pair[1]), work))
    else:
        completed = [run_chunk(index, chunk) for index, chunk in work]
    for _index, result, detail in sorted(completed, key=lambda entry: entry[0]):
        if detail is not None:
            failures += 1
            failure_details.append(detail)
        elif result is not None:
            results.append(result)
    if control is not None:
        control.wait_if_paused()

    accepted: list[Card] = []
    dropped_all: list[Drop] = []
    for result in results:
        accepted.extend(result.cards)
        dropped_all.extend(result.dropped)
    accepted, duplicates = dedupe(accepted)
    dropped_all.extend(duplicates)

    study_map: dict[str, Any] | None = None
    guide_outputs: list[Path] = []
    if profile.name == "politics" and any(result.knowledge or result.skipped for result in results):
        study_map = build_study_map(results, accepted, dropped_all)
        guide_base = Path(output_dir) if output_dir is not None else (Path(output).parent if output else Path("."))
        guide_path = guide_base / f"{slugify(deck_name)}.学习地图.md"
        guide_path.parent.mkdir(parents=True, exist_ok=True)
        guide_path.write_text(
            render_study_guide(study_map, deck_name, str(cfg.get("model", ""))), encoding="utf-8"
        )
        guide_outputs.append(guide_path)

    if not accepted:
        outcome = BuildOutcome(
            profile=profile,
            cfg=dict(cfg),
            chunks=chunks,
            total=total,
            results=results,
            accepted=[],
            dropped=dropped_all,
            failures=failures,
            elapsed=time.time() - started,
            deck_name=deck_name,
            outputs=guide_outputs,
            failure_details=failure_details,
            study_map=study_map,
        )
        emit({"type": "finished", "exit_code": outcome.exit_code, "accepted": 0, "dropped": len(dropped_all)})
        return outcome

    emit({"type": "exporting", "accepted": len(accepted), "dropped": len(dropped_all)})
    outputs: list[Path] = []
    for kind, target in planned_outputs(deck_name, fmt, output, output_dir=output_dir):
        if kind == "csv":
            outputs.append(write_csv(accepted, profile, target))
        else:
            outputs.append(build_apkg(accepted, profile, deck_name, target))
    outputs.extend(guide_outputs)

    outcome = BuildOutcome(
        profile=profile,
        cfg=dict(cfg),
        chunks=chunks,
        total=total,
        results=results,
        accepted=accepted,
        dropped=dropped_all,
        failures=failures,
        elapsed=time.time() - started,
        deck_name=deck_name,
        outputs=outputs,
        failure_details=failure_details,
        study_map=study_map,
    )
    emit(
        {
            "type": "finished",
            "exit_code": outcome.exit_code,
            "accepted": len(accepted),
            "dropped": len(dropped_all),
        }
    )
    return outcome
