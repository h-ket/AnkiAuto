"""Configuration resolution: CLI flag > env var > ./ankiauto.toml > user config > preset."""

from __future__ import annotations

import os
import json
import math
import re
import sys
from pathlib import Path

import tomllib


class ConfigError(ValueError):
    """A readable configuration value error (CLI exit code 2, HTTP 400)."""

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

CONFLICT_FIELDS = (
    "provider",
    "model",
    "base_url",
    "chunk_size",
    "temperature",
    "timeout",
    "max_retries",
    "concurrency",
)


def config_dir() -> Path:
    if os.name == "nt":
        root = os.environ.get("APPDATA") or str(Path.home() / "AppData" / "Roaming")
        return Path(root) / "ankiauto"
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "ankiauto"


def config_path() -> Path:
    return config_dir() / "config.toml"


def _read_toml(path: Path) -> dict:
    if not path.exists():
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

    user_values = _read_toml(config_path())
    project_values = _read_toml(project_dir / "ankiauto.toml")
    merged: dict = dict(DEFAULTS)
    # Lowest to highest precedence: defaults < user config < project config < CLI.
    merged.update(user_values)
    merged.update(project_values)
    merged.update(cli)

    conflicts = [
        key
        for key in CONFLICT_FIELDS
        if key not in cli
        and key in user_values
        and key in project_values
        and user_values[key] != project_values[key]
    ]
    warnings: list[str] = []
    if conflicts:
        warnings.append(
            "配置冲突：用户配置与项目 ankiauto.toml 的 "
            + "、".join(conflicts)
            + " 不一致；当前按项目配置优先，请清理其中一份。"
        )
        print(f"warning: {warnings[-1]}", file=sys.stderr)
    merged["config_warnings"] = warnings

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
    for numeric, minimum, maximum in (
        ("chunk_size", 1, 20000),
        ("timeout", 1, 600),
        ("max_retries", 1, 20),
        ("concurrency", 1, 8),
    ):
        raw = merged[numeric]
        try:
            if isinstance(raw, bool):
                raise ValueError
            value = int(raw)
        except (TypeError, ValueError) as exc:
            raise ConfigError(f"配置项 {numeric} 必须是整数") from exc
        if not minimum <= value <= maximum:
            raise ConfigError(f"配置项 {numeric} 需在 {minimum}–{maximum} 之间")
        merged[numeric] = value
    try:
        if isinstance(merged["temperature"], bool):
            raise ValueError
        temperature = float(merged["temperature"])
    except (TypeError, ValueError) as exc:
        raise ConfigError("配置项 temperature 必须是数字") from exc
    if not math.isfinite(temperature) or not 0 <= temperature <= 2:
        raise ConfigError("配置项 temperature 需在 0–2 之间")
    merged["temperature"] = temperature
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
