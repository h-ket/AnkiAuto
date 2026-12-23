"""Configuration resolution: CLI flag > env var > ./ankiauto.toml > user config > preset."""

from __future__ import annotations

import os
import json
import re
import sys
from pathlib import Path

try:  # Python 3.11+
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - 3.10 fallback
    tomllib = None  # type: ignore[assignment]

PROVIDER_PRESETS: dict[str, dict[str, str]] = {
    # Any OpenAI-compatible endpoint works; these are just conveniences.
    "deepseek": {
        "base_url": "https://api.deepseek.com/v1",
        "model": "deepseek-chat",
        "key_env": "DEEPSEEK_API_KEY",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "key_env": "OPENAI_API_KEY",
    },
    "gemini": {
        # Google exposes an OpenAI-compatible endpoint; no SDK needed.
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai",
        "model": "gemini-2.0-flash",
        "key_env": "GEMINI_API_KEY",
    },
    "openrouter": {
        "base_url": "https://openrouter.ai/api/v1",
        "model": "",
        "key_env": "OPENROUTER_API_KEY",
    },
    "opencode-go": {
        # Subscription endpoint (OpenAI-compatible). The older /zen/go/v1 URL
        # is legacy; Go's models metadata points chat completions here. Model
        # ids are bare names such as deepseek-v4.1-flash, not opencode-go/<id>.
        "base_url": "https://opencode.ai/inference/go/openai/v1",
        "model": "deepseek-v4.1-flash",
        "key_env": "OPENCODE_API_KEY",
    },
    "ollama": {
        # The /v1 suffix is required; without it every request 404s.
        "base_url": "http://localhost:11434/v1",
        "model": "qwen2.5:7b",
        "key_env": "OLLAMA_API_KEY",
    },
}

DEFAULTS: dict[str, object] = {
    "provider": "deepseek",
    "model": "",
    "base_url": "",
    "api_key": "",
    "chunk_size": 3000,
    "temperature": 0.2,
    "timeout": 180,
    "max_retries": 3,
    "concurrency": 3,
}


def config_dir() -> Path:
    if os.name == "nt":
        root = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(root) / "ankiauto"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "ankiauto"


def config_path() -> Path:
    return config_dir() / "config.toml"


def _read_toml(path: Path) -> dict:
    if not path.exists() or tomllib is None:
        return {}
    try:
        with open(path, "rb") as fh:
            data = tomllib.load(fh)
    except Exception as exc:  # malformed config should not kill a build silently
        print(f"warning: ignoring {path}: {exc}", file=sys.stderr)
        return {}
    return {k: v for k, v in data.items() if isinstance(v, (str, int, float, bool))}


def load_config(cli: dict | None = None, project_dir: Path | None = None) -> dict:
    """Build the effective settings dict.

    `cli` holds only the flags the user actually passed (None means "not given").
    """
    cli = {k: v for k, v in (cli or {}).items() if v is not None}
    project_dir = project_dir or Path.cwd()

    merged: dict = dict(DEFAULTS)
    merged.update(_read_toml(project_dir / "ankiauto.toml"))
    merged.update(_read_toml(config_path()))
    merged.update(cli)

    provider = str(merged.get("provider") or "deepseek")
    preset = PROVIDER_PRESETS.get(provider, {})
    merged["provider"] = provider
    merged["base_url"] = merged.get("base_url") or preset.get("base_url", "")
    merged["model"] = merged.get("model") or preset.get("model", "")
    key_env = preset.get("key_env", "ANKIAUTO_API_KEY")
    merged["api_key"] = (
        merged.get("api_key")
        or os.environ.get("ANKIAUTO_API_KEY", "")
        or os.environ.get(key_env, "")
    )
    for numeric in ("chunk_size", "timeout", "max_retries", "concurrency"):
        merged[numeric] = int(merged[numeric])
    merged["temperature"] = float(merged["temperature"])
    return merged


def write_user_config(provider: str, values: dict) -> Path:
    """Persist a minimal user config; no secrets are written by `init`."""
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [f'provider = "{provider}"']
    for key in ("base_url", "model", "chunk_size"):
        value = values.get(key)
        if value in (None, ""):
            continue
        if isinstance(value, (int, float)):
            lines.append(f"{key} = {value}")
        else:
            lines.append(f'{key} = "{value}"')
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def update_config_file(path: Path, updates: dict[str, object]) -> Path:
    """Update scalar keys in an existing TOML file without touching other lines/comments.

    Only non-secret runtime settings are passed here by the local web UI. Unknown
    sections and user comments stay intact; missing keys are appended.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        text = ""
    lines = text.splitlines()

    def render(value: object) -> str:
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, (int, float)):
            return str(value)
        return json.dumps(str(value), ensure_ascii=False)

    for key, value in updates.items():
        if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", key):
            raise ValueError(f"invalid config key: {key!r}")
        replacement = f"{key} = {render(value)}"
        pattern = re.compile(rf"^\s*{re.escape(key)}\s*=")
        for index, line in enumerate(lines):
            if pattern.match(line):
                lines[index] = replacement
                break
        else:
            lines.append(replacement)
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")
    return path
