"""Deprecated wrapper — use `ankiauto qbank` instead.

    ankiauto.cmd qbank path\to\题库.pdf -o 题库.apkg
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from ankiauto.cli import main  # noqa: E402

if __name__ == "__main__":
    print("note: tools/import_qbank.py is deprecated, use: ankiauto qbank <file>", file=sys.stderr)
    raise SystemExit(main(["qbank", *sys.argv[1:]]))
