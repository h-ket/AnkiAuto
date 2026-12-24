from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APP_JS = (ROOT / "src" / "ankiauto" / "webui" / "app.js").read_text(encoding="utf-8")


def test_progress_poll_reuses_unchanged_chunk_rows_and_icon():
    assert "if (signature === state.chunkListSignature) return;" in APP_JS
    assert "state.chunkListSignature = signature;" in APP_JS
    assert "const fragment = document.createDocumentFragment();" in APP_JS
    assert "list.replaceChildren(fragment);" in APP_JS
    assert "if (icon.dataset.kind === kind) return;" in APP_JS
    # The keyed signature includes live fields but not elapsed time, so timer
    # updates cannot restart row spinners on every poll.
    start = APP_JS.index("const signature = `${job.id}|")
    end = APP_JS.index("if (signature === state.chunkListSignature)", start)
    signature = APP_JS[start:end]
    assert "row.status" in signature and "row.kept" in signature and "elapsed" not in signature
