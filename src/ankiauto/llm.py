"""Minimal OpenAI-compatible chat client: stdlib only, retries, JSON output."""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid

from . import __version__
from .models import Card
from .profiles import Profile, model_instructions

MOCK_ENV = "ANKIAUTO_MOCK"
USER_AGENT = f"AnkiAuto/{__version__}"
# OpenCode Go asks clients to send one stable session id per conversation.
SESSION_ID = f"ankiauto-{uuid.uuid4()}"


class LLMError(RuntimeError):
    def __init__(self, message: str, code: str | None = None) -> None:
        super().__init__(message)
        self.code = code


def request_headers(cfg: dict) -> dict[str, str]:
    """Identify the client and carry the session id OpenCode Go requires.

    A generic HTTP-library User-Agent is rejected by OpenCode's edge with 403,
    and Go chat requests without x-opencode-session fail with 400.
    """
    headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if "opencode.ai" in str(cfg.get("base_url") or "").lower():
        headers["x-opencode-session"] = SESSION_ID
    return headers


def _post(cfg: dict, payload: dict, timeout: int) -> dict:
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = request_headers(cfg)
    headers["Content-Type"] = "application/json"
    if cfg.get("api_key"):
        headers["Authorization"] = f"Bearer {cfg['api_key']}"
    request = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def chat(cfg: dict, system: str, user: str) -> str:
    payload = {
        "model": cfg["model"],
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        "temperature": cfg.get("temperature", 0.2),
        "response_format": {"type": "json_object"},
    }
    retries = int(cfg.get("max_retries", 3))
    timeout = int(cfg.get("timeout", 180))
    last_error: Exception | None = None

    attempt = 0
    while attempt < retries:
        try:
            data = _post(cfg, payload, timeout)
            choice = data["choices"][0]
            content = choice["message"]["content"]
            if choice.get("finish_reason") == "length":
                raise LLMError("model output was truncated (finish_reason=length)", code="truncated")
            if not isinstance(content, str) or not content.strip():
                raise LLMError("model returned empty content", code="empty_response")
            return content
        except urllib.error.HTTPError as exc:
            detail = ""
            try:
                detail = exc.read().decode("utf-8", "replace")[:400]
            except Exception:
                pass
            # Some gateways reject response_format with a localised message, so
            # fall back on any 400 rather than pattern-matching the error text.
            if exc.code == 400 and "response_format" in payload:
                payload.pop("response_format", None)
                last_error = exc
                continue
            if exc.code in (408, 409, 429) or exc.code >= 500:
                last_error = exc
                attempt += 1
                time.sleep(min(2 ** attempt, 20))
                continue
            raise LLMError(f"HTTP {exc.code} from {cfg['base_url']}: {detail}", code=f"http_{exc.code}") from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            last_error = exc
            attempt += 1
            time.sleep(min(2 ** attempt, 20))
        except (KeyError, IndexError, json.JSONDecodeError) as exc:
            raise LLMError(f"unexpected response shape: {exc}", code="bad_shape") from exc
    raise LLMError(f"request failed after {retries} attempts: {last_error}", code="request_failed")


def _extract_json(text: str) -> dict:
    text = text.strip()
    fence = re.search(r"```(?:json)?\s*(.+?)```", text, re.S)
    if fence:
        text = fence.group(1)
    start, end = text.find("{"), text.rfind("}")
    if start == -1 or end <= start:
        raise LLMError(f"model returned no JSON object: {text[:200]!r}", code="invalid_json")
    try:
        return json.loads(text[start : end + 1])
    except json.JSONDecodeError as exc:
        raise LLMError(
            f"invalid JSON from model: {exc}; payload starts {text[start:start + 200]!r}", code="invalid_json"
        ) from exc


def _as_str(value) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value.strip()
    if isinstance(value, (int, float)):
        return str(value)
    return ""


def _as_tags(value) -> list[str]:
    if isinstance(value, str):
        return [t.strip() for t in re.split(r"[,;，；]", value) if t.strip()]
    if isinstance(value, list):
        return [str(t).strip() for t in value if str(t).strip()]
    return []


def _as_lines(value) -> list[str]:
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    if isinstance(value, str):
        return [item.strip() for item in re.split(r"[\n；;]+", value) if item.strip()]
    return []


def variant_fields(raw: dict) -> dict[str, str]:
    """Persist explicit grounding metadata for a transformed ``apply`` card."""
    if _as_str(raw.get("kind")).lower() != "apply" and not raw.get("operation"):
        return {}
    return {
        "_variant_operation": _as_str(raw.get("operation")),
        "_variant_basis": "\n".join(_as_lines(raw.get("basis"))),
        "_variant_answer_basis": "\n".join(_as_lines(raw.get("answer_basis"))),
    }


def to_cards(payload: dict, profile: Profile) -> list[Card]:
    raw_cards = payload.get("cards")
    if not isinstance(raw_cards, list):
        raise LLMError('model JSON has no "cards" list', code="bad_shape")
    cards: list[Card] = []
    for raw in raw_cards:
        if not isinstance(raw, dict):
            continue
        tags = _as_tags(raw.get("tags"))
        if profile.name == "lang":
            lemma = _as_str(raw.get("lemma"))
            if not lemma:
                continue
            cards.append(
                Card(
                    kind="vocab",
                    tags=tags,
                    fields={
                        "lemma": lemma,
                        "pos": _as_str(raw.get("pos")),
                        "reading": _as_str(raw.get("reading")),
                        "meaning": _as_str(raw.get("meaning")),
                        "example": _as_str(raw.get("example")),
                        "example_cloze": _as_str(raw.get("example_cloze")),
                        "collocation": _as_str(raw.get("collocation")),
                    },
                )
            )
            continue
        kind = _as_str(raw.get("kind")) or profile.kinds[0]
        front = _as_str(raw.get("front"))
        back = _as_str(raw.get("back"))
        if not front:
            continue
        cards.append(
            Card(
                kind=kind if kind in profile.kinds else profile.kinds[0],
                front=front,
                back=back,
                tags=tags,
                evidence=_as_str(raw.get("evidence")),
                fields=variant_fields(raw),
            )
        )
    return cards


def generate_cards(cfg: dict, profile: Profile, text: str) -> list[Card]:
    """One model call for one chunk. Returns raw cards; validation happens later."""
    if cfg.get("mock") or os.environ.get(MOCK_ENV) == "1":
        return mock_cards(profile, text)
    system = profile.prompt().rstrip() + "\n\n" + model_instructions(profile)
    content = chat(cfg, system, f"<notes>\n{text}\n</notes>")
    return to_cards(_extract_json(content), profile)


def mock_cards(profile: Profile, text: str) -> list[Card]:
    """Deterministic stand-in used by tests and `--mock` demos. Never calls the network.

    It reads the real text, so the same validators (including the verbatim check)
    apply to it as to a model response.
    """
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if profile.name == "lang":
        cards: list[Card] = []
        pattern = re.compile(r"^(?P<lemma>[A-Za-z][A-Za-z'-]+)\s+(?P<pos>[a-z]+\.)\s+(?P<meaning>\S.*)$")
        for line in lines:
            match = pattern.match(line)
            if not match:
                continue
            lemma = match.group("lemma")
            meaning = match.group("meaning")[:30]
            example = f"The {lemma} was noted in the margin."
            cards.append(
                Card(
                    kind="vocab",
                    tags=["mock"],
                    fields={
                        "lemma": lemma,
                        "pos": match.group("pos"),
                        "reading": "",
                        "meaning": meaning,
                        "example": example,
                        "example_cloze": f"The {{{{c1::{lemma}}}}} was noted in the margin.",
                        "collocation": f"{lemma} out",
                    },
                )
            )
        return cards

    sentences = [s.strip() for s in re.split(r"(?<=[。！？.!?])", " ".join(lines)) if len(s.strip()) > 8]
    cards = []
    if profile.name == "politics":
        lead = ("这是", "这一", "这个", "当", "但", "而", "如果", "因此", "所以", "由于")
        verb = re.compile(r"^(.{2,8}?)(?=决定|是|具有|包括|属于|构成|标志|适合|推动|阻碍|要求|体现)")
        for sentence in sentences[:6]:
            body = sentence.lstrip("，。；： ")
            changed = True
            while changed:
                changed = False
                for prefix in lead:
                    if body.startswith(prefix):
                        body = body[len(prefix) :]
                        changed = True
            match = verb.match(body)
            keyword = (match.group(1) if match else re.split(r"[，。；：,.;:]", body)[0][:6]).strip()
            if len(keyword) < 2 or keyword not in sentence:
                continue
            cards.append(
                Card(
                    kind="quote",
                    front=sentence.replace(keyword, f"{{{{c1::{keyword}}}}}", 1),
                    back="",
                    tags=["mock"],
                    evidence=sentence,
                )
            )
        return cards

    for sentence in sentences[:6]:
        if "是" in sentence:
            term, _, definition = sentence.partition("是")
            cards.append(
                Card(
                    kind="def",
                    front=f"{term.strip()}是什么？",
                    back=definition.strip().rstrip("。") or sentence,
                    tags=["mock"],
                    evidence=sentence,
                )
            )
    return cards
