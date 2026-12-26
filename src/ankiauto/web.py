"""Local web GUI: standard-library HTTP server around the shared build engine.

Security model: bind to 127.0.0.1 only, require a random per-process token for
the page and every API call, never send the API key to the browser, and keep
uploaded files inside ``<cwd>/.ankiauto/web``.
"""

from __future__ import annotations

import hmac
import html
import json
import math
import os
import secrets
import shutil
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

from .config import PROVIDER_PRESETS, ConfigError, load_config, update_config_file
from .constants import KIND_LABELS
from .export import build_apkg, write_csv
from .llm import LLMError, MOCK_ENV
from .models import Card, Drop
from .parse import RICH_SUFFIXES, TEXT_SUFFIXES
from .politics_pipeline import build_study_map, render_study_guide
from .profiles import PROFILES
from .review import AuditAcceptError, apply_audit_action, audit_chunk, interpret_audit
from .runtime import RunControl
from .service import (
    BuildError, BuildOutcome, PlanOutcome, build_cards, build_cards_from_plan,
    build_plan, check_ready, planned_outputs, render_plan_markdown,
)
from .validate import reason_label
from .zotero import ZoteroClient, ZoteroError
from .version import API_VERSION, APP_VERSION

ASSETS_DIR = Path(__file__).resolve().parent / "webui"
ALLOWED_SUFFIXES = TEXT_SUFFIXES | RICH_SUFFIXES
MAX_UPLOAD_BYTES = 50 * 1024 * 1024
MAX_UPLOADS_PER_JOB = 12
MAX_JSON_BYTES = 512 * 1024
PREVIEW_SUFFIXES = {".md", ".txt", ".json"}
PREVIEW_CHUNK_LIMIT = 50
PREVIEW_HEAD_CHARS = 320
CHUNK_SIZE_MIN, CHUNK_SIZE_MAX = 200, 20000
LIMIT_MAX = 10000
DECK_MAX_CHARS = 120

_STATIC = {
    "app.js": ("text/javascript; charset=utf-8", "app.js"),
    "app.css": ("text/css; charset=utf-8", "app.css"),
    "favicon.svg": ("image/svg+xml; charset=utf-8", "favicon.svg"),
}
_SAMPLE_LABELS = {
    "stem.md": "理工示例：高斯定理",
    "politics.md": "思政示例：唯物史观",
    "lang.md": "语言示例：学术词汇",
}


class ApiError(Exception):
    def __init__(self, status: int, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


# --------------------------------------------------------------------------- #
# Jobs


def _serialize_card(card: Card) -> dict[str, Any]:
    fields = dict(card.fields) if card.fields else {}
    return {
        "kind": card.kind,
        "front": card.front or fields.get("lemma", ""),
        "back": card.back or fields.get("meaning", ""),
        "fields": fields,
        "tags": list(card.tags),
        "evidence": card.evidence,
        "source": card.source,
        "chunk": card.chunk + 1,
    }


def _serialize_drop(drop: Drop) -> dict[str, Any]:
    card = drop.card
    return {
        "kind": card.kind,
        "front": card.front or card.fields.get("lemma", "") or "(空)",
        "back": card.back or card.fields.get("meaning", ""),
        "reason": drop.reason,
        "reason_text": reason_label(drop.reason),
        "source": card.source,
        "chunk": card.chunk + 1,
        "evidence": card.evidence,
    }


def _audit_card(card: Card) -> dict[str, Any]:
    return {
        "kind": card.kind,
        "front": card.front,
        "back": card.back,
        "evidence": card.evidence,
        "tags": list(card.tags),
    }


def serialize_outcome(job_id: str, outcome: BuildOutcome) -> dict[str, Any]:
    outputs: list[dict[str, Any]] = []
    for index, path in enumerate(outcome.outputs):
        kind = path.suffix.lower().lstrip(".")
        output = {
            "index": index,
            "name": path.name,
            "kind": kind,
            "size": path.stat().st_size,
            "url": f"/api/jobs/{job_id}/files/{index}",
        }
        if path.suffix.lower() in PREVIEW_SUFFIXES:
            output["role"] = "intermediate"
            output["preview_url"] = f"/api/jobs/{job_id}/files/{index}/text"
        outputs.append(output)
    summary = {
        "profile": outcome.profile.name,
        "deck": outcome.deck_name,
        "provider": outcome.cfg.get("provider", ""),
        "model": outcome.cfg.get("model", ""),
        "mock": bool(outcome.cfg.get("mock")),
        "accepted": len(outcome.accepted),
        "dropped": len(outcome.dropped),
        "chunks_total": outcome.total,
        "chunks_ok": len(outcome.results),
        "chunks_failed": outcome.failures,
        "cached": outcome.cached_count,
        "elapsed": round(outcome.elapsed, 2),
        "exit_code": outcome.exit_code,
        "plan_points": sum(len(result.knowledge) for result in outcome.results),
    }
    return {
        "summary": summary,
        "cards": [_serialize_card(card) for card in outcome.accepted],
        "dropped": [_serialize_drop(drop) for drop in outcome.dropped],
        "outputs": outputs,
        "failures": list(outcome.failure_details),
        "study_map": outcome.study_map,
    }


def serialize_plan(job_id: str, plan: PlanOutcome) -> dict[str, Any]:
    return {
        "format": 1,
        "profile": "politics",
        "deck": plan.deck_name,
        "model": str(plan.cfg.get("model", "")),
        "elapsed": round(plan.elapsed, 2),
        "total": plan.total,
        "failures": plan.failures,
        "failure_details": list(plan.failure_details),
        "point_count": sum(len(section["points"]) for section in plan.sections),
        "sections": plan.sections,
    }


def _output_meta(job_id: str, index: int, path: Path) -> dict[str, Any]:
    kind = path.suffix.lower().lstrip(".")
    output: dict[str, Any] = {
        "index": index, "name": path.name, "kind": kind,
        "size": path.stat().st_size, "url": f"/api/jobs/{job_id}/files/{index}",
    }
    if path.suffix.lower() in PREVIEW_SUFFIXES:
        output["role"] = "intermediate"
        output["preview_url"] = f"/api/jobs/{job_id}/files/{index}/text"
    return output


def _append_intermediates(job: "Job", result: dict[str, Any], paths: list[Path]) -> None:
    for path in job.intermediate_files:
        index = len(paths)
        paths.append(path)
        result["outputs"].append(_output_meta(job.id, index, path))


class Job:
    """Thread-safe progress + result state for one build."""

    def __init__(self, job_id: str, *, profile: str, fmt: str, mock: bool, cfg: dict, deck: str | None) -> None:
        self.id = job_id
        self.profile = profile
        self.format = fmt
        self.mock = mock
        self.stage = "cards"
        self.provider = str(cfg.get("provider", ""))
        self.model = str(cfg.get("model", ""))
        self.concurrency = int(cfg.get("concurrency", 3))
        self.deck_requested = deck
        self.created = time.time()
        self.started_at: float | None = None
        self.finished_at: float | None = None
        self._lock = threading.RLock()
        self.status = "queued"
        self.phase = "queued"
        self.total = 0
        self.completed = 0
        self.failed_chunks = 0
        self.cached_chunks = 0
        self.chunks: list[dict[str, Any]] = []
        self.error: str | None = None
        self.result: dict[str, Any] | None = None
        self.file_paths: list[Path] = []
        self.outputs_meta: list[dict[str, Any]] = []
        self.failure_details: list[dict[str, Any]] = []
        self.elapsed = 0.0
        self.outcome: BuildOutcome | None = None
        self.output_dir: Path | None = None
        self.audit: dict[str, Any] = self._idle_audit()
        self.audit_refs: dict[str, dict[str, Any]] = {}
        self.control: RunControl | None = None
        self.plan: dict[str, Any] | None = None
        self.plan_outcome: PlanOutcome | None = None
        self.plan_cfg: dict[str, Any] | None = None
        self.plan_inputs: list[Path] | None = None
        self.plan_limit: int | None = None
        self.plan_no_cache = False
        self.plan_selections: list[list[str]] | None = None
        self.intermediate_files: list[Path] = []

    @staticmethod
    def _idle_audit() -> dict[str, Any]:
        return {
            "status": "idle",
            "completed": 0,
            "total": 0,
            "cards_total": 0,
            "error": None,
            "summary": None,
            "items": [],
        }

    # -- worker-thread mutations ------------------------------------------- #
    def mark_running(self) -> None:
        with self._lock:
            self.status = "running"
            self.phase = "preparing"
            self.started_at = time.time()

    def handle_event(self, event: dict[str, Any]) -> None:
        kind = event.get("type")
        with self._lock:
            if kind == "prepared":
                self.total = int(event.get("total", 0))
                if self.status != "paused":
                    self.phase = "generating"
                self.chunks = [
                    {
                        "index": row["index"],
                        "label": row["label"],
                        "chars": row["chars"],
                        "status": "pending",
                        "kept": 0,
                        "dropped": 0,
                        "points": 0,
                        "cached": False,
                        "recovered": False,
                        "error": None,
                        "duration": None,
                    }
                    for row in event.get("chunks", [])
                ]
            elif kind == "chunk_start":
                if self.status != "paused":
                    self.phase = "generating"
                row = self._row(event.get("index"))
                if row is not None:
                    row["status"] = "running"
            elif kind == "chunk_done":
                row = self._row(event.get("index"))
                if row is not None:
                    row["status"] = event.get("status", "ok")
                    row["duration"] = event.get("duration")
                    if event.get("status") == "failed":
                        row["error"] = event.get("error", "模型调用失败")
                        self.failed_chunks += 1
                        self.failure_details.append(
                            {"index": row["index"], "label": row["label"], "error": row["error"]}
                        )
                    else:
                        row["kept"] = int(event.get("kept", 0))
                        row["dropped"] = int(event.get("dropped", 0))
                        row["points"] = int(event.get("points", 0))
                        row["cached"] = bool(event.get("cached"))
                        row["recovered"] = bool(event.get("recovered"))
                        if row["cached"]:
                            self.cached_chunks += 1
                self.completed = sum(
                    1 for row in self.chunks if row.get("status") in ("ok", "failed")
                )
            elif kind == "exporting":
                if self.status != "paused":
                    self.phase = "exporting"
            elif kind == "finished":
                if self.status != "paused":
                    self.phase = "finalizing"

    def pause(self) -> bool:
        with self._lock:
            if self.status == "paused":
                return True
            if self.status != "running":
                return False
            if self.control is not None:
                self.control.pause()
            self.status = "paused"
            self.phase = "paused"
            return True

    def resume(self) -> bool:
        with self._lock:
            if self.status != "paused":
                return False
            if self.control is not None:
                self.control.resume()
            self.status = "running"
            self.phase = "generating"
            return True

    def _row(self, index: Any) -> dict[str, Any] | None:
        try:
            position = int(index) - 1
        except (TypeError, ValueError):
            return None
        if 0 <= position < len(self.chunks):
            return self.chunks[position]
        return None

    def complete(
        self,
        outcome: BuildOutcome,
        result: dict[str, Any],
        file_paths: list[Path],
        output_dir: Path | None = None,
    ) -> None:
        with self._lock:
            self.finished_at = time.time()
            self.elapsed = outcome.elapsed
            self.result = result
            self.outcome = outcome
            self.output_dir = output_dir or (file_paths[0].parent if file_paths else None)
            self.file_paths = list(file_paths)
            self.outputs_meta = result["outputs"]
            self.total = outcome.total
            self.completed = outcome.total
            self.failed_chunks = outcome.failures
            if not outcome.accepted:
                self.status = "failed"
                self.phase = "failed"
                self.error = "没有卡通过校验"
            elif outcome.failures:
                self.status = "partial"
                self.phase = "done"
            else:
                self.status = "succeeded"
                self.phase = "done"

    def fail(self, message: str) -> None:
        with self._lock:
            self.status = "failed"
            self.phase = "failed"
            self.error = message
            self.finished_at = time.time()
            if self.started_at is not None:
                self.elapsed = self.finished_at - self.started_at

    def complete_plan(self, plan: PlanOutcome, plan_doc: dict[str, Any], files: list[Path]) -> None:
        with self._lock:
            self.plan_outcome = plan
            self.plan_cfg = dict(plan.cfg)
            self.plan = plan_doc
            self.intermediate_files = list(files)
            self.file_paths = list(files)
            self.outputs_meta = [_output_meta(self.id, index, path) for index, path in enumerate(files)]
            self.started_at = time.time() - plan.elapsed
            self.finished_at = time.time()
            self.elapsed = plan.elapsed
            self.total = plan.total
            self.completed = sum(1 for row in self.chunks if row.get("status") in ("ok", "failed"))
            self.failed_chunks = plan.failures
            self.cached_chunks = sum(1 for row in self.chunks if row.get("cached"))
            self.status = "awaiting_review"
            self.phase = "plan_review"
            self.error = f"{plan.failures} 个分块的计划请求失败，请重试失败分块" if plan.failures else None

    # -- read-only snapshots ------------------------------------------------ #
    def current_elapsed(self) -> float:
        with self._lock:
            if self.finished_at is not None:
                return self.elapsed
            if self.started_at is not None:
                return time.time() - self.started_at
            return 0.0

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            return {
                "id": self.id,
                "status": self.status,
                "phase": self.phase,
                "profile": self.profile,
                "format": self.format,
                "mock": self.mock,
                "stage": self.stage,
                "provider": self.provider,
                "model": self.model,
                "concurrency": self.concurrency,
                "created": self.created,
                "elapsed": round(self.current_elapsed(), 2),
                "total": self.total,
                "completed": self.completed,
                "failed_chunks": self.failed_chunks,
                "cached_chunks": self.cached_chunks,
                "chunks": [dict(row) for row in self.chunks],
                "error": self.error,
                "result_ready": self.result is not None,
                "plan_ready": self.plan is not None and self.result is None and self.status == "awaiting_review",
                "summary": self.result["summary"] if self.result is not None else None,
                "outputs": list(self.outputs_meta),
                "audit": self.audit_snapshot_locked(),
            }

    def audit_snapshot_locked(self) -> dict[str, Any]:
        audit = self.audit
        return {
            "status": audit.get("status", "idle"),
            "completed": audit.get("completed", 0),
            "total": audit.get("total", 0),
            "cards_total": audit.get("cards_total", 0),
            "error": audit.get("error"),
            "summary": dict(audit["summary"]) if audit.get("summary") is not None else None,
            "items": [
                {
                    **item,
                    "issues": list(item.get("issues", [])),
                    "original": dict(item["original"]),
                    "suggestion": dict(item["suggestion"]) if item.get("suggestion") else None,
                }
                for item in audit.get("items", [])
            ],
        }

    def audit_snapshot(self) -> dict[str, Any]:
        with self._lock:
            return self.audit_snapshot_locked()

    def get_result(self) -> dict[str, Any] | None:
        with self._lock:
            return self.result

    def get_file(self, index: int) -> Path | None:
        with self._lock:
            if 0 <= index < len(self.file_paths):
                return self.file_paths[index]
            return None


# --------------------------------------------------------------------------- #
# HTTP server


class AnkiAutoHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False

    def __init__(
        self,
        address: tuple[str, int],
        *,
        root: Path | None = None,
        token: str | None = None,
        quiet: bool = False,
        zotero_url: str | None = None,
    ) -> None:
        self.root = Path(root or Path.cwd()).resolve()
        self.token = token or secrets.token_urlsafe(24)
        self.quiet = quiet
        self.zotero = ZoteroClient(zotero_url)
        # Each server run gets its own directory so a second instance (on the
        # next free port) never deletes another running instance's outputs.
        self.web_root = self.root / ".ankiauto" / "web" / secrets.token_hex(6)
        self.uploads_dir = self.web_root / "uploads"
        self.jobs_dir = self.web_root / "jobs"
        self._state_lock = threading.RLock()
        self.uploads: dict[str, dict[str, Any]] = {}
        self.jobs: dict[str, Job] = {}
        self.samples: dict[str, str] = {}
        package_samples = Path(__file__).resolve().parent / "samples"
        samples_dir = package_samples if package_samples.is_dir() else Path(__file__).resolve().parent.parent.parent / "samples"
        for name in ("stem.md", "politics.md", "lang.md"):
            path = samples_dir / name
            if path.exists():
                try:
                    self.samples[name] = path.read_text(encoding="utf-8")
                except OSError:
                    pass
        super().__init__(address, _Handler)
        try:
            self.uploads_dir.mkdir(parents=True, exist_ok=True)
            self.jobs_dir.mkdir(parents=True, exist_ok=True)
        except Exception:
            self.server_close()
            raise

    def load_cfg(self) -> dict:
        return load_config({}, project_dir=self.root)

    def start_job(
        self,
        *,
        profile: str,
        fmt: str,
        cfg: dict,
        deck: str | None,
        limit: int | None,
        no_cache: bool,
        inputs: list[Path],
    ) -> Job:
        job_id = secrets.token_hex(8)
        output_dir = self.jobs_dir / job_id / "output"
        output_dir.mkdir(parents=True, exist_ok=True)
        job = Job(job_id, profile=profile, fmt=fmt, mock=bool(cfg.get("mock")), cfg=cfg, deck=deck)
        control = RunControl()
        job.control = control
        run_cfg = {**cfg, "_control": control}
        with self._state_lock:
            self.jobs[job_id] = job
        thread = threading.Thread(
            target=self._run_job,
            args=(job, inputs, run_cfg, deck, fmt, limit, no_cache, output_dir),
            name=f"ankiauto-job-{job_id}",
            daemon=True,
        )
        thread.start()
        return job

    def _run_job(
        self,
        job: Job,
        inputs: list[Path],
        cfg: dict,
        deck: str | None,
        fmt: str,
        limit: int | None,
        no_cache: bool,
        output_dir: Path,
    ) -> None:
        job.mark_running()
        try:
            outcome = build_cards(
                inputs,
                job.profile,
                cfg,
                deck=deck,
                fmt=fmt,
                limit=limit,
                no_cache=no_cache,
                cache_root=self.root,
                output_dir=output_dir,
                notify=job.handle_event,
            )
            result = serialize_outcome(job.id, outcome)
            job.complete(outcome, result, outcome.outputs, output_dir)
        except BuildError as exc:
            job.fail(str(exc))
        except Exception as exc:  # noqa: BLE001 - surface unexpected failures in the UI
            if not self.quiet:
                traceback.print_exc()
            job.fail(f"内部错误：{type(exc).__name__}: {exc}")

    def start_plan_job(
        self, *, profile: str, fmt: str, cfg: dict, deck: str | None,
        limit: int | None, no_cache: bool, inputs: list[Path],
    ) -> Job:
        job_id = secrets.token_hex(8)
        output_dir = self.jobs_dir / job_id / "output"
        output_dir.mkdir(parents=True, exist_ok=True)
        job = Job(job_id, profile=profile, fmt=fmt, mock=False, cfg=cfg, deck=deck)
        job.stage = "plan"
        job.output_dir = output_dir
        job.plan_inputs = list(inputs)
        job.plan_limit = limit
        job.plan_no_cache = no_cache
        control = RunControl()
        job.control = control
        run_cfg = {**cfg, "_control": control}
        with self._state_lock:
            self.jobs[job_id] = job
        thread = threading.Thread(
            target=self._run_plan_job, args=(job, inputs, run_cfg, limit, no_cache),
            name=f"ankiauto-plan-{job_id}", daemon=True,
        )
        thread.start()
        return job

    def _run_plan_job(self, job: Job, inputs: list[Path], cfg: dict, limit: int | None, no_cache: bool) -> None:
        job.mark_running()
        try:
            plan = build_plan(
                inputs, cfg, deck=job.deck_requested, limit=limit, no_cache=no_cache,
                cache_root=self.root, output_dir=job.output_dir, notify=job.handle_event,
            )
            plan.cfg["_no_cache"] = no_cache
            plan_doc = serialize_plan(job.id, plan)
            md_path = job.output_dir / "知识计划.md"
            json_path = job.output_dir / "知识计划.json"
            md_path.write_text(render_plan_markdown(plan), encoding="utf-8")
            json_path.write_text(json.dumps(plan_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            job.complete_plan(plan, plan_doc, [md_path, json_path])
        except BuildError as exc:
            job.fail(str(exc))
        except Exception as exc:  # noqa: BLE001
            if not self.quiet:
                traceback.print_exc()
            job.fail(f"中间计划生成失败：{type(exc).__name__}: {exc}")

    def start_cards_from_plan(self, job: Job, selections: list[list[str]]) -> bool:
        with job._lock:
            if job.plan_outcome is None:
                return False
            if job.status == "awaiting_review" and job.plan is not None:
                if job.plan.get("failures"):
                    return False
                job.plan_selections = [list(group) for group in selections]
            elif job.status in ("partial", "failed") and job.plan_selections is not None:
                selections = [list(group) for group in job.plan_selections]
            else:
                return False
            job.status = "running"
            job.phase = "generating"
            job.stage = "cards"
            job.error = None
            job.result = None
            job.started_at = time.time()
            job.finished_at = None
            job.elapsed = 0.0
            job.failed_chunks = 0
            job.cached_chunks = 0
            job.failure_details = []
            control = RunControl()
            job.control = control
            if job.plan_outcome is not None:
                job.plan_outcome.cfg["_control"] = control
            if job.plan_cfg is not None:
                job.plan_cfg["_control"] = control
        thread = threading.Thread(
            target=self._run_cards_from_plan, args=(job, selections),
            name=f"ankiauto-plan-cards-{job.id}", daemon=True,
        )
        thread.start()
        return True

    def retry_plan_job(self, job: Job) -> bool:
        with job._lock:
            if job.stage != "plan":
                return False
            if job.plan_inputs is None:
                return False
            if job.status == "awaiting_review":
                if job.plan_outcome is None or job.plan_outcome.failures == 0:
                    return False
            elif job.status != "failed":
                return False
            job.status = "running"
            job.phase = "preparing"
            job.result = None
            job.error = None
            job.finished_at = None
            job.elapsed = 0.0
            job.failed_chunks = 0
            job.cached_chunks = 0
            job.failure_details = []
            control = RunControl()
            job.control = control
            retry_cfg = {**(job.plan_cfg or {}), "_control": control}
            args = (list(job.plan_inputs), retry_cfg, job.plan_limit, job.plan_no_cache)
        thread = threading.Thread(
            target=self._run_plan_job, args=(job, *args),
            name=f"ankiauto-plan-retry-{job.id}", daemon=True,
        )
        thread.start()
        return True

    def _run_cards_from_plan(self, job: Job, selections: list[list[str]]) -> None:
        try:
            plan = job.plan_outcome
            assert plan is not None
            cfg = dict(job.plan_cfg or plan.cfg)
            outcome = build_cards_from_plan(
                plan, selections, fmt=job.format, deck=plan.deck_name,
                no_cache=bool(job.plan_cfg and job.plan_cfg.get("_no_cache")),
                cache_root=self.root, output_dir=job.output_dir, notify=job.handle_event,
            )
            result = serialize_outcome(job.id, outcome)
            outputs = list(outcome.outputs)
            _append_intermediates(job, result, outputs)
            job.complete(outcome, result, outputs, job.output_dir)
        except BuildError as exc:
            job.fail(str(exc))
        except Exception as exc:  # noqa: BLE001
            if not self.quiet:
                traceback.print_exc()
            job.fail(f"按计划制卡失败：{type(exc).__name__}: {exc}")

    def start_audit(self, job: Job) -> None:
        thread = threading.Thread(
            target=self._run_audit,
            args=(job,),
            name=f"ankiauto-audit-{job.id}",
            daemon=True,
        )
        thread.start()

    def _run_audit(self, job: Job) -> None:
        try:
            self._run_audit_inner(job)
        except Exception as exc:  # noqa: BLE001 - keep the API pollable even on internal errors
            if not self.quiet:
                traceback.print_exc()
            with job._lock:
                job.audit["status"] = "failed"
                job.audit["error"] = f"二次校验内部错误：{type(exc).__name__}: {exc}"

    def _run_audit_inner(self, job: Job) -> None:
        with job._lock:
            outcome = job.outcome
            if outcome is None or job.result is None:
                job.audit["status"] = "failed"
                job.audit["error"] = "任务结果不可用，无法二次校验"
                return
            profile = outcome.profile
            cfg = dict(outcome.cfg)
            chunks_by_key = {(chunk.source, chunk.index): chunk for chunk in outcome.chunks}
            refs: dict[str, dict[str, Any]] = {}
            grouped: dict[tuple[str, int], list[dict[str, Any]]] = {}
            immediate: list[dict[str, Any]] = []
            total_cards = 0
            for index, card in enumerate(outcome.accepted):
                item_id = f"a{index}"
                chunk = chunks_by_key.get((card.source, card.chunk))
                refs[item_id] = {
                    "origin": "accepted",
                    "index": index,
                    "card": card,
                    "drop": None,
                    "chunk": chunk,
                }
                total_cards += 1
                if chunk is None:
                    immediate.append(
                        {
                            "id": item_id,
                            "origin": "accepted",
                            "original": _audit_card(card),
                            "reason": None,
                            "issues": ["找不到卡片对应的原文分块"],
                            "status": "unresolved",
                            "suggestion": None,
                        }
                    )
                else:
                    grouped.setdefault((card.source, card.chunk), []).append(
                        {"id": item_id, "origin": "accepted", "card": card, "reason": None}
                    )
            for index, drop in enumerate(outcome.dropped):
                if drop.reason == "duplicate card":
                    continue
                card = drop.card
                item_id = f"d{index}"
                chunk = chunks_by_key.get((card.source, card.chunk))
                refs[item_id] = {
                    "origin": "dropped",
                    "index": index,
                    "card": card,
                    "drop": drop,
                    "chunk": chunk,
                }
                total_cards += 1
                if chunk is None:
                    immediate.append(
                        {
                            "id": item_id,
                            "origin": "dropped",
                            "original": _audit_card(card),
                            "reason": drop.reason,
                            "issues": ["找不到卡片对应的原文分块"],
                            "status": "unresolved",
                            "suggestion": None,
                        }
                    )
                else:
                    grouped.setdefault((card.source, card.chunk), []).append(
                        {"id": item_id, "origin": "dropped", "card": card, "reason": drop.reason}
                    )
            job.audit_refs = refs
            confirmed = 0
            suggested = 0
            unresolved = len(immediate)
            failed_groups = 0
            last_error: str | None = None
            job.audit = {
                "status": "running",
                "completed": 0,
                "total": len(grouped),
                "cards_total": total_cards,
                "error": None,
                "summary": {
                    "checked": len(immediate),
                    "confirmed": 0,
                    "suggested": 0,
                    "filtered": 0,
                    "unresolved": unresolved,
                    "applied": 0,
                    "failed_groups": 0,
                },
                "items": immediate,
            }

        for position, items in enumerate(grouped.values(), start=1):
            first = items[0]["card"]
            chunk = chunks_by_key[(first.source, first.chunk)]
            failed = False
            try:
                raw = audit_chunk(cfg, profile, chunk.text, items)
                interpreted = interpret_audit(raw, items, profile, chunk)
            except Exception as exc:  # noqa: BLE001 - one weak/second-pass call must not lose the rest
                failed = True
                detail = str(exc) if isinstance(exc, LLMError) else f"{type(exc).__name__}: {exc}"
                last_error = detail
                raw_error = [
                    {"id": item["id"], "verdict": "unresolved", "issues": [f"二次校验调用失败：{detail}"]}
                    for item in items
                ]
                interpreted = interpret_audit(raw_error, items, profile, chunk)
            confirmed += int(interpreted["confirmed"])
            suggested += sum(
                1 for item in interpreted["items"] if item["status"] in ("suggested", "drop_suggested")
            )
            unresolved += int(interpreted["unresolved"])
            if failed:
                failed_groups += 1
            with job._lock:
                job.audit["items"].extend(interpreted["items"])
                job.audit["completed"] = position
                summary = job.audit["summary"]
                summary["confirmed"] = confirmed
                summary["failed_groups"] = failed_groups
                self._refresh_audit_items_locked(job, confirmed)

        with job._lock:
            if job.audit.get("status") == "running":
                job.audit["status"] = "done"
                if failed_groups:
                    job.audit["error"] = f"{failed_groups} 个分块的二次校验调用失败：{last_error}"
            self._refresh_audit_items_locked(job, confirmed)

    def _refresh_audit_items_locked(self, job: Job, confirmed: int | None = None) -> None:
        """Hide suggestions that cannot currently pass the acceptance gate.

        ``filtered`` entries stay in the audit record for transparency, but
        are not actionable and are omitted from the workbench list. A later
        deck change can make a preserved candidate actionable again.
        """
        outcome = job.outcome
        summary = job.audit.get("summary")
        if outcome is None or not isinstance(summary, dict):
            return
        if confirmed is not None:
            summary["confirmed"] = confirmed
        for item in job.audit.get("items", []):
            status = item.get("status")
            if status == "accepted":
                continue
            if status == "unresolved":
                item["status"] = "filtered"
                item["filter_reason"] = "没有可安全采纳的调整建议"
                continue
            if status == "filtered":
                candidate = item.get("_review_status")
                if candidate not in ("suggested", "drop_suggested"):
                    continue
            elif status in ("suggested", "drop_suggested"):
                candidate = status
                item["_review_status"] = candidate
            else:
                continue
            trial = {**item, "status": candidate}
            try:
                apply_audit_action(
                    trial, job.audit_refs.get(item.get("id")), outcome.profile,
                    outcome.accepted, outcome.dropped,
                )
                item["status"] = candidate
                item.pop("filter_reason", None)
            except AuditAcceptError as exc:
                item["status"] = "filtered"
                item["filter_reason"] = str(exc)
        actionable = sum(1 for item in job.audit.get("items", []) if item.get("status") in ("suggested", "drop_suggested"))
        filtered = sum(1 for item in job.audit.get("items", []) if item.get("status") == "filtered")
        applied = sum(1 for item in job.audit.get("items", []) if item.get("status") == "accepted")
        summary["confirmed"] = int(summary.get("confirmed") or 0)
        summary["suggested"] = actionable
        summary["filtered"] = filtered
        summary["unresolved"] = 0
        summary["applied"] = applied
        summary["checked"] = summary["confirmed"] + actionable + filtered + applied

    def cleanup(self) -> None:
        self.cancel_jobs()
        shutil.rmtree(self.web_root, ignore_errors=True)
        try:
            self.web_root.parent.rmdir()
        except OSError:
            pass

    def cancel_jobs(self) -> None:
        """Release paused build workers when the local server is shutting down."""
        with self._state_lock:
            jobs = list(self.jobs.values())
        for job in jobs:
            if job.control is not None:
                job.control.cancel()

    def handle_error(self, request, client_address) -> None:  # noqa: ANN001 - stdlib hook
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionResetError, ConnectionAbortedError, BrokenPipeError, TimeoutError)):
            return
        if not self.quiet:
            super().handle_error(request, client_address)


class _Handler(BaseHTTPRequestHandler):
    server: AnkiAutoHTTPServer
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt: str, *args: Any) -> None:  # noqa: A003 - stdlib hook name
        if not self.server.quiet and getattr(self.server, "verbose", False):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # -- response helpers --------------------------------------------------- #
    def _security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")

    def _send_bytes(
        self,
        status: int,
        body: bytes,
        content_type: str,
        *,
        cache_control: str = "no-store",
        extra: dict[str, str] | None = None,
    ) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", cache_control)
        self._security_headers()
        for key, value in (extra or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if body and self.command != "HEAD":
            self.wfile.write(body)

    def _send_json(self, status: int, payload: Any) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status, body, "application/json; charset=utf-8")

    def _send_text(self, status: int, text: str) -> None:
        self._send_bytes(status, text.encode("utf-8"), "text/plain; charset=utf-8")

    def _send_index(self) -> None:
        template = (ASSETS_DIR / "index.html").read_text(encoding="utf-8")
        page = template.replace("__ANKIAUTO_TOKEN__", html.escape(self.server.token, quote=True))
        page = page.replace("__ANKIAUTO_VERSION__", html.escape(APP_VERSION, quote=True))
        page = page.replace("__ANKIAUTO_API_VERSION__", html.escape(str(API_VERSION), quote=True))
        csp = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; script-src 'self'; "
            "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'; form-action 'self'"
        )
        self._send_bytes(200, page.encode("utf-8"), "text/html; charset=utf-8", extra={"Content-Security-Policy": csp})

    def _send_login(self, status: int = 200, error: str = "") -> None:
        notice = (
            f'<p class="error" role="alert">{html.escape(error)}</p>'
            if error
            else '<p class="hint">为避免令牌留在浏览器历史里，本次自动打开的是无令牌地址。请从启动终端复制完整链接里的 token 填入下方，或直接打开终端显示的完整链接。</p>'
        )
        page = (
            '<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">'
            '<meta name="viewport" content="width=device-width,initial-scale=1">'
            '<title>AnkiAuto · 本地访问验证</title>'
            '<style>body{font-family:system-ui,"Microsoft YaHei",sans-serif;background:#f8fafc;color:#0f172a;margin:0;padding:10vh 18px}'
            'main{max-width:480px;margin:auto;background:#fff;border:1px solid #dbe4ef;border-radius:18px;padding:26px;box-shadow:0 20px 50px -30px #64748b}'
            'h1{font-size:21px;margin:0 0 10px}p{font-size:13px;line-height:1.75;color:#475569}'
            '.error{color:#b91c1c;background:#fef2f2;border:1px solid #fecaca;border-radius:10px;padding:9px 11px}'
            'label{display:block;font-size:13px;font-weight:700;margin:18px 0 7px}'
            'input{box-sizing:border-box;width:100%;height:42px;border:1px solid #94a3b8;border-radius:10px;padding:0 11px;font:inherit}'
            'button{margin-top:14px;width:100%;height:42px;border:0;border-radius:10px;background:#2563eb;color:#fff;font:inherit;font-weight:700;cursor:pointer}'
            'code{font-family:Consolas,monospace;font-size:12px;background:#f1f5f9;padding:1px 5px;border-radius:5px}</style></head>'
            '<body><main><h1>AnkiAuto 本地工作台</h1><p>本次服务仅监听本机回环地址。请输入启动终端里完整链接中 <code>token=</code> 后的随机访问令牌。</p>'
            f'{notice}<form method="post" action="/auth" autocomplete="off">'
            '<label for="token">本次会话访问令牌</label>'
            '<input id="token" name="token" type="password" autocomplete="off" required autofocus spellcheck="false">'
            '<button type="submit">进入本地工作台</button></form></main></body></html>'
        )
        csp = (
            "default-src 'none'; style-src 'unsafe-inline'; form-action 'self'; "
            "base-uri 'none'; frame-ancestors 'none'"
        )
        self._send_bytes(
            status,
            page.encode("utf-8"),
            "text/html; charset=utf-8",
            extra={"Content-Security-Policy": csp},
        )

    def _session_cookie_ok(self) -> bool:
        raw = self.headers.get("Cookie") or ""
        if not raw:
            return False
        from http.cookies import CookieError, SimpleCookie

        jar = SimpleCookie()
        try:
            jar.load(raw)
        except CookieError:
            return False
        morsel = jar.get("ankiauto_session")
        return bool(morsel is not None and hmac.compare_digest(morsel.value, self.server.token))

    def _handle_login(self) -> None:
        raw = self._read_body(4096)
        try:
            values = urllib.parse.parse_qs(raw.decode("utf-8"), keep_blank_values=True)
            token = (values.get("token") or [""])[0]
        except (UnicodeDecodeError, ValueError):
            token = ""
        if not token or not hmac.compare_digest(token, self.server.token):
            self._send_login(403, "访问令牌不正确，请从本次启动终端显示的链接中重新复制。")
            return
        cookie = f"ankiauto_session={self.server.token}; HttpOnly; SameSite=Strict; Path=/"
        self._send_bytes(
            303,
            b"",
            "text/plain; charset=utf-8",
            extra={"Location": "/", "Set-Cookie": cookie},
        )

    # -- auth / routing ----------------------------------------------------- #
    def _host_ok(self) -> bool:
        host = (self.headers.get("Host") or "").strip().lower()
        port = self.server.server_port
        allowed = {f"127.0.0.1:{port}", f"localhost:{port}"}
        if port == 80:
            allowed.update({"127.0.0.1", "localhost"})
        return host in allowed

    def _authorized(self) -> bool:
        presented = self.headers.get("X-AnkiAuto-Token") or ""
        return hmac.compare_digest(presented, self.server.token)

    def _require_api_auth(self) -> None:
        if not self._authorized():
            raise ApiError(401, "未授权：请通过启动时终端里带 token 的链接打开页面")

    def _handle_unexpected(self, exc: Exception) -> None:
        if not self.server.quiet:
            traceback.print_exc()
        try:
            self._send_json(500, {"error": f"服务器内部错误：{type(exc).__name__}: {exc}"})
        except Exception:  # noqa: BLE001 - connection may already be closed
            pass

    def do_GET(self) -> None:  # noqa: N802 - stdlib hook name
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        try:
            if not self._host_ok():
                if path.startswith("/api/"):
                    raise ApiError(403, "只允许通过本机地址访问")
                self._send_text(403, "只允许通过 127.0.0.1 或 localhost 访问。")
                return
            if path in ("/", "/index.html"):
                token = urllib.parse.parse_qs(parsed.query).get("token", [""])[0]
                if token:
                    if not hmac.compare_digest(token, self.server.token):
                        self._send_login(403, "访问令牌不正确，请从本次启动终端显示的链接中重新复制。")
                        return
                    self._send_index()
                    return
                if self._session_cookie_ok():
                    self._send_index()
                else:
                    self._send_login()
                return
            if path.startswith("/static/"):
                name = path[len("/static/") :]
                self._serve_asset(name)
                return
            if path == "/favicon.ico":
                self._serve_asset("favicon.svg")
                return
            if path.startswith("/api/"):
                self._require_api_auth()
                self._route_api_get(path, urllib.parse.parse_qs(parsed.query))
                return
            self._send_text(404, "Not found")
        except ConfigError as exc:
            self._safe_json(400, {"error": str(exc)})
        except ApiError as exc:
            self._safe_json(exc.status, {"error": exc.message})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as exc:  # noqa: BLE001
            self._handle_unexpected(exc)

    def do_POST(self) -> None:  # noqa: N802 - stdlib hook name
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path
        try:
            if not self._host_ok():
                raise ApiError(403, "只允许通过本机地址访问")
            if path == "/auth":
                self._handle_login()
                return
            if not path.startswith("/api/"):
                raise ApiError(404, "Not found")
            self._require_api_auth()
            if path == "/api/uploads":
                self._handle_upload(parsed)
            elif path == "/api/preview":
                self._handle_preview()
            elif path == "/api/jobs":
                self._handle_create_job()
            elif path == "/api/config":
                self._handle_update_config()
            elif path == "/api/zotero/import":
                self._handle_zotero_import()
            else:
                parts = [part for part in path.strip("/").split("/") if part]
                if len(parts) >= 3 and parts[0] == "api" and parts[1] == "jobs":
                    job = self.server.jobs.get(parts[2])
                    if job is None:
                        raise ApiError(404, "任务不存在（服务重启后旧任务会失效）")
                    if len(parts) == 4 and parts[3] == "audit":
                        self._handle_audit_start(job)
                    elif len(parts) == 4 and parts[3] == "retry":
                        self._handle_retry_job(job)
                    elif len(parts) == 5 and parts[3] == "plan" and parts[4] == "approve":
                        self._handle_plan_approve(job)
                    elif len(parts) == 4 and parts[3] == "pause":
                        self._handle_job_pause(job)
                    elif len(parts) == 4 and parts[3] == "resume":
                        self._handle_job_resume(job)
                    elif len(parts) == 5 and parts[3] == "audit" and parts[4] == "accept-all":
                        self._handle_audit_accept_all(job)
                    elif (
                        len(parts) == 6
                        and parts[3] == "audit"
                        and parts[5] == "accept"
                    ):
                        self._handle_audit_accept(job, urllib.parse.unquote(parts[4]))
                    else:
                        raise ApiError(404, "未知的 API 路径")
                else:
                    raise ApiError(404, "未知的 API 路径")
        except ConfigError as exc:
            self._safe_json(400, {"error": str(exc)})
        except ApiError as exc:
            self._safe_json(exc.status, {"error": exc.message})
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass
        except Exception as exc:  # noqa: BLE001
            self._handle_unexpected(exc)

    def _safe_json(self, status: int, payload: Any) -> None:
        try:
            self._send_json(status, payload)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def _serve_asset(self, name: str) -> None:
        entry = _STATIC.get(name)
        if entry is None:
            self._send_text(404, "Not found")
            return
        content_type, filename = entry
        path = ASSETS_DIR / filename
        if not path.is_file():
            self._send_text(404, "Not found")
            return
        self._send_bytes(200, path.read_bytes(), content_type, cache_control="no-cache")

    # -- GET API ------------------------------------------------------------ #
    def _route_api_get(self, path: str, query: dict[str, list[str]]) -> None:
        if path == "/api/health":
            self._send_json(
                200,
                {
                    "ok": True,
                    "version": APP_VERSION,
                    "api_version": API_VERSION,
                },
            )
            return
        if path == "/api/config":
            self._send_json(200, self._public_config())
            return
        if path == "/api/zotero/status":
            self._send_json(200, self.server.zotero.status())
            return
        if path == "/api/zotero/items":
            self._handle_zotero_items(query)
            return
        parts = [part for part in path.strip("/").split("/") if part]
        if len(parts) >= 3 and parts[0] == "api" and parts[1] == "jobs":
            job = self.server.jobs.get(parts[2])
            if job is None:
                raise ApiError(404, "任务不存在（服务重启后旧任务会失效）")
            if len(parts) == 3:
                self._send_json(200, job.snapshot())
                return
            if len(parts) == 4 and parts[3] == "result":
                result = job.get_result()
                if result is None:
                    snap = job.snapshot()
                    if snap["status"] == "failed":
                        raise ApiError(409, snap.get("error") or "任务失败，没有结果")
                    raise ApiError(409, "任务尚未完成")
                self._send_json(200, result)
                return
            if len(parts) == 4 and parts[3] == "plan":
                if job.plan is None:
                    raise ApiError(404, "该任务没有待审核的中间计划")
                self._send_json(200, {"plan": job.plan, "files": list(job.outputs_meta)})
                return
            if len(parts) == 5 and parts[3] == "files":
                try:
                    index = int(parts[4])
                except ValueError as exc:
                    raise ApiError(404, "文件不存在") from exc
                file_path = job.get_file(index)
                if file_path is None or not file_path.is_file():
                    raise ApiError(404, "文件不存在或尚未生成")
                self._send_download(file_path)
                return
            if len(parts) == 6 and parts[3] == "files" and parts[5] == "text":
                try:
                    index = int(parts[4])
                except ValueError as exc:
                    raise ApiError(404, "文件不存在") from exc
                file_path = job.get_file(index)
                if file_path is None or not file_path.is_file():
                    raise ApiError(404, "文件不存在或尚未生成")
                if file_path.suffix.lower() not in PREVIEW_SUFFIXES:
                    raise ApiError(415, "该文件不是可在页面预览的文本")
                size = file_path.stat().st_size
                if size > MAX_JSON_BYTES:
                    raise ApiError(413, "中间文件过大，请直接下载查看")
                try:
                    content = file_path.read_text(encoding="utf-8-sig")
                except (OSError, UnicodeDecodeError) as exc:
                    raise ApiError(500, "无法读取中间文件") from exc
                self._send_json(
                    200,
                    {
                        "name": file_path.name,
                        "kind": file_path.suffix.lower().lstrip("."),
                        "size": size,
                        "role": "intermediate",
                        "content": content,
                    },
                )
                return
        if len(parts) == 3 and parts[0] == "api" and parts[1] == "samples":
            name = parts[2]
            content = self.server.samples.get(name)
            if content is None:
                raise ApiError(404, "示例不存在")
            self._send_json(200, {"name": name, "profile": Path(name).stem, "content": content})
            return
        raise ApiError(404, "未知的 API 路径")

    def _public_config(self) -> dict[str, Any]:
        cfg = self.server.load_cfg()
        provider = str(cfg.get("provider") or "")
        preset = PROVIDER_PRESETS.get(provider, {})
        has_key = bool(cfg.get("api_key"))
        key_env = preset.get("key_env", "ANKIAUTO_API_KEY")
        warning = None
        try:
            check_ready(cfg)
        except BuildError as exc:
            warning = str(exc)
        return {
            "version": APP_VERSION,
            "api_version": API_VERSION,
            "provider": provider,
            "model": cfg.get("model", ""),
            "base_url": cfg.get("base_url", ""),
            "chunk_size": int(cfg.get("chunk_size", 3000)),
            "temperature": float(cfg.get("temperature", 0.2)),
            "timeout": int(cfg.get("timeout", 180)),
            "max_retries": int(cfg.get("max_retries", 3)),
            "concurrency": int(cfg.get("concurrency", 3)),
            "concurrency_min": 1,
            "concurrency_max": 8,
            "has_key": has_key,
            "key_env": key_env,
            "key_optional": provider == "ollama",
            "live_ready": warning is None,
            "warning": warning,
            "max_upload_bytes": MAX_UPLOAD_BYTES,
            "max_uploads": MAX_UPLOADS_PER_JOB,
            "allowed_suffixes": sorted(ALLOWED_SUFFIXES),
            "config_file": "ankiauto.toml",
            "config_warnings": list(cfg.get("config_warnings") or []),
            "kind_labels": dict(KIND_LABELS),
            "providers": [
                {
                    "id": provider_id,
                    "base_url": preset.get("base_url", ""),
                    "model": preset.get("model", ""),
                    "key_env": preset.get("key_env", "ANKIAUTO_API_KEY"),
                    "key_optional": provider_id == "ollama",
                }
                for provider_id, preset in PROVIDER_PRESETS.items()
            ],
            "chunk_size_min": CHUNK_SIZE_MIN,
            "chunk_size_max": CHUNK_SIZE_MAX,
            "profiles": [
                {
                    "id": profile.name,
                    "title": profile.title,
                    "kinds": list(profile.kinds),
                    "deck_suffix": profile.deck_suffix or profile.name,
                }
                for profile in PROFILES.values()
            ],
            "samples": [{"name": name, "label": _SAMPLE_LABELS.get(name, name)} for name in self.server.samples],
        }

    def _send_download(self, path: Path) -> None:
        size = path.stat().st_size
        suffix = path.suffix.lower()
        content_type = "text/csv; charset=utf-8" if suffix == ".csv" else "application/octet-stream"
        quoted = urllib.parse.quote(path.name)
        fallback = "ankiauto-download" + suffix
        disposition = f'attachment; filename="{fallback}"; filename*=UTF-8\'\'{quoted}'
        self.send_response(200)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("Content-Disposition", disposition)
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        self.end_headers()
        with path.open("rb") as fh:
            while True:
                block = fh.read(64 * 1024)
                if not block:
                    break
                self.wfile.write(block)

    # -- POST API ----------------------------------------------------------- #
    def _read_body(self, limit: int) -> bytes:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise ApiError(411, "缺少 Content-Length")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ApiError(400, "Content-Length 无效") from exc
        if length < 0 or length > limit:
            self.close_connection = True
            if limit >= 1024 * 1024:
                shown = f"{limit / (1024 * 1024):g} MB"
            elif limit >= 1024:
                shown = f"{limit / 1024:g} KB"
            else:
                shown = f"{limit} 字节"
            raise ApiError(413, f"请求体超过上限（{shown}）")
        return self.rfile.read(length)

    def _read_json(self) -> dict[str, Any]:
        raw = self._read_body(MAX_JSON_BYTES)
        try:
            data = json.loads(raw.decode("utf-8")) if raw else {}
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ApiError(400, "请求体不是合法的 JSON") from exc
        if not isinstance(data, dict):
            raise ApiError(400, "请求体必须是 JSON 对象")
        return data

    def _clean_filename(self, raw: str) -> str:
        name = raw.replace("\\", "/").split("/")[-1]
        name = "".join(ch for ch in name if ord(ch) >= 32 and ch not in '<>:"|?*')
        name = name.strip().rstrip(".")
        if not name or name in (".", ".."):
            raise ApiError(400, "文件名无效")
        suffix = Path(name).suffix.lower()
        if suffix not in ALLOWED_SUFFIXES:
            raise ApiError(400, f"不支持的文件类型：{suffix or '（无扩展名）'}")
        stem = Path(name).stem
        if len(name) > 140:
            name = stem[: 140 - len(suffix)] + suffix
        # Windows reserved device names cannot be used as regular file names.
        reserved = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
        if Path(name).stem.upper() in reserved:
            name = "_" + name
        return name

    def _handle_upload(self, parsed: urllib.parse.SplitResult) -> None:
        query = urllib.parse.parse_qs(parsed.query)
        filename = query.get("filename", [""])[0]
        name = self._clean_filename(filename)
        suffix = Path(name).suffix.lower()
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            raise ApiError(411, "缺少 Content-Length")
        try:
            length = int(raw_length)
        except ValueError as exc:
            raise ApiError(400, "Content-Length 无效") from exc
        if length <= 0:
            raise ApiError(400, "文件为空")
        if length > MAX_UPLOAD_BYTES:
            self.close_connection = True
            raise ApiError(413, f"文件超过 {MAX_UPLOAD_BYTES // (1024 * 1024)} MB 上限")
        upload_id = secrets.token_hex(8)
        folder = self.server.uploads_dir / upload_id
        folder.mkdir(parents=True, exist_ok=False)
        dest = folder / name
        remaining = length
        try:
            with dest.open("wb") as fh:
                while remaining > 0:
                    block = self.rfile.read(min(64 * 1024, remaining))
                    if not block:
                        raise ApiError(400, "上传中断，文件不完整")
                    fh.write(block)
                    remaining -= len(block)
        except Exception:
            shutil.rmtree(folder, ignore_errors=True)
            raise
        meta = {
            "id": upload_id,
            "name": name,
            "path": dest,
            "size": length,
            "suffix": suffix,
            "created": time.time(),
        }
        with self.server._state_lock:
            self.server.uploads[upload_id] = meta
        self._safe_json(201, {"id": upload_id, "name": name, "size": length})

    def _resolve_uploads(self, data: dict[str, Any]) -> list[dict[str, Any]]:
        ids = data.get("upload_ids")
        if not isinstance(ids, list) or not ids:
            raise ApiError(400, "请先上传至少一个文件")
        if len(ids) > MAX_UPLOADS_PER_JOB:
            raise ApiError(400, f"一次最多处理 {MAX_UPLOADS_PER_JOB} 个文件")
        metas: list[dict[str, Any]] = []
        for upload_id in ids:
            if not isinstance(upload_id, str) or not upload_id:
                raise ApiError(400, "文件标识无效")
            with self.server._state_lock:
                meta = self.server.uploads.get(upload_id)
            if meta is None or not Path(meta["path"]).is_file():
                raise ApiError(400, "上传的文件已失效，请重新上传")
            metas.append(meta)
        return metas

    def _parse_profile(self, raw: Any) -> str:
        if not isinstance(raw, str) or raw not in PROFILES:
            raise ApiError(400, "请选择有效的科目（stem / politics / lang）")
        return raw

    def _parse_chunk_size(self, raw: Any, default: int) -> int:
        if raw is None or raw == "":
            value = int(default)
        else:
            if isinstance(raw, bool):
                raise ApiError(400, "分块大小必须是整数")
            try:
                value = int(raw)
            except (TypeError, ValueError) as exc:
                raise ApiError(400, "分块大小必须是整数") from exc
            if isinstance(raw, float) and not raw.is_integer():
                raise ApiError(400, "分块大小必须是整数")
        if value < CHUNK_SIZE_MIN or value > CHUNK_SIZE_MAX:
            raise ApiError(400, f"分块大小需在 {CHUNK_SIZE_MIN}–{CHUNK_SIZE_MAX} 之间")
        return value

    def _parse_limit(self, raw: Any) -> int | None:
        if raw is None or raw == "":
            return None
        if isinstance(raw, bool):
            raise ApiError(400, "最多处理块数必须是正整数")
        try:
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise ApiError(400, "最多处理块数必须是正整数") from exc
        if isinstance(raw, float) and not raw.is_integer():
            raise ApiError(400, "最多处理块数必须是正整数")
        if value < 1 or value > LIMIT_MAX:
            raise ApiError(400, f"最多处理块数需在 1–{LIMIT_MAX} 之间")
        return value


    def _handle_preview(self) -> None:
        data = self._read_json()
        metas = self._resolve_uploads(data)
        profile = self._parse_profile(data.get("profile"))
        cfg = self.server.load_cfg()
        chunk_size = self._parse_chunk_size(data.get("chunk_size"), int(cfg.get("chunk_size", 3000)))
        limit = self._parse_limit(data.get("limit"))
        cfg["chunk_size"] = chunk_size
        try:
            outcome = build_cards(
                [meta["path"] for meta in metas],
                profile,
                cfg,
                dry_run=True,
                limit=limit,
            )
        except BuildError as exc:
            raise ApiError(400, str(exc)) from exc
        planned = outcome.total
        rows = []
        for index, chunk in enumerate(outcome.chunks[:planned][:PREVIEW_CHUNK_LIMIT], start=1):
            head = chunk.text[:PREVIEW_HEAD_CHARS]
            rows.append(
                {
                    "index": index,
                    "label": chunk.label,
                    "chars": len(chunk.text),
                    "preview": head + ("…" if len(chunk.text) > len(head) else ""),
                }
            )
        self._safe_json(
            200,
            {
                "profile": profile,
                "chunk_size": chunk_size,
                "total_chunks": len(outcome.chunks),
                "planned_chunks": planned,
                "shown": len(rows),
                "truncated": len(rows) < planned or planned < len(outcome.chunks),
                "chunks": rows,
            },
        )

    def _handle_job_pause(self, job: Job) -> None:
        self._read_json()
        if not job.pause():
            raise ApiError(409, "只有正在生成的任务可以暂停")
        self._safe_json(200, {"job": job.snapshot()})

    def _handle_job_resume(self, job: Job) -> None:
        self._read_json()
        if not job.resume():
            raise ApiError(409, "任务当前不处于暂停状态")
        self._safe_json(200, {"job": job.snapshot()})

    def _handle_update_config(self) -> None:
        data = self._read_json()
        allowed = {"provider", "model", "base_url", "temperature", "timeout", "concurrency"}
        if "api_key" in data:
            raise ApiError(400, "API 密钥不能由本页面保存；请使用 ankiauto-key.cmd set 或环境变量")
        unknown = sorted(set(data) - allowed)
        if unknown:
            raise ApiError(400, f"未知配置项：{', '.join(unknown)}")
        if not data:
            raise ApiError(400, "没有要保存的配置")
        updates: dict[str, Any] = {}

        def require_text(key: str, max_len: int) -> str:
            value = data.get(key)
            if not isinstance(value, str):
                raise ApiError(400, f"{key} 必须是文本")
            value = value.strip()
            if not value or len(value) > max_len or any(ord(ch) < 32 for ch in value):
                raise ApiError(400, f"{key} 不合法（不能为空、过长或含控制字符）")
            return value

        if "provider" in data:
            provider = data.get("provider")
            if not isinstance(provider, str) or provider not in PROVIDER_PRESETS:
                raise ApiError(400, "未知的模型服务商")
            updates["provider"] = provider
            preset = PROVIDER_PRESETS[provider]
            if "base_url" not in data and preset.get("base_url"):
                updates["base_url"] = preset["base_url"]
            if "model" not in data and preset.get("model"):
                updates["model"] = preset["model"]
        if "model" in data:
            updates["model"] = require_text("model", 160)
        if "base_url" in data:
            base_url = require_text("base_url", 500)
            parsed = urllib.parse.urlsplit(base_url)
            if parsed.scheme not in ("http", "https") or not parsed.netloc or parsed.username or parsed.password:
                raise ApiError(400, "base_url 必须是 http(s) 地址，且不能把用户名/密码写进 URL")
            updates["base_url"] = base_url.rstrip("/")
        if "temperature" in data:
            raw = data.get("temperature")
            if isinstance(raw, bool) or not isinstance(raw, (int, float)) or not math.isfinite(float(raw)):
                raise ApiError(400, "temperature 必须是数字")
            temperature = float(raw)
            if not 0 <= temperature <= 2:
                raise ApiError(400, "temperature 需在 0–2 之间")
            updates["temperature"] = temperature
        if "timeout" in data:
            raw = data.get("timeout")
            if isinstance(raw, bool) or not isinstance(raw, int) or not 10 <= raw <= 600:
                raise ApiError(400, "timeout 需为 10–600 的整数秒")
            updates["timeout"] = raw
        if "concurrency" in data:
            raw = data.get("concurrency")
            if isinstance(raw, bool) or not isinstance(raw, int) or not 1 <= raw <= 8:
                raise ApiError(400, "concurrency 需为 1–8 的整数")
            updates["concurrency"] = raw
        path = self.server.root / "ankiauto.toml"
        try:
            update_config_file(path, updates)
        except (OSError, ValueError) as exc:
            raise ApiError(500, f"写入模型配置失败：{exc}") from exc
        self._safe_json(200, self._public_config())

    def _handle_create_job(self) -> None:
        data = self._read_json()
        metas = self._resolve_uploads(data)
        profile = self._parse_profile(data.get("profile"))
        fmt = data.get("format", "apkg")
        if fmt not in ("apkg", "csv", "both"):
            raise ApiError(400, "输出格式只能是 apkg、csv 或 both")
        mock = data.get("mock", False)
        if not isinstance(mock, bool):
            raise ApiError(400, "mock 必须是布尔值")
        effective_mock = bool(mock or os.environ.get(MOCK_ENV) == "1")
        # Real politics always goes through human knowledge-point selection by
        # default; explicit false remains available for legacy API clients.
        staged_plan = data.get("staged_plan", profile == "politics" and not effective_mock)
        if not isinstance(staged_plan, bool):
            raise ApiError(400, "staged_plan 必须是布尔值")
        no_cache = data.get("no_cache", False)
        if not isinstance(no_cache, bool):
            raise ApiError(400, "no_cache 必须是布尔值")
        deck_raw = data.get("deck")
        deck: str | None = None
        if deck_raw is not None:
            if not isinstance(deck_raw, str):
                raise ApiError(400, "牌组名必须是文本")
            deck = "".join(ch for ch in deck_raw if ord(ch) >= 32).strip()
            if len(deck) > DECK_MAX_CHARS:
                raise ApiError(400, f"牌组名太长（最多 {DECK_MAX_CHARS} 个字符）")
            deck = deck or None
        cfg0 = self.server.load_cfg()
        chunk_size = self._parse_chunk_size(data.get("chunk_size"), int(cfg0.get("chunk_size", 3000)))
        concurrency_raw = data.get("concurrency")
        if concurrency_raw is None:
            concurrency = int(cfg0.get("concurrency", 3))
        elif (
            isinstance(concurrency_raw, bool)
            or not isinstance(concurrency_raw, int)
            or not 1 <= concurrency_raw <= 8
        ):
            raise ApiError(400, "并发分块数需为 1–8 的整数")
        else:
            concurrency = concurrency_raw
        limit = self._parse_limit(data.get("limit"))
        cfg = load_config(
            {"chunk_size": chunk_size, "concurrency": concurrency}, project_dir=self.server.root
        )
        cfg["mock"] = bool(mock or os.environ.get(MOCK_ENV) == "1")
        try:
            check_ready(cfg)
        except BuildError as exc:
            raise ApiError(400, str(exc)) from exc
        inputs = [Path(meta["path"]) for meta in metas]
        if staged_plan and profile == "politics" and not cfg["mock"]:
            job = self.server.start_plan_job(
                profile=profile, fmt=fmt, cfg=cfg, deck=deck,
                limit=limit, no_cache=no_cache, inputs=inputs,
            )
            self._safe_json(202, {"job_id": job.id, "staged_plan": True})
            return
        if staged_plan and cfg["mock"]:
            raise ApiError(400, "离线演示不支持人工审核计划；请取消离线演示或关闭分步计划")
        job = self.server.start_job(
            profile=profile,
            fmt=fmt,
            cfg=cfg,
            deck=deck,
            limit=limit,
            no_cache=no_cache,
            inputs=inputs,
        )
        self._safe_json(202, {"job_id": job.id})

    def _handle_plan_approve(self, job: Job) -> None:
        data = self._read_json()
        selections = data.get("selections")
        if not isinstance(selections, list) or not all(
            isinstance(item, list) and all(isinstance(value, str) for value in item) for item in selections
        ):
            raise ApiError(400, "selections 必须是每个分块对应的知识点 id 列表的列表")
        with job._lock:
            if job.status != "awaiting_review" or job.plan is None:
                raise ApiError(409, "该任务当前不在等待人工确认计划的状态")
            if job.plan.get("failures"):
                raise ApiError(409, "计划仍有失败分块，请先重试失败分块，再确认并生成卡片")
            if len(selections) != len(job.plan["sections"]):
                raise ApiError(400, "selections 与当前计划的分块数量不一致")
            for section, chosen in zip(job.plan["sections"], selections):
                valid = {point["id"] for point in section["points"]}
                if len(set(chosen)) != len(chosen) or not set(chosen) <= valid:
                    raise ApiError(400, "selections 包含不在当前计划中的知识点")
        if not self.server.start_cards_from_plan(job, selections):
            raise ApiError(409, "该任务当前不在等待人工确认计划的状态")
        self._safe_json(202, {"job_id": job.id, "accepted_for_cards": True})

    # -- optional second-pass review --------------------------------------- #
    def _handle_retry_job(self, job: Job) -> None:
        self._read_json()
        if job.stage == "plan":
            started = self.server.retry_plan_job(job)
        else:
            with job._lock:
                selections = [list(group) for group in (job.plan_selections or [])]
            started = bool(selections) and self.server.start_cards_from_plan(job, selections)
        if not started:
            raise ApiError(409, "当前任务没有可重试的失败分块")
        self._safe_json(202, {"job_id": job.id, "stage": job.stage})

    def _handle_audit_start(self, job: Job) -> None:
        data = self._read_json()
        force = data.get("force", False)
        if not isinstance(force, bool):
            raise ApiError(400, "force 必须是布尔值")
        existing: dict[str, Any] | None = None
        with job._lock:
            outcome = job.outcome
            if outcome is None or job.result is None:
                raise ApiError(409, "任务结果尚未生成，不能二次校验")
            if outcome.profile.name != "politics":
                raise ApiError(400, "二次校验目前只适用于思政（politics）科目")
            if outcome.cfg.get("mock"):
                raise ApiError(400, "离线演示不调用模型，不能执行二次校验；请用真实生成的结果")
            status = job.audit.get("status")
            if status == "running":
                raise ApiError(409, "二次校验正在进行中，请稍候")
            if status == "done" and not force:
                existing = job.audit_snapshot_locked()
            else:
                job.audit = {
                    "status": "running",
                    "completed": 0,
                    "total": 0,
                    "cards_total": 0,
                    "error": None,
                    "summary": None,
                    "items": [],
                }
                job.audit_refs = {}
        if existing is not None:
            self._safe_json(200, {"audit": existing})
            return
        self.server.start_audit(job)
        self._safe_json(202, {"audit": job.audit_snapshot()})

    def _commit_audit_actions_locked(
        self, job: Job, outcome: Any, new_accepted: list[Card], new_dropped: list[Drop],
        changes: list[tuple[dict[str, Any], str]],
    ) -> dict[str, Any]:
        """Rebuild downloads atomically, then publish one review transaction."""
        if job.output_dir is None:
            raise ApiError(500, "找不到输出目录，无法重新生成牌组")
        guide_paths = [path for path in outcome.outputs if path.suffix.lower() == ".md"]
        study_map = None
        guide_text = ""
        if outcome.study_map is not None:
            study_map = build_study_map(
                outcome.results, new_accepted, [drop for drop in new_dropped if drop.reason != "duplicate card"],
            )
            guide_text = render_study_guide(
                study_map, outcome.deck_name, str(outcome.cfg.get("model", "")),
            )
        stage_dir = job.output_dir / f".r-{secrets.token_hex(4)}"
        stage_dir.mkdir(parents=True, exist_ok=False)
        pending: list[tuple[Path, Path]] = []
        backups: list[tuple[Path, Path]] = []
        replaced: list[Path] = []
        try:
            try:
                for kind, target in planned_outputs(outcome.deck_name, job.format, output_dir=job.output_dir):
                    staged = stage_dir / target.name
                    produced = (
                        write_csv(new_accepted, outcome.profile, staged)
                        if kind == "csv"
                        else build_apkg(new_accepted, outcome.profile, outcome.deck_name, staged)
                    )
                    pending.append((Path(produced), target))
                for guide_path in guide_paths:
                    staged = stage_dir / guide_path.name
                    staged.write_text(guide_text, encoding="utf-8")
                    pending.append((staged, guide_path))
            except OSError as exc:
                raise ApiError(500, f"重新生成牌组失败：{type(exc).__name__}: {exc}") from exc
            try:
                for staged, target in pending:
                    if target.exists():
                        backup = stage_dir / f"{target.name}.previous"
                        os.replace(target, backup)
                        backups.append((backup, target))
                    os.replace(staged, target)
                    replaced.append(target)
            except OSError as exc:
                for target in replaced:
                    try:
                        target.unlink(missing_ok=True)
                    except OSError:
                        pass
                for backup, target in backups:
                    try:
                        os.replace(backup, target)
                    except OSError:
                        pass
                raise ApiError(500, f"替换下载文件失败：{exc}") from exc
        finally:
            shutil.rmtree(stage_dir, ignore_errors=True)
        outputs = [target for _, target in pending]
        outcome.accepted = new_accepted
        outcome.dropped = new_dropped
        if study_map is not None:
            outcome.study_map = study_map
        outcome.outputs = list(outputs)
        result_payload = serialize_outcome(job.id, outcome)
        _append_intermediates(job, result_payload, outputs)
        job.file_paths = list(outputs)
        job.result = result_payload
        job.outputs_meta = job.result["outputs"]
        job.status = "partial" if outcome.failures else "succeeded"
        job.phase = "done"
        job.error = None
        for item, resolution in changes:
            item["status"] = "accepted"
            item["resolution"] = resolution
        self.server._refresh_audit_items_locked(job)
        return {
            "result": job.result,
            "audit": job.audit_snapshot_locked(),
            "job": job.snapshot(),
        }

    def _handle_audit_accept(self, job: Job, item_id: str) -> None:
        self._read_json()
        with job._lock:
            outcome = job.outcome
            if outcome is None or job.result is None:
                raise ApiError(409, "任务结果尚未生成")
            if job.audit.get("status") == "running":
                raise ApiError(409, "二次校验仍在进行中，请等它完成后再采纳")
            self.server._refresh_audit_items_locked(job)
            item = next((entry for entry in job.audit.get("items", []) if entry.get("id") == item_id), None)
            if item is None:
                raise ApiError(404, "没有找到这条审校建议")
            if item.get("status") not in ("suggested", "drop_suggested"):
                detail = item.get("filter_reason")
                raise ApiError(409, detail or "这条建议当前不可采纳（可能已经处理过）")
            try:
                new_accepted, new_dropped, resolution = apply_audit_action(
                    item, job.audit_refs.get(item_id), outcome.profile,
                    outcome.accepted, outcome.dropped,
                )
            except AuditAcceptError as exc:
                self.server._refresh_audit_items_locked(job)
                raise ApiError(409, str(exc)) from exc
            payload = self._commit_audit_actions_locked(
                job, outcome, new_accepted, new_dropped, [(item, resolution)],
            )
            payload["applied"] = 1
        self._safe_json(200, payload)

    def _handle_audit_accept_all(self, job: Job) -> None:
        data = self._read_json()
        exclude_raw = data.get("exclude_ids", [])
        if not isinstance(exclude_raw, list) or any(not isinstance(value, str) for value in exclude_raw):
            raise ApiError(400, "exclude_ids 必须是字符串数组")
        excluded = set(exclude_raw[:10000])
        with job._lock:
            outcome = job.outcome
            if outcome is None or job.result is None:
                raise ApiError(409, "任务结果尚未生成")
            if job.audit.get("status") == "running":
                raise ApiError(409, "二次校验仍在进行中，请等它完成后再采纳")
            self.server._refresh_audit_items_locked(job)
            accepted = list(outcome.accepted)
            dropped = list(outcome.dropped)
            changes: list[tuple[dict[str, Any], str]] = []
            for item in job.audit.get("items", []):
                if item.get("id") in excluded or item.get("status") not in ("suggested", "drop_suggested"):
                    continue
                try:
                    accepted, dropped, resolution = apply_audit_action(
                        item, job.audit_refs.get(item.get("id")), outcome.profile, accepted, dropped,
                    )
                    changes.append((item, resolution))
                except AuditAcceptError as exc:
                    item["status"] = "filtered"
                    item["filter_reason"] = str(exc)
            if changes:
                payload = self._commit_audit_actions_locked(job, outcome, accepted, dropped, changes)
            else:
                self.server._refresh_audit_items_locked(job)
                payload = {
                    "result": job.result,
                    "audit": job.audit_snapshot_locked(),
                    "job": job.snapshot(),
                }
            payload["applied"] = len(changes)
        self._safe_json(200, payload)

    # -- Zotero import (read-only local API) -------------------------------- #
    def _handle_zotero_items(self, query: dict[str, list[str]]) -> None:
        text = (query.get("q") or [""])[0].strip()[:200]
        try:
            start = int((query.get("start") or ["0"])[0] or 0)
            limit = int((query.get("limit") or ["20"])[0] or 20)
        except ValueError as exc:
            raise ApiError(400, "Zotero 查询参数 start / limit 必须是整数") from exc
        if start < 0:
            raise ApiError(400, "start 不能为负数")
        limit = max(1, min(limit, 50))
        try:
            data = self.server.zotero.list_items(text, start=start, limit=limit)
        except ZoteroError as exc:
            status = 503 if exc.code in ("not_running", "timeout", "api_disabled", "invalid_response") else 502
            raise ApiError(status, str(exc)) from exc
        self._send_json(200, data)

    def _handle_zotero_import(self) -> None:
        data = self._read_json()
        keys = data.get("attachment_keys")
        if not isinstance(keys, list) or not keys:
            raise ApiError(400, "请先选择要导入的 Zotero 附件")
        if len(keys) > MAX_UPLOADS_PER_JOB:
            raise ApiError(400, f"一次最多导入 {MAX_UPLOADS_PER_JOB} 个附件")
        uploads: list[dict[str, Any]] = []
        errors: list[dict[str, str]] = []
        seen: set[str] = set()
        for raw_key in keys:
            key = raw_key.strip() if isinstance(raw_key, str) else ""
            if not key:
                errors.append({"key": str(raw_key), "title": "", "error": "附件 key 无效"})
                continue
            if key in seen:
                continue
            seen.add(key)
            title = ""
            try:
                info = self.server.zotero.attachment_info(key)
                title = info["title"]
                name = self._clean_filename(info["filename"])
                upload_id = secrets.token_hex(8)
                folder = self.server.uploads_dir / upload_id
                folder.mkdir(parents=True, exist_ok=False)
                destination = folder / name
                try:
                    size = self.server.zotero.download_attachment(key, destination, max_bytes=MAX_UPLOAD_BYTES)
                except Exception:
                    shutil.rmtree(folder, ignore_errors=True)
                    raise
                meta = {
                    "id": upload_id,
                    "name": name,
                    "path": destination,
                    "size": size,
                    "suffix": Path(name).suffix.lower(),
                    "created": time.time(),
                    "source": "zotero",
                    "zotero_key": key,
                }
                with self.server._state_lock:
                    self.server.uploads[upload_id] = meta
                uploads.append(
                    {"id": upload_id, "name": name, "size": size, "source": "zotero", "zotero_key": key}
                )
            except ApiError as exc:
                errors.append({"key": key, "title": title, "error": exc.message})
            except ZoteroError as exc:
                if exc.code in ("not_running", "timeout", "api_disabled", "invalid_config") and not uploads:
                    raise ApiError(503, str(exc)) from exc
                errors.append({"key": key, "title": title, "error": str(exc)})
        self._safe_json(200, {"uploads": uploads, "errors": errors})


# --------------------------------------------------------------------------- #
# Entry points


def create_server(
    *,
    port: int = 8765,
    root: Path | None = None,
    token: str | None = None,
    quiet: bool = False,
    auto_port: bool = True,
) -> AnkiAutoHTTPServer:
    """Bind a loopback server, optionally trying the next ports when busy."""
    last_error: OSError | None = None
    candidates = [port] if port == 0 or not auto_port else list(range(port, port + 20))
    for candidate in candidates:
        try:
            return AnkiAutoHTTPServer(("127.0.0.1", candidate), root=root, token=token, quiet=quiet)
        except OSError as exc:
            last_error = exc
            continue
    raise OSError(f"无法在端口 {port}–{port + 19 if auto_port and port else port} 上启动本地服务：{last_error}")


def serve(
    *,
    port: int = 8765,
    open_browser: bool = True,
    root: Path | None = None,
    quiet: bool = False,
) -> int:
    server = create_server(port=port, root=root, quiet=quiet)
    actual_port = server.server_port
    url = f"http://127.0.0.1:{actual_port}/?token={server.token}"
    print(f"AnkiAuto v{APP_VERSION} · Local Web · API v{API_VERSION}")
    print(f"AnkiAuto 本地网页已启动：{url}")
    print(f"仅监听本机 127.0.0.1:{actual_port}；按 Ctrl+C 停止。")
    sys.stdout.flush()
    if open_browser:
        # Auto-open the token-free landing page; the random token is typed/pasted
        # inside the page and never lands in browser history via auto-open.
        timer = threading.Timer(0.35, webbrowser.open, args=(f"http://127.0.0.1:{actual_port}/",))
        timer.daemon = True
        timer.start()
    try:
        server.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        print("\n已停止 AnkiAuto 本地网页。")
    finally:
        try:
            server.cancel_jobs()
            server.server_close()
        finally:
            server.cleanup()
    return 0
