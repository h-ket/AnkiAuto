import json
import sqlite3
import zipfile
from pathlib import Path

from ankiauto.apkg import ApkgWriter, Model, guid_for
from ankiauto.export import build_apkg, write_csv
from ankiauto.models import Card
from ankiauto.profiles import PROFILES


def read_apkg(path: Path) -> sqlite3.Connection:
    with zipfile.ZipFile(path) as archive:
        names = archive.namelist()
        assert "collection.anki2" in names
        assert "media" in names
        archive.extract("collection.anki2", path.parent)
    return sqlite3.connect(path.parent / "collection.anki2")


def test_guid_is_stable_and_anki_shaped():
    first = guid_for("front", "back")
    assert first == guid_for("front", "back")
    assert first != guid_for("front", "other")
    assert set(first) <= set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789!#$%&()*+,-./:;<=>?@[]^_`{|}~")


def test_writer_roundtrip(tmp_path):
    writer = ApkgWriter("Deck A")
    model = Model(1, "M", ["Front", "Back"], [("Card 1", "{{Front}}", "{{FrontSide}}{{Back}}")])
    writer.add(model, ["Q", "A"], ["tag1", "tag2"])
    path = writer.write(tmp_path / "out.apkg")

    db = read_apkg(path)
    notes = db.execute("select guid, tags, flds from notes").fetchall()
    assert len(notes) == 1
    guid, tags, flds = notes[0]
    assert tags == " tag1 tag2 "
    assert flds == "Q\x1fA"
    cards = db.execute("select nid, did, ord from cards").fetchall()
    assert len(cards) == 1
    models = json.loads(db.execute("select models from col").fetchone()[0])
    assert models["1"]["name"] == "M"
    assert models["1"]["type"] == 0


def test_stem_apkg(tmp_path):
    cards = [Card(kind="def", front="高斯定理是什么？", back="电通量等于电荷除以介电常数", tags=["电磁学"])]
    path = build_apkg(cards, PROFILES["stem"], "物理·STEM", tmp_path / "stem.apkg")
    db = read_apkg(path)
    assert db.execute("select count(*) from notes").fetchone()[0] == 1
    decks = json.loads(db.execute("select decks from col").fetchone()[0])
    names = {deck["name"] for deck in decks.values()}
    assert "物理·STEM" in names


def test_politics_cloze_uses_cloze_model(tmp_path):
    cards = [
        Card(kind="quote", front="社会存在决定{{c1::社会意识}}。", back="", tags=["马原"]),
        Card(kind="point", front="为什么？（2 点）", back="①甲 ②乙", tags=["马原"]),
    ]
    path = build_apkg(cards, PROFILES["politics"], "马原", tmp_path / "pol.apkg")
    db = read_apkg(path)
    models = json.loads(db.execute("select models from col").fetchone()[0])
    types = {model["name"]: model["type"] for model in models.values()}
    assert types["AnkiAuto 思政·原文"] == 1
    assert types["AnkiAuto 思政·要点"] == 0
    assert db.execute("select count(*) from notes").fetchone()[0] == 2
    assert db.execute("select count(*) from cards").fetchone()[0] == 2


def test_lang_note_yields_three_cards(tmp_path):
    card = Card(
        kind="vocab",
        tags=["Unit3"],
        fields={
            "lemma": "mitigate",
            "pos": "v.",
            "reading": "/ˈmɪtɪɡeɪt/",
            "meaning": "减轻",
            "example": "The drug helps mitigate the symptoms.",
            "example_cloze": "The drug helps {{c1::mitigate}} the symptoms.",
            "collocation": "mitigate the risk",
        },
    )
    path = build_apkg([card], PROFILES["lang"], "英语", tmp_path / "lang.apkg")
    db = read_apkg(path)
    assert db.execute("select count(*) from notes").fetchone()[0] == 1
    assert db.execute("select count(*) from cards").fetchone()[0] == 3
    flds = db.execute("select flds from notes").fetchone()[0].split("\x1f")
    assert flds[5] == "The drug helps ____ the symptoms."


def test_csv_headers(tmp_path):
    card = Card(kind="def", front="Q", back="A", tags=["t1", "t2"])
    path = write_csv([card], PROFILES["stem"], tmp_path / "cards.csv")
    lines = path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == "front,back,tags,kind"
    assert lines[1] == "Q,A,t1 t2,def"
