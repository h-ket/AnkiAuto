# Changelog

All notable changes to AnkiAuto are recorded here as a personal project history.
CLI and Web have independent version lines; both currently stand at `0.2.0`
while sharing Core `0.2.0`. These version entries do not imply a GitHub Release.

## AnkiAuto Web 0.2.0 / AnkiAuto CLI 0.2.0 / Core 0.2.0 — 2026-12-23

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
- Explicit CLI/Web/Core/API version identifiers and version documentation,
  MIT project license, and bundled pypdf BSD-3 notice.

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
