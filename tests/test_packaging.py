from __future__ import annotations

import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def test_wheel_builder_declares_all_offline_runtime_resources():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    force = project["tool"]["hatch"]["build"]["targets"]["wheel"]["force-include"]
    assert force["prompts"] == "ankiauto/prompts"
    assert force["vendor/pypdf"] == "ankiauto/vendor/pypdf"
    assert force["samples"] == "ankiauto/samples"
    assert (ROOT / "vendor/pypdf/__init__.py").is_file()
    assert (ROOT / "vendor/pypdf/LICENSE").is_file()
    assert len(list((ROOT / "samples").glob("*.md"))) == 3


def test_unused_genanki_extra_is_not_declared():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    assert "genanki" not in project["project"]["optional-dependencies"]
    assert "genanki" not in (ROOT / "pyproject.toml").read_text(encoding="utf-8").lower()
    assert "genanki" not in (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8").lower()
