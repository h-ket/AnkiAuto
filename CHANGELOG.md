# Changelog

All notable changes to AnkiAuto are recorded here as a personal project history.
The repository, CLI, and Web share one product version. Annotated version tags
mark source snapshots; a tag does not imply a GitHub Release.

## AnkiAuto v0.6.0 — 2026-12-26

### Added

- Review suggestions that cannot pass the full acceptance gate are now
  automatically marked `filtered` with a reason and omitted from the
  workbench. This includes failed validation/metadata, duplicate collisions,
  stale review context, and attempts to remove the last accepted card.
- `POST /api/jobs/<id>/audit/accept-all` and the UI "全部采纳（N）" action apply
  every currently acceptable suggestion in one transaction, honoring UI
  exclusions and rebuilding downloads/study map once. Previously filtered
  suggestions may become actionable after removals free conflicts.

### Changed

- Audit acceptance uses a shared pure gate for single and bulk actions and
  carries plan/variant metadata into validated fixes.
- Rebuilt downloads are staged under a short directory and swapped with
  rollback on failure before deck state is published.

## AnkiAuto v0.5.1 — 2026-12-25

### Fixed

- The staged real-politics plan and card phases now use the configured
  `concurrency` (1–8, default 3) with an emit lock and deterministic result
  ordering, instead of processing chunks sequentially. Retry invocations reuse
  the same parallel workers and cache, so only failed chunks spend model calls.
- Staged jobs now receive fresh cooperative run controls for planning, cards,
  and retries so pause/resume works in both phases.

## AnkiAuto v0.5.0 — 2026-12-25

### Added

- Manual retry channel for exhausted model requests. Partial knowledge plans
  remain visible with failed chunk errors; `POST /api/jobs/<id>/retry`
  re-requests only failed chunks while successful plans/cards hit cache.
  Approval stays blocked while any plan chunk is still failed. Card-phase
  retries retain the human selection and reuse successful card chunks.
- Optional strictly grounded `apply` cards for STEM and politics:
  rephrase / application / counterexample / calculation / comparison only.
  Each variant must cite verbatim source evidence, list source premises and
  answer anchors, use a supported operation, and include an exact grounded
  answer anchor in its back. In politics, `apply` is an additional card with
  id `<knowledge-point>::apply`; it never replaces the planned primary card.
  Prompts explicitly forbid outside facts, numbers, policies and conclusions.

## AnkiAuto v0.4.0 — 2026-12-24

### Changed

- Rebuilt the Web UI around a sticky four-step workflow rail: 材料与设置 /
  检查切块 / 选择知识点 / 制卡与结果. Only the active phase is shown.
- Setup keeps upload, subject, deck and format together; the old one-click
  generate path from setup is hidden and must pass through chunk preview.
  Returning to edit invalidates stale preview and downstream build controls.
- The knowledge review phase is now a dedicated two-pane workspace: selectable
  grouped points on the left, sticky raw intermediate files on the right, and
  a dark confirmation dock showing selected count and phase-1-only status.
- Added an editorial warm-paper visual system, compact top bar, clearer type
  hierarchy, softer surfaces, and responsive stacked layouts for tablet/mobile.
- Progress now cleanly separates phase 1 plan extraction from phase 2 card
  generation; final results hide the completed progress panel.

## AnkiAuto v0.3.2 — 2026-12-24

### Fixed

- Progress UI now distinguishes the two politics stages using an explicit job
  stage. While planning it shows “正在生成知识计划”, phase 1/2 copy, and
  “提取 N 条候选知识点” instead of card-generation wording/counts; after human
  approval it switches to phase 2/2 card progress.

## AnkiAuto v0.3.1 — 2026-12-24

### Fixed

- Real politics phase-1 planning is now the server-side default whenever the
  Web client omits `staged_plan`; only an explicit `staged_plan: false` keeps
  the legacy one-step API path. This prevents stale/cached pages or old API
  callers from skipping human knowledge-point selection.
- Web button and footnote explicitly distinguish “生成知识计划（暂不制卡）”
  from approval and final card generation. Restarting the local server is
  required to load the new backend; refreshing an existing stale page alone
  is not enough.

## AnkiAuto v0.3.0 — 2026-12-24

### Added

- Human knowledge-point selection for real politics jobs in the local Web
  workbench. Stage 1 generates only a temporary `知识计划.md` / `知识计划.json`
  and stops at `awaiting_review`; the page shows raw plan files plus checkbox
  controls for every candidate point. Only explicit confirmation starts the
  card model calls, using the selected ids as the approved plan. Unselected
  points are recorded as manually excluded in the final study map.
- API endpoints `GET /api/jobs/<id>/plan` and
  `POST /api/jobs/<id>/plan/approve`; stale/changed plan selections are rejected.
- Plan and final exports share the intermediate-file viewer; CLI, mock and
  non-politics Web flows keep one-step generation.
- Post-generation secondary review remains separate: it reviews actual card
  wording/validity and does not select knowledge points.

## AnkiAuto v0.2.3 — 2026-12-24

### Added

- Web results now include a visible **中间文件** tab listing intermediate
  deliverables (currently the politics study-map Markdown) with file name,
  size, download action, and read-only raw content preview loaded through the
  authenticated `/api/jobs/<id>/files/<index>/text` endpoint. Binary files and
  oversized text are rejected from inline preview; HTML-like characters are
  displayed as plain text.

## AnkiAuto v0.2.2 — 2026-12-24

### Fixed

- Chunking no longer turns markdown/textbook heading-only chains into separate
  model calls. Long sections repeat their active heading lines on every
  continuation chunk, preserve full heading-path metadata, and split only at
  paragraph, line or sentence boundaries without consuming closing quotes or
  splitting English abbreviations such as `e.g.`.
- Web progress polling now updates elapsed time and counters in place. Chunk
  rows are rebuilt only when a visible row field changes, and the header
  spinner is reused, eliminating list and spinner flicker during generation.

### Documentation

- Documented where the optional politics study map and model cache live, their
  Web cleanup behavior, and why the per-launch local Web token exists.

## AnkiAuto v0.2.1 — 2026-12-23

### Fixed

- Configuration precedence now matches the documentation: CLI > project
  `ankiauto.toml` > user config > defaults. Conflicting fields generate a
  readable warning, and invalid numeric settings exit cleanly instead of
  producing a traceback.
- Wheels bundle prompts, sample texts, and the vendored pypdf package (including
  its license); the unused genanki extra was removed.
- Zotero reads are restricted to loopback HTTP, API JSON refuses redirects,
  and file redirects accept only local absolute paths (no UNC or traversal).
  Auto-open uses a token-free login page; successful form login sets an
  HttpOnly, SameSite=Strict session cookie instead of putting the token in the
  browser address bar.
- `ANKIAUTO_MOCK=1` now works for Web jobs without a key and is reflected in job
  state; `response_format` fallback no longer consumes the only retry.
- Both Windows launchers use the project directory; the DPAPI wrapper restores a
  pre-existing `ANKIAUTO_API_KEY` value after the child exits.
- Card labels and limits live in `ankiauto.constants`; rejection reasons include
  Chinese display labels. Stem backs longer than 40 chars and vocabulary meanings
  longer than 15 chars are rejected consistently with their prompts.
- Added `tools/check_public.py` (also run in CI) for local-only files, local user
  paths, and secret-shaped text.

### Changed

- Python 3.11+ is required so TOML settings work with the standard library on
  every supported version. CI covers 3.11, 3.12, and 3.13 on Ubuntu and Windows.
- Cache format version is `6` because previously accepted raw outputs may no
  longer pass the stricter validation. Web API version remains `1`.

## AnkiAuto v0.2.0 — 2026-12-23

### Added

- Two-stage politics generation: explicit knowledge-point planning and value
  judgement first, then cards written only for the approved plan and route.
- Deterministic `planned_type` checks and quality limits for compact, atomic
  politics cards.
- Intermediate study map with per-section knowledge points, importance,
  rationale, evidence, card status, and skipped material. Downloadable as a
  separate Markdown guide and never injected into Anki cards or tags.
- Optional second-pass politics review with `ok`, `fixed`, `drop`, and
  `unresolved` outcomes; accepted fixes are revalidated and re-exported.
- Web model-configuration dialog for provider, model ID, base URL, temperature,
  timeout, and concurrency. Settings persist to project `ankiauto.toml`; secrets
  are not accepted by the web API.
- Parallel chunk processing (`--concurrency`, 1–8, default 3), thread-safe cache,
  and cooperative pause/resume controls with live progress.
- Automatic content retry and smaller-chunk fallback for malformed/truncated
  model responses; manual retry of failed chunks.
- One product version shared by CLI and Web, explicit compatibility identifiers
  for Web API (`1`) and cache format (`5`), MIT project license, and bundled
  pypdf BSD-3 notice.

### Changed

- Politics recall cards support a single core conclusion as well as concise
  multi-point answers; contextual fragments, oversized backs, and multi-blank
  clozes are rejected.
- Chunking preserves Markdown and textbook heading context and splits only at
  sentence boundaries.
- Source-time caps on the number of cards per chunk were removed.
- Cache format version is `5`; Web API version is `1`.

### Public-package hygiene

- Real textbooks, uploaded originals, runtime caches, generated private decks,
  personal model configuration, and local test temp files are not part of the
  public package.
- GitHub contributions are covered by `CONTRIBUTING.md`, private vulnerability
  reporting guidance in `SECURITY.md`, cross-platform offline-test CI in
  `.github/workflows/tests.yml`, and explicit text/binary attributes.
