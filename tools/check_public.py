#!/usr/bin/env python3
"""Fail if the public working tree contains local-only material or secret shapes.

Run from the repository root:  python tools/check_public.py
This is a guardrail, not a replacement for reviewing `git diff --cached`.
"""

from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FORBIDDEN_DIRS = {".ankiauto", ".check", ".pytest_cache", "materials", "__pycache__", "dist", "build"}
FORBIDDEN_SUFFIXES = {".clixml", ".key", ".pem", ".pyc", ".apkg", ".csv", ".db"}
ALLOWED_FAKE_TEST_SECRET = "oc_sk_unit_test_secret_should_never_leak"
TEXT_SUFFIXES = {".py", ".md", ".toml", ".example", ".yml", ".yaml", ".txt", ".cmd", ".bat", ".ps1", ".css", ".html", ".js", ".json", ".svg", ""}
SECRET_PATTERNS = {
    "provider-token-shape": re.compile(r"\b(?:oc_sk_|sk-|sk_live_|sk_test_)[A-Za-z0-9_-]{16,}"),
    "authorization-header": re.compile(r"Bearer\s+[A-Za-z0-9._-]{24,}"),
    "local-user-path": re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+[A-Za-z0-9._-]+"),
}


def main() -> int:
    problems: list[str] = []
    try:
        listed = subprocess.check_output(
            ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
            cwd=ROOT,
            stderr=subprocess.DEVNULL,
        ).decode("utf-8")
        paths = sorted(ROOT / relative for relative in listed.split("\0") if relative)
    except (OSError, subprocess.CalledProcessError, UnicodeDecodeError):
        # Public zip/source snapshots have no .git; scan the whole extracted tree.
        paths = sorted(ROOT.rglob("*"))
    for path in paths:
        rel = path.relative_to(ROOT)
        if any(part in FORBIDDEN_DIRS for part in rel.parts):
            if path.is_dir():
                problems.append(f"local-only directory: {rel.as_posix()}")
            else:
                problems.append(f"file inside local-only directory: {rel.as_posix()}")
            continue
        if not path.is_file():
            continue
        if path.name == "ankiauto.toml" or path.name == ".env" or path.name.startswith(".env."):
            problems.append(f"local config/environment file: {rel.as_posix()}")
        if any(part.startswith("pytest-cache-files-") for part in rel.parts):
            problems.append(f"pytest temp directory: {rel.as_posix()}")
        if path.suffix.lower() in FORBIDDEN_SUFFIXES:
            problems.append(f"local-only artifact: {rel.as_posix()}")
        if rel.as_posix() == "tools/check_public.py" or path.suffix.lower() not in TEXT_SUFFIXES:
            continue
        try:
            text = path.read_text(encoding="utf-8-sig")
        except (UnicodeDecodeError, OSError):
            continue
        if rel.as_posix() == "tests/test_web.py":
            text = text.replace(ALLOWED_FAKE_TEST_SECRET, "<deliberate-fake-test-token>")
        for number, line in enumerate(text.splitlines(), 1):
            for name, pattern in SECRET_PATTERNS.items():
                if pattern.search(line):
                    problems.append(f"{name}: {rel.as_posix()}:{number}")
    if problems:
        print("public-tree check failed:", file=sys.stderr)
        for problem in problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    print("public-tree check passed: no personal config, local artifacts, or secret shapes found")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
