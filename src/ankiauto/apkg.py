"""A dependency-free .apkg writer (Anki legacy schema 11, which Anki upgrades on import).

No genanki: the package is a zip with a SQLite collection and a media index.
Keeping this in-tree is what makes the tool run on a bare Windows Python.
"""

from __future__ import annotations

import hashlib
import html
import json
import os
import re
import sqlite3
import time
import zipfile
from pathlib import Path

BASE91_TABLE = (
    "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
    "!#$%&()*+,-./:;<=>?@[]^_`{|}~"
)

LATEX_PRE = (
    "\\documentclass[12pt]{article}\n"
    "\\special{papersize=3in,5in}\n"
    "\\usepackage[utf8]{inputenc}\n"
    "\\usepackage{amssymb,amsmath}\n"
    "\\pagestyle{empty}\n"
    "\\setlength{\\parindent}{0in}\n"
    "\\begin{document}\n"
)
LATEX_POST = "\\end{document}"

SCHEMA = """
CREATE TABLE col (
    id integer primary key, crt integer not null, mod integer not null,
    scm integer not null, ver integer not null, dty integer not null,
    usn integer not null, ls integer not null, conf text not null,
    models text not null, decks text not null, dconf text not null, tags text not null);
CREATE TABLE notes (
    id integer primary key, guid text not null, mid integer not null,
    mod integer not null, usn integer not null, tags text not null,
    flds text not null, sfld integer not null, csum integer not null,
    flags integer not null, data text not null);
CREATE TABLE cards (
    id integer primary key, nid integer not null, did integer not null,
    ord integer not null, mod integer not null, usn integer not null,
    type integer not null, queue integer not null, due integer not null,
    ivl integer not null, factor integer not null, reps integer not null,
    lapses integer not null, left integer not null, odue integer not null,
    odid integer not null, flags integer not null, data text not null);
CREATE TABLE revlog (
    id integer primary key, cid integer not null, usn integer not null,
    ease integer not null, ivl integer not null, lastIvl integer not null,
    factor integer not null, time integer not null, type integer not null);
CREATE TABLE graves (usn integer not null, oid integer not null, type integer not null);
CREATE INDEX ix_notes_usn on notes (usn);
CREATE INDEX ix_cards_usn on cards (usn);
CREATE INDEX ix_revlog_usn on revlog (usn);
CREATE INDEX ix_cards_nid on cards (nid);
CREATE INDEX ix_cards_sched on cards (did, queue, due);
CREATE INDEX ix_revlog_cid on revlog (cid);
CREATE INDEX ix_notes_csum on notes (csum);
"""

CONF = {
    "activeDecks": [1],
    "addToCur": True,
    "collapseTime": 1200,
    "curDeck": 1,
    "curModel": None,
    "dueCounts": True,
    "estTimes": True,
    "newBury": True,
    "newSpread": 0,
    "nextPos": 1,
    "sortBackwards": False,
    "sortType": "noteFld",
    "timeLim": 0,
}

DCONF = {
    "1": {
        "autoplay": True,
        "id": 1,
        "lapse": {"delays": [10], "leechAction": 0, "leechFails": 8, "minInt": 1, "mult": 0},
        "maxTaken": 60,
        "mod": 0,
        "name": "Default",
        "new": {
            "bury": True,
            "delays": [1, 10],
            "initialFactor": 2500,
            "ints": [1, 4, 7],
            "order": 1,
            "perDay": 20,
            "separate": True,
        },
        "replayq": True,
        "rev": {"bury": True, "ease4": 1.3, "fuzz": 0.05, "ivlFct": 1, "maxIvl": 36500, "minSpace": 1, "perDay": 100},
        "timer": 0,
        "usn": 0,
    }
}

TAG_RE = re.compile(r"<[^>]+>")


def guid_for(*values: str) -> str:
    """Anki's base91 guid, matching genanki so re-imports update instead of duplicating."""
    digest = hashlib.sha256("__".join(values).encode("utf-8")).digest()[:8]
    number = int.from_bytes(digest, "big")
    chars = []
    while number > 0:
        chars.append(BASE91_TABLE[number % len(BASE91_TABLE)])
        number //= len(BASE91_TABLE)
    return "".join(reversed(chars)) or "a"


def deck_id_for(name: str) -> int:
    return int(hashlib.sha256(name.encode("utf-8")).hexdigest()[:12], 16)


def strip_html(text: str) -> str:
    return html.unescape(TAG_RE.sub("", text)).strip()


class Model:
    """A note type in legacy JSON form."""

    def __init__(
        self,
        model_id: int,
        name: str,
        fields: list[str],
        templates: list[tuple[str, str, str]],
        css: str = "",
        cloze: bool = False,
        req: list | None = None,
    ) -> None:
        self.model_id = model_id
        self.name = name
        self.fields = fields
        self.templates = templates  # (name, qfmt, afmt)
        self.css = css
        self.cloze = cloze
        self.req = req or [[0, "all", [0]] if not cloze else [0, "any", [0]]]
        if len(self.req) != len(templates):
            self.req = [[i, "all", [0]] for i in range(len(templates))]

    def to_json(self, deck_id: int, now: int) -> dict:
        return {
            "id": str(self.model_id),
            "name": self.name,
            "type": 1 if self.cloze else 0,
            "mod": now,
            "usn": -1,
            "sortf": 0,
            "did": deck_id,
            "tmpls": [
                {
                    "name": name,
                    "ord": index,
                    "qfmt": qfmt,
                    "afmt": afmt,
                    "bqfmt": "",
                    "bafmt": "",
                    "did": None,
                    "bfont": "",
                    "bsize": 0,
                }
                for index, (name, qfmt, afmt) in enumerate(self.templates)
            ],
            "flds": [
                {
                    "name": field,
                    "ord": index,
                    "font": "Liberation Sans",
                    "size": 20,
                    "media": [],
                    "rtl": False,
                    "sticky": False,
                }
                for index, field in enumerate(self.fields)
            ],
            "css": self.css,
            "latexPre": LATEX_PRE,
            "latexPost": LATEX_POST,
            "latexsvg": False,
            "req": self.req,
            "tags": [],
            "usn": -1,
            "vers": [],
        }


class ApkgWriter:
    def __init__(self, deck_name: str, deck_id: int | None = None) -> None:
        self.deck_name = deck_name
        self.deck_id = deck_id or deck_id_for(deck_name)
        self.models: dict[int, Model] = {}
        self.notes: list[tuple[Model, list[str], list[str], str, list[int]]] = []

    def add(self, model: Model, fields: list[str], tags: list[str], guid: str | None = None, ords: list[int] | None = None) -> None:
        if len(fields) != len(model.fields):
            raise ValueError(f"{model.name}: {len(fields)} fields for {len(model.fields)} slots")
        self.models[model.model_id] = model
        resolved = guid or guid_for(*fields)
        card_ords = ords if ords is not None else list(range(len(model.templates)))
        self.notes.append((model, fields, tags, resolved, card_ords))

    def write(self, path: Path) -> Path:
        now_ms = int(time.time() * 1000)
        now_s = now_ms // 1000
        path.parent.mkdir(parents=True, exist_ok=True)
        # Build the SQLite file beside the output. A same-folder file avoids the
        # redirected %TEMP% some sandboxes deny, and avoids mkdtemp's directory
        # ACLs entirely — a fresh mkdtemp folder is not writable on this host.
        db_path = path.parent / f".ankiauto-{os.getpid()}-{now_ms}.db"
        try:
            connection = sqlite3.connect(db_path)
            try:
                connection.executescript(SCHEMA)
                self._write_col(connection, now_s, now_ms)
                self._write_notes(connection, now_s)
                connection.commit()
            finally:
                connection.close()

            with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as archive:
                archive.write(db_path, "collection.anki2")
                archive.writestr("media", "{}")
        finally:
            db_path.unlink(missing_ok=True)
        return path

    def _write_col(self, connection: sqlite3.Connection, now_s: int, now_ms: int) -> None:
        conf = dict(CONF)
        first_model = next(iter(self.models), None)
        conf["curModel"] = str(first_model) if first_model else None
        decks = {
            "1": self._deck_json(1, "Default", now_s, extend_new=10),
            str(self.deck_id): self._deck_json(self.deck_id, self.deck_name, now_s, extend_new=0),
        }
        models = {str(model.model_id): model.to_json(self.deck_id, now_s) for model in self.models.values()}
        connection.execute(
            "INSERT INTO col VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                1,
                now_s,
                now_ms,
                now_ms,
                11,
                0,
                -1,
                0,
                json.dumps(conf, ensure_ascii=False),
                json.dumps(models, ensure_ascii=False),
                json.dumps(decks, ensure_ascii=False),
                json.dumps(DCONF, ensure_ascii=False),
                "{}",
            ),
        )

    @staticmethod
    def _deck_json(deck_id: int, name: str, now_s: int, extend_new: int) -> dict:
        return {
            "collapsed": False,
            "conf": 1,
            "desc": "",
            "dyn": 0,
            "extendNew": extend_new,
            "extendRev": 50,
            "id": deck_id,
            "lrnToday": [0, 0],
            "mod": now_s,
            "name": name,
            "newToday": [0, 0],
            "revToday": [0, 0],
            "timeToday": [0, 0],
            "usn": -1,
        }

    def _write_notes(self, connection: sqlite3.Connection, now_s: int) -> None:
        base = int(time.time() * 1000) * 1000
        stride = 100  # room for many templates per note without id collisions
        for index, (model, fields, tags, guid, ords) in enumerate(self.notes):
            note_id = base + index * stride
            tag_text = " " + " ".join(tags) + " " if tags else " "
            connection.execute(
                "INSERT INTO notes VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                (
                    note_id,
                    guid,
                    model.model_id,
                    now_s,
                    -1,
                    tag_text,
                    "\x1f".join(fields),
                    strip_html(fields[0])[:120],
                    0,
                    0,
                    "",
                ),
            )
            for card_index, ord_ in enumerate(ords):
                connection.execute(
                    "INSERT INTO cards VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        base + index * stride + 1 + card_index,
                        note_id,
                        self.deck_id,
                        ord_,
                        now_s,
                        -1,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        0,
                        "",
                    ),
                )
