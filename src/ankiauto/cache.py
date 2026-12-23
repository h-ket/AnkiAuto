"""Content-addressed cache: re-running a build only pays for what changed."""

from __future__ import annotations

import hashlib
import json
import threading
from dataclasses import asdict
from pathlib import Path

from .models import Card
from .profiles import Profile

CACHE_DIRNAME = ".ankiauto"
# Bump when the generator or validator behaviour changes, so old cards are not reused.
CACHE_VERSION = "5"


def digest(*parts: str) -> str:
    sha = hashlib.sha256()
    for part in parts:
        sha.update(part.encode("utf-8"))
        sha.update(b"\x00")
    return sha.hexdigest()[:32]


class CardCache:
    def __init__(self, root: Path, enabled: bool = True) -> None:
        self.root = root / CACHE_DIRNAME / "cache"
        self.enabled = enabled
        self._lock = threading.RLock()

    def key(self, profile: Profile, model: str, prompt: str, text: str) -> str:
        return f"{profile.name}-{digest(CACHE_VERSION, model, prompt, text)}"

    def _path(self, key: str) -> Path:
        return self.root / f"{key}.json"

    def get(self, key: str) -> list[Card] | None:
        entry = self.get_entry(key)
        return None if entry is None else entry["cards"]

    def get_entry(self, key: str) -> dict | None:
        if not self.enabled:
            return None
        path = self._path(key)
        with self._lock:
            if not path.exists():
                return None
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
            except (json.JSONDecodeError, OSError):
                return None
            cards = []
            for raw in payload.get("cards", []):
                try:
                    cards.append(Card(**raw))
                except TypeError:
                    continue
            meta = payload.get("meta")
            return {"cards": cards, "meta": meta if isinstance(meta, dict) else {}}

    def put(self, key: str, cards: list[Card]) -> None:
        self.put_entry(key, cards, {})

    def put_entry(self, key: str, cards: list[Card], meta: dict | None = None) -> None:
        if not self.enabled:
            return
        with self._lock:
            self.root.mkdir(parents=True, exist_ok=True)
            payload = {"cards": [asdict(card) for card in cards], "meta": meta or {}}
            self._path(key).write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")

    def clear(self) -> int:
        if not self.root.exists():
            return 0
        removed = 0
        for path in self.root.glob("*.json"):
            path.unlink()
            removed += 1
        return removed
