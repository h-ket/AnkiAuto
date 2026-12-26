"""Tests for deterministic source checks and the optional second-pass review."""

from __future__ import annotations

import io
import json
import sqlite3
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from pathlib import Path

import pytest

from ankiauto import review, service, web as web_module
from ankiauto.llm import LLMError
from ankiauto.models import Card, Chunk
from ankiauto.profiles import PROFILES
from ankiauto.review import audit_chunk, interpret_audit
from ankiauto.web import AnkiAutoHTTPServer

POLITICS = PROFILES["politics"]
TOKEN = "audit-web-test-token"


def _card(kind: str, front: str, back: str, evidence: str, tags: list[str] | None = None) -> Card:
    card = Card(kind=kind, front=front, back=back, evidence=evidence, tags=tags or ["测试"])
    card.source, card.chunk = "p.md", 0
    return card


def test_default_politics_profile_enforces_original_verbatim():
    assert "original_verbatim" in POLITICS.validators


def test_audit_chunk_builds_request_and_parses_results(monkeypatch):
    captured = {}

    def fake_chat(cfg, system, user):
        captured.update(cfg=cfg, system=system, user=user)
        return json.dumps({"results": [{"id": "a0", "verdict": "ok", "issues": []}]})

    monkeypatch.setattr(review, "chat", fake_chat)
    card = _card("quote", "社会存在决定{{c1::社会意识}}。", "", "社会存在决定社会意识。")
    items = [{"id": "a0", "origin": "accepted", "card": card, "reason": None}]
    cfg = {"model": "m", "temperature": 0.2, "base_url": "http://x", "api_key": "k"}
    results = audit_chunk(cfg, POLITICS, "社会存在决定社会意识。", items)
    assert results == [{"id": "a0", "verdict": "ok", "issues": []}]
    assert captured["cfg"]["temperature"] == 0.0
    assert captured["cfg"]["model"] == "m"
    assert "思政" in captured["system"] and "逐字" in captured["system"]
    assert "<source>\n社会存在决定社会意识。\n</source>" in captured["user"]
    assert '"id": "a0"' in captured["user"]
    assert "{{c1::社会意识}}" in captured["user"]

    monkeypatch.setattr(review, "chat", lambda cfg, system, user: '{"values": []}')
    with pytest.raises(LLMError):
        audit_chunk(cfg, POLITICS, "原文", items)


def test_interpret_audit_accepts_only_revalidated_fixes():
    text = "社会存在决定社会意识，社会意识对社会存在具有能动的反作用。"
    chunk = Chunk(text=text, source="p.md", index=0)
    good_quote = _card("quote", "社会存在决定{{c1::社会意识}}。", "", "社会存在决定社会意识。")
    rewritten = _card("quote", "社会存在决定{{c1::社会意识}}。", "", "社会存在决定社会意识。")
    # Simulate a malformed suggestion that would rewrite the source sentence.
    rewritten.front = "社会存在产生{{c1::社会意识}}。"
    bad_point = _card(
        "point",
        "两者关系如何？（2 点）",
        "①社会存在决定社会意识 ②社会意识反作用于社会存在",
        text,
    )
    items = [
        {"id": "a0", "origin": "accepted", "card": good_quote, "reason": None},
        {"id": "a1", "origin": "accepted", "card": rewritten, "reason": "evidence 不匹配"},
        {"id": "d2", "origin": "dropped", "card": bad_point, "reason": "point back is not verbatim from evidence"},
    ]
    raw = [
        {"id": "a0", "verdict": "ok"},
        {
            "id": "a1",
            "verdict": "fixed",
            "issues": ["原句被改写"],
            "fixed": {
                "kind": "quote",
                "front": "社会存在导致{{c1::社会意识}}。",
                "back": "",
                "evidence": "社会存在决定社会意识。",
                "tags": ["建议"],
            },
        },
        {
            "id": "d2",
            "verdict": "fixed",
            "issues": ["第二点改写了原文"],
            "fixed": {
                "kind": "point",
                "front": "社会存在和社会意识的关系？（2 点）",
                "back": "①社会存在决定社会意识 ②社会意识对社会存在具有能动的反作用",
                "evidence": text,
                "tags": ["修复"],
            },
        },
    ]
    interpreted = interpret_audit(raw, items, POLITICS, chunk)
    assert interpreted["confirmed"] == 1
    assert interpreted["unresolved"] == 1
    by_id = {item["id"]: item for item in interpreted["items"]}
    assert set(by_id) == {"a1", "d2"}
    assert by_id["a1"]["status"] == "unresolved"
    assert any("未通过原文校验" in issue for issue in by_id["a1"]["issues"])
    assert by_id["d2"]["status"] == "suggested"
    assert by_id["d2"]["suggestion"]["back"].startswith("①社会存在决定社会意识 ②")
    assert by_id["d2"]["suggestion"]["tags"] == ["修复"]

    # Missing replies and an "ok" verdict on a dropped card cannot resurrect bad content.
    raw2 = [{"id": "d2", "verdict": "ok"}, {"id": "a0", "verdict": "ok"}]
    interpreted2 = interpret_audit(raw2, items, POLITICS, chunk)
    by_id2 = {item["id"]: item for item in interpreted2["items"]}
    assert by_id2["a1"]["status"] == "unresolved"
    assert by_id2["d2"]["status"] == "unresolved"
    assert any("首轮校验未通过" in issue for issue in by_id2["d2"]["issues"])


def _request(base: str, path: str, *, method: str = "GET", data: bytes | None = None, headers: dict | None = None):
    request = urllib.request.Request(base + path, data=data, method=method, headers=headers or {})
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, {k.lower(): v for k, v in response.headers.items()}, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {k.lower(): v for k, v in exc.headers.items()}, exc.read()


def _auth() -> dict[str, str]:
    return {"X-AnkiAuto-Token": TOKEN}


def _json(base: str, path: str, payload: dict | None = None, method: str | None = None):
    headers = _auth()
    if payload is not None:
        headers["Content-Type"] = "application/json; charset=utf-8"
        data = json.dumps(payload).encode("utf-8")
        method = method or "POST"
    else:
        data = None
        method = method or "GET"
    return _request(base, path, method=method, data=data, headers=headers)


def test_web_second_pass_reviews_dropped_card_and_rebuilds_outputs(tmp_path, monkeypatch):
    monkeypatch.setenv("ANKIAUTO_API_KEY", "dummy-review-key")
    monkeypatch.setattr("ankiauto.config.config_path", lambda: tmp_path / "absent-user-config.toml")
    source_text = "社会存在决定社会意识，社会意识对社会存在具有能动的反作用。"
    generated = [
        Card(kind="quote", front="社会存在决定{{c1::社会意识}}。", back="", tags=["原文"], evidence="社会存在决定社会意识。"),
        Card(
            kind="quote",
            front="社会意识对社会存在具有{{c1::能动的反作用}}。",
            back="",
            tags=["低价值示例"],
            evidence="社会意识对社会存在具有能动的反作用。",
        ),
        Card(kind="quote", front="社会存在决定{{c1::社会意识}}。", back="", tags=["重复"], evidence="社会存在决定社会意识。"),
        Card(
            kind="point",
            front="社会存在和社会意识的关系？（2 点）",
            back="①社会存在决定社会意识 ②社会意识反作用于社会存在",
            tags=["待修复"],
            evidence=source_text,
        ),
    ]

    def fake_generate(cfg, chunk):
        return [Card(**{**card.__dict__, "tags": list(card.tags), "fields": dict(card.fields)}) for card in generated], {}

    monkeypatch.setattr(service, "generate_politics_chunk", fake_generate)
    audit_calls: list[list[str]] = []

    def fake_audit(cfg, profile, chunk_text, items):
        audit_calls.append([item["id"] for item in items])
        results = []
        for item in items:
            if item["id"] == "a1":
                results.append({"id": "a1", "verdict": "drop", "issues": ["同义重复且记忆价值低，建议移除"]})
            elif item["id"].startswith("a"):
                results.append({"id": item["id"], "verdict": "ok", "issues": []})
            else:
                results.append(
                    {
                        "id": item["id"],
                        "verdict": "fixed",
                        "issues": ["第二点逐字改写，不符合原文"],
                        "fixed": {
                            "kind": "point",
                            "front": "社会存在和社会意识的关系？（2 点）",
                            "back": "①社会存在决定社会意识 ②社会意识对社会存在具有能动的反作用",
                            "evidence": source_text,
                            "tags": ["修复"],
                        },
                    }
                )
        return results

    monkeypatch.setattr(web_module, "audit_chunk", fake_audit)
    server = AnkiAutoHTTPServer(("127.0.0.1", 0), root=tmp_path / "app", token=TOKEN, quiet=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        status, _, body = _request(
            base,
            "/api/uploads?filename=politics.md",
            method="POST",
            data=source_text.encode("utf-8"),
            headers={**_auth(), "Content-Type": "application/octet-stream"},
        )
        assert status == 201
        upload_id = json.loads(body)["id"]
        status, _, body = _json(
            base,
            "/api/jobs",
        {"upload_ids": [upload_id], "profile": "politics", "format": "both", "mock": False, "staged_plan": False},
        )
        assert status == 202
        job_id = json.loads(body)["job_id"]
        snapshot = None
        deadline = time.time() + 8
        while time.time() < deadline:
            status, _, body = _json(base, f"/api/jobs/{job_id}")
            snapshot = json.loads(body)
            if snapshot["status"] in ("succeeded", "partial", "failed"):
                break
            time.sleep(0.03)
        assert snapshot["status"] == "succeeded", snapshot
        assert snapshot["audit"]["status"] == "idle"
        result = json.loads(_json(base, f"/api/jobs/{job_id}/result")[2])
        assert result["summary"]["accepted"] == 2
        assert result["summary"]["dropped"] == 2
        reasons = [drop["reason"] for drop in result["dropped"]]
        assert any("duplicate" in reason for reason in reasons)
        assert any("verbatim" in reason for reason in reasons)
        status, _, body = _json(base, f"/api/jobs/{job_id}/audit", {"force": False})
        assert status == 202
        deadline = time.time() + 8
        audit = None
        while time.time() < deadline:
            status, _, body = _json(base, f"/api/jobs/{job_id}")
            snapshot = json.loads(body)
            audit = snapshot["audit"]
            if audit["status"] in ("done", "failed"):
                break
            time.sleep(0.03)
        assert audit["status"] == "done", audit
        assert audit_calls == [["a0", "a1", "d0"]], "duplicate drops are skipped; accepted + repairable drop are reviewed together"
        assert audit["summary"] == {
            "checked": 3,
            "confirmed": 1,
            "suggested": 2,
            "filtered": 0,
            "unresolved": 0,
            "applied": 0,
            "failed_groups": 0,
        }
        assert audit["completed"] == 1 and audit["total"] == 1
        assert len(audit["items"]) == 2
        by_id = {item["id"]: item for item in audit["items"]}
        assert by_id["a1"]["status"] == "drop_suggested" and by_id["a1"]["origin"] == "accepted"
        assert by_id["a1"]["suggestion"] is None
        assert by_id["d0"]["status"] == "suggested" and by_id["d0"]["origin"] == "dropped"
        assert by_id["d0"]["suggestion"]["back"].endswith("具有能动的反作用")
        # Repeated non-force call returns cached suggestions without another model call.
        status, _, body = _json(base, f"/api/jobs/{job_id}/audit", {"force": False})
        assert status == 200
        assert len(audit_calls) == 1

        # Quality removal is applied first, then the repaired card is promoted from dropped.
        status, _, body = _json(base, f"/api/jobs/{job_id}/audit/a1/accept", {})
        assert status == 200, json.loads(body).get("error")
        removed = json.loads(body)
        assert removed["result"]["summary"]["accepted"] == 1
        assert removed["result"]["summary"]["dropped"] == 3
        assert any("removed after second-pass review" in drop["reason"] for drop in removed["result"]["dropped"])
        assert removed["audit"]["summary"]["applied"] == 1
        item_a1 = next(i for i in removed["audit"]["items"] if i["id"] == "a1")
        assert item_a1["status"] == "accepted" and item_a1["resolution"] == "removed"

        # Accepting the fix must re-run validators and rebuild both download files.
        status, _, body = _json(base, f"/api/jobs/{job_id}/audit/d0/accept", {})
        assert status == 200, json.loads(body).get("error")
        accepted = json.loads(body)
        assert accepted["result"]["summary"]["accepted"] == 2
        assert accepted["result"]["summary"]["dropped"] == 2
        assert accepted["job"]["status"] == "succeeded"
        assert accepted["audit"]["summary"]["applied"] == 2
        assert next(i for i in accepted["audit"]["items"] if i["id"] == "d0")["status"] == "accepted"
        assert accepted["result"]["outputs"]
        status, headers, csv_bytes = _request(base, next(i["url"] for i in accepted["result"]["outputs"] if i["kind"] == "csv"), headers=_auth())
        assert status == 200
        csv_text = csv_bytes.decode("utf-8-sig")
        assert "具有能动的反作用" in csv_text and csv_text.count("\n") >= 3
        status, _, apkg_bytes = _request(base, next(i["url"] for i in accepted["result"]["outputs"] if i["kind"] == "apkg"), headers=_auth())
        assert status == 200 and apkg_bytes[:2] == b"PK"
        with zipfile.ZipFile(io.BytesIO(apkg_bytes)) as archive:
            db_bytes = archive.read("collection.anki2")
        db = sqlite3.connect(":memory:")
        try:
            db.deserialize(db_bytes)
            notes = db.execute("select count(*) from notes").fetchone()[0]
            cards = db.execute("select count(*) from cards").fetchone()[0]
            assert notes == 2 and cards == 2
        finally:
            db.close()
        # The accepted suggestion cannot be applied twice.
        status, _, body = _json(base, f"/api/jobs/{job_id}/audit/d0/accept", {})
        assert status == 409
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        server.cleanup()


def test_audit_action_gate_rejects_removing_last_accepted_card():
    text = "社会存在决定社会意识。"
    card = _card("quote", "社会存在决定{{c1::社会意识}}。", "", text)
    chunk = Chunk(text=text, source=card.source, index=0, heading="")
    item = {"id": "a0", "status": "drop_suggested", "issues": ["低价值"]}
    ref = {"origin": "accepted", "card": card, "drop": None, "chunk": chunk}
    with pytest.raises(review.AuditAcceptError, match="最后一张"):
        review.apply_audit_action(item, ref, POLITICS, [card], [])
    # A failed gate never mutates caller-owned deck lists.
    accepted = [card]
    with pytest.raises(review.AuditAcceptError):
        review.apply_audit_action(item, ref, POLITICS, accepted, [])
    assert accepted == [card]


def test_web_audit_auto_filters_invalid_fixes_and_accepts_all_valid_actions(tmp_path, monkeypatch):
    monkeypatch.setenv("ANKIAUTO_API_KEY", "dummy-review-key")
    monkeypatch.setattr("ankiauto.config.config_path", lambda: tmp_path / "absent.toml")
    source_text = "社会存在决定社会意识，社会意识对社会存在具有能动的反作用。"
    sentence1 = "社会存在决定社会意识。"
    sentence2 = "社会意识对社会存在具有能动的反作用。"
    generated = [
        _card("quote", "社会存在决定{{c1::社会意识}}。", "", sentence1),
        _card("quote", "社会意识对社会存在具有{{c1::能动的反作用}}。", "", sentence2),
        _card(
            "point", "社会存在和社会意识的关系？（2 点）",
            "①社会存在决定社会意识 ②社会意识决定社会存在", source_text,
        ),
    ]

    def fake_generate(cfg, chunk):
        return [Card(**{**card.__dict__, "tags": list(card.tags), "fields": dict(card.fields)}) for card in generated], {}

    def fake_audit(cfg, profile, chunk_text, items):
        results = []
        for item in items:
            if item["id"] == "a0":
                results.append({"id": "a0", "verdict": "fixed", "issues": ["调整到另一原文句"], "fixed": {
                    "kind": "quote", "front": "社会意识对社会存在具有{{c1::能动的反作用}}。", "back": "",
                    "evidence": sentence2, "tags": ["修复"],
                }})
            elif item["id"] == "a1":
                results.append({"id": "a1", "verdict": "drop", "issues": ["低价值"]})
            else:
                results.append({"id": item["id"], "verdict": "fixed", "issues": ["第二点不是原文"], "fixed": {
                    "kind": "point", "front": "社会存在和社会意识的关系？（2 点）",
                    "back": "①社会存在决定社会意识 ②社会意识对社会存在具有能动的反作用",
                    "evidence": source_text, "tags": ["修复"],
                }})
        return results

    monkeypatch.setattr(service, "generate_politics_chunk", fake_generate)
    monkeypatch.setattr(web_module, "audit_chunk", fake_audit)
    server = AnkiAutoHTTPServer(("127.0.0.1", 0), root=tmp_path / "app", token=TOKEN, quiet=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        status, _, body = _request(
            base, "/api/uploads?filename=audit-all.md", method="POST", data=source_text.encode("utf-8"),
            headers={**_auth(), "Content-Type": "application/octet-stream"},
        )
        assert status == 201
        upload_id = json.loads(body)["id"]
        status, _, body = _json(base, "/api/jobs", {
            "upload_ids": [upload_id], "profile": "politics", "format": "both", "mock": False, "staged_plan": False,
        })
        assert status == 202
        job_id = json.loads(body)["job_id"]
        deadline = time.time() + 8
        while time.time() < deadline:
            snap = json.loads(_json(base, f"/api/jobs/{job_id}")[2])
            if snap["status"] in ("succeeded", "partial", "failed"):
                break
            time.sleep(0.03)
        assert snap["status"] == "succeeded"
        assert _json(base, f"/api/jobs/{job_id}/audit", {"force": False})[0] == 202
        deadline = time.time() + 8
        while time.time() < deadline:
            snap = json.loads(_json(base, f"/api/jobs/{job_id}")[2])
            audit = snap["audit"]
            if audit["status"] in ("done", "failed"):
                break
            time.sleep(0.03)
        assert audit["status"] == "done", audit
        by_id = {item["id"]: item for item in audit["items"]}
        # a0's fix would duplicate a1: it is not an actionable suggestion.
        assert by_id["a0"]["status"] == "filtered" and "重复" in by_id["a0"]["filter_reason"]
        assert by_id["a1"]["status"] == "drop_suggested" and by_id["d0"]["status"] == "suggested"
        assert audit["summary"]["suggested"] == 2 and audit["summary"]["filtered"] == 1
        # Hidden API attempts are rejected with the filtering reason.
        status, _, body = _json(base, f"/api/jobs/{job_id}/audit/a0/accept", {})
        assert status == 409 and "重复" in json.loads(body)["error"]
        # Explicitly kept item is excluded from bulk acceptance.
        status, _, body = _json(base, f"/api/jobs/{job_id}/audit/accept-all", {"exclude_ids": ["a1"]})
        assert status == 200, body
        first = json.loads(body)
        assert first["applied"] == 1 and first["result"]["summary"]["accepted"] == 3
        assert next(i for i in first["audit"]["items"] if i["id"] == "a1")["status"] == "drop_suggested"
        # Dropping a1 frees the duplicate; previously filtered a0 can now be offered again.
        status, _, body = _json(base, f"/api/jobs/{job_id}/audit/accept-all", {})
        second = json.loads(body)
        assert status == 200 and second["applied"] == 1 and second["result"]["summary"]["accepted"] == 2
        second_items = {item["id"]: item for item in second["audit"]["items"]}
        assert second_items["a1"]["status"] == "accepted" and second_items["d0"]["status"] == "accepted"
        assert second_items["a0"]["status"] == "suggested"
        status, _, body = _json(base, f"/api/jobs/{job_id}/audit/accept-all", {})
        third = json.loads(body)
        assert status == 200 and third["applied"] == 1
        assert third["audit"]["summary"]["suggested"] == 0 and third["audit"]["summary"]["applied"] == 3
        assert third["result"]["summary"]["accepted"] == 2
        outputs = third["result"]["outputs"]
        status, _, csv_bytes = _request(base, next(i["url"] for i in outputs if i["kind"] == "csv"), headers=_auth())
        assert status == 200 and "能动的反作用" in csv_bytes.decode("utf-8-sig")
        status, _, body = _json(base, f"/api/jobs/{job_id}/audit/accept-all", {})
        assert status == 200 and json.loads(body)["applied"] == 0
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        server.cleanup()


def test_web_audit_rejects_mock_and_non_politics(tmp_path, monkeypatch):
    monkeypatch.setenv("ANKIAUTO_API_KEY", "dummy-review-key")
    monkeypatch.setattr("ankiauto.config.config_path", lambda: tmp_path / "absent-user-config.toml")
    server = AnkiAutoHTTPServer(("127.0.0.1", 0), root=tmp_path / "app", token=TOKEN, quiet=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        status, _, body = _request(
            base,
            "/api/uploads?filename=sample.md",
            method="POST",
            data="高斯定理是静电场的基本定理之一。".encode("utf-8"),
            headers={**_auth(), "Content-Type": "application/octet-stream"},
        )
        upload_id = json.loads(body)["id"]
        status, _, body = _json(
            base,
            "/api/jobs",
            {"upload_ids": [upload_id], "profile": "stem", "mock": True, "format": "apkg"},
        )
        job_id = json.loads(body)["job_id"]
        deadline = time.time() + 8
        while time.time() < deadline:
            snapshot = json.loads(_json(base, f"/api/jobs/{job_id}")[2])
            if snapshot["status"] in ("succeeded", "partial", "failed"):
                break
            time.sleep(0.03)
        assert snapshot["status"] == "succeeded"
        status, _, body = _json(base, f"/api/jobs/{job_id}/audit", {"force": False})
        assert status == 400 and "思政" in json.loads(body)["error"]

        # Politics mock job is rejected before any model call is attempted.
        status, _, body = _json(
            base,
            "/api/jobs",
            {"upload_ids": [upload_id], "profile": "politics", "mock": True, "format": "apkg"},
        )
        politics_job = json.loads(body)["job_id"]
        deadline = time.time() + 8
        while time.time() < deadline:
            snap = json.loads(_json(base, f"/api/jobs/{politics_job}")[2])
            if snap["status"] in ("succeeded", "partial", "failed"):
                break
            time.sleep(0.03)
        status, _, body = _json(base, f"/api/jobs/{politics_job}/audit", {"force": False})
        assert status == 400 and "离线演示" in json.loads(body)["error"]
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        server.cleanup()
