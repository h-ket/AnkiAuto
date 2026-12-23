"""Deprecated wrapper — PDF extraction is built into the tool now.

    ankiauto.cmd build book.pdf --profile politics
    ankiauto.cmd qbank bank.pdf -o bank.apkg
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

from ankiauto.extract import pdf_to_text  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("pdf", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--kind", choices=["book", "bank", "auto"], default="auto")
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    text = pdf_to_text(args.pdf, args.kind)
    args.out.write_text(text, encoding="utf-8")
    print(f"{args.out}: {len(text)} chars")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
