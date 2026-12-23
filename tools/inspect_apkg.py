"""Inspect an .apkg without Anki: decks, note types, notes and card counts.

    python tools/inspect_apkg.py deck.apkg
"""

from __future__ import annotations

import json
import os
import sqlite3
import sys
import zipfile
from pathlib import Path


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    apkg = Path(argv[1])
    with zipfile.ZipFile(apkg) as archive:
        names = archive.namelist()
        print(f"zip entries: {names}")
        # Extract beside the package so inspection needs no separate temp folder.
        db_path = apkg.parent / f".inspect-{os.getpid()}.anki2"
        try:
            db_path.write_bytes(archive.read("collection.anki2"))
            db = sqlite3.connect(db_path)
            try:
                _report(db)
            finally:
                db.close()
        finally:
            db_path.unlink(missing_ok=True)
    return 0


def _report(db: sqlite3.Connection) -> None:
    conf, models_json, decks_json = db.execute("select conf, models, decks from col").fetchone()
    models = json.loads(models_json)
    decks = json.loads(decks_json)
    print(f"deck(s): {[deck['name'] for deck in decks.values()]}")
    for model in models.values():
        fields = [field["name"] for field in model["flds"]]
        templates = [template["name"] for template in model["tmpls"]]
        kind = "cloze" if model["type"] == 1 else "basic"
        print(f"  model {model['name']} [{kind}] fields={fields} templates={templates}")

    rows = db.execute("select id, mid, tags, flds from notes order by id").fetchall()
    print(f"notes: {len(rows)}")
    for note_id, mid, tags, flds in rows[:10]:
        first = flds.split("\x1f")[0].replace("\n", " ")[:70]
        print(f"  [{mid}] {tags.strip():<12} {first}")
    cards = db.execute("select count(*) from cards").fetchone()[0]
    print(f"cards: {cards}")


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
