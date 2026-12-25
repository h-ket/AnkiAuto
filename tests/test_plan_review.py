from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

from ankiauto import service
from ankiauto.llm import LLMError
from ankiauto.models import Card, Chunk, KnowledgePoint, ChunkResult
from ankiauto.web import AnkiAutoHTTPServer, serialize_plan

ROOT = Path(__file__).resolve().parent.parent
TOKEN = "plan-review-test-token"
POINT_A = KnowledgePoint(id="p1", topic="保留考点", statement="社会存在决定社会意识", kind="point", importance="core", why="核心原理", route_reason="适合要点简答", evidence="社会存在决定社会意识", source="politics.md", chunk=0)
POINT_B = KnowledgePoint(id="p2", topic="待移除考点", statement="社会意识具有反作用", kind="point", importance="important", why="理解", route_reason="也能简答", evidence="社会意识具有反作用", source="politics.md", chunk=0)


def _req(base: str, path: str, *, method="GET", data=None, headers=None, token=True):
    merged = dict(headers or {})
    if token:
        merged["X-AnkiAuto-Token"] = TOKEN
    request = urllib.request.Request(base + path, data=data, method=method, headers=merged)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, dict(response.headers), response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, dict(exc.headers), exc.read()


def test_staged_web_job_generates_plan_then_only_selected_points_become_cards(tmp_path, monkeypatch):
    monkeypatch.setenv("ANKIAUTO_API_KEY", "dummy-staged-test-key")
    monkeypatch.setattr("ankiauto.config.config_path", lambda: tmp_path / "absent-user.toml")
    planned_points: list[list[KnowledgePoint]] = []
    card_calls: list[list[str]] = []

    def fake_plan(cfg, chunk):
        points = [POINT_A, POINT_B]
        planned_points.append(points)
        return points, [{"topic": "背景", "reason": "无考点"}], "唯物史观", "实践"

    def fake_cards(cfg, chunk, points):
        card_calls.append([point.id for point in points])
        return [Card(kind="point", front=f"人工选择的{point.topic}是什么？", back=point.statement, fields={"_kp_id": point.id, "_expected_kind": "point", "_kp_topic": point.topic, "_kp_importance": point.importance}) for point in points]

    monkeypatch.setattr(service, "plan_politics_chunk", fake_plan)
    monkeypatch.setattr(service, "write_planned_cards", fake_cards)
    monkeypatch.setattr(service, "validate_all", lambda cards, chunk, profile: (cards, []))
    root = tmp_path / "app"
    root.mkdir()
    server = AnkiAutoHTTPServer(("127.0.0.1", 0), root=root, token=TOKEN, quiet=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        status, _, raw = _req(base, "/api/uploads?filename=politics.md", method="POST", data="# 唯物史观\n\n社会存在决定社会意识，社会意识具有反作用。".encode("utf-8"), headers={"Content-Type": "application/octet-stream"})
        assert status == 201
        upload_id = json.loads(raw)["id"]
        payload = {"upload_ids": [upload_id], "profile": "politics", "format": "both", "mock": False, "no_cache": True}
        status, _, raw = _req(base, "/api/jobs", method="POST", data=json.dumps(payload).encode(), headers={"Content-Type": "application/json"})
        assert status == 202, raw
        job_id = json.loads(raw)["job_id"]
        deadline = time.time() + 8
        while time.time() < deadline:
            status, _, raw = _req(base, f"/api/jobs/{job_id}")
            snap = json.loads(raw)
            if snap["status"] in ("awaiting_review", "failed"):
                break
            time.sleep(0.03)
        assert snap["status"] == "awaiting_review", snap
        assert snap["plan_ready"] is True and snap["result_ready"] is False
        assert snap["stage"] == "plan"
        assert card_calls == []

        status, _, raw = _req(base, f"/api/jobs/{job_id}/plan")
        assert status == 200
        data = json.loads(raw)
        plan = data["plan"]
        assert plan["point_count"] == 2 and plan["sections"][0]["points"][0]["id"] == "p1"
        assert [output["name"] for output in data["files"]] == ["知识计划.md", "知识计划.json"]
        assert all(output["role"] == "intermediate" and output["preview_url"] for output in data["files"])
        status, _, raw = _req(base, data["files"][0]["preview_url"])
        assert status == 200 and "待确认" in json.loads(raw)["content"] and "保留考点" in json.loads(raw)["content"]
        status, _, raw = _req(base, data["files"][1]["preview_url"])
        assert status == 200 and json.loads(json.loads(raw)["content"])["sections"][0]["points"][0]["id"] == "p1"

        invalid = _req(base, f"/api/jobs/{job_id}/plan/approve", method="POST", data=json.dumps({"selections": [["not-in-plan"]]}).encode(), headers={"Content-Type": "application/json"})
        assert invalid[0] == 400
        status, _, raw = _req(base, f"/api/jobs/{job_id}/plan/approve", method="POST", data=json.dumps({"selections": [["p1"]]}).encode(), headers={"Content-Type": "application/json"})
        assert status == 202, raw
        deadline = time.time() + 8
        while time.time() < deadline:
            status, _, raw = _req(base, f"/api/jobs/{job_id}")
            snap = json.loads(raw)
            if snap["status"] in ("succeeded", "partial", "failed"):
                break
            time.sleep(0.03)
        assert snap["status"] == "succeeded", snap
        assert snap["stage"] == "cards"
        assert card_calls == [["p1"]]
        status, _, raw = _req(base, f"/api/jobs/{job_id}/result")
        result = json.loads(raw)
        assert len(result["cards"]) == 1 and result["cards"][0]["fields"]["_kp_id"] == "p1"
        assert result["summary"]["accepted"] == 1
        section = result["study_map"]["sections"][0]
        assert [point["id"] for point in section["points"]] == ["p1"]
        assert any(item["topic"] == "待移除考点" and "人工审核未选入" in item["reason"] for item in section["skipped"])
        names = [output["name"] for output in result["outputs"]]
        assert "知识计划.md" in names and "知识计划.json" in names and any(name.endswith(".学习地图.md") for name in names)
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        server.cleanup()


def test_failed_plan_chunk_can_be_retried_without_repeating_successful_requests(tmp_path, monkeypatch):
    monkeypatch.setenv("ANKIAUTO_API_KEY", "dummy-staged-test-key")
    monkeypatch.setattr("ankiauto.config.config_path", lambda: tmp_path / "absent-user.toml")
    attempts: list[str] = []
    card_attempts: list[str] = []

    def fake_plan(cfg, chunk):
        marker = "second" if "SECOND_MARKER" in chunk.text else "first"
        attempts.append(marker)
        if marker == "second" and attempts.count(marker) == 1:
            raise LLMError("HTTP 503 from model after retries", code="http_503")
        return [KnowledgePoint(
            id=f"p-{marker}", topic=f"{marker} topic", statement=f"{marker} statement",
            kind="point", importance="core", why="why", route_reason="route",
            evidence=f"{marker} statement", source=chunk.source, chunk=chunk.index,
        )], [], f"{marker} chunk", ""

    def fake_cards(cfg, chunk, points):
        marker = points[0].id.removeprefix("p-")
        card_attempts.append(marker)
        if marker == "second" and card_attempts.count(marker) == 1:
            raise LLMError("HTTP 503 while writing cards", code="http_503")
        return [Card(kind="point", front=f"{point.topic}是什么？", back=point.statement, fields={
            "_kp_id": point.id, "_expected_kind": "point", "_kp_topic": point.topic, "_kp_importance": point.importance,
        }) for point in points]

    monkeypatch.setattr(service, "plan_politics_chunk", fake_plan)
    monkeypatch.setattr(service, "write_planned_cards", fake_cards)
    monkeypatch.setattr(service, "validate_all", lambda cards, chunk, profile: (cards, []))
    root = tmp_path / "app"; root.mkdir()
    server = AnkiAutoHTTPServer(("127.0.0.1", 0), root=root, token=TOKEN, quiet=True)
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        text = "# first\n\nFIRST_MARKER " + "甲乙丙丁。" * 25 + "\n\n# second\n\nSECOND_MARKER " + "戊己庚辛。" * 25
        status, _, raw = _req(base, "/api/uploads?filename=retry.md", method="POST", data=text.encode("utf-8"), headers={"Content-Type": "application/octet-stream"})
        upload_id = json.loads(raw)["id"]
        status, _, raw = _req(base, "/api/jobs", method="POST", data=json.dumps({
            "upload_ids": [upload_id], "profile": "politics", "format": "apkg", "mock": False,
            "chunk_size": 200, "concurrency": 1, "staged_plan": True,
        }).encode(), headers={"Content-Type": "application/json"})
        assert status == 202
        job_id = json.loads(raw)["job_id"]
        deadline = time.time() + 8
        while time.time() < deadline:
            _, _, raw = _req(base, f"/api/jobs/{job_id}")
            snap = json.loads(raw)
            if snap["status"] == "awaiting_review" or snap["status"] == "failed":
                break
            time.sleep(0.03)
        assert snap["status"] == "awaiting_review" and snap["failed_chunks"] == 1, snap
        assert attempts == ["first", "second"]
        _, _, raw = _req(base, f"/api/jobs/{job_id}/plan")
        plan_data = json.loads(raw)
        assert plan_data["plan"]["failures"] == 1 and len(plan_data["plan"]["sections"]) == 1
        assert "503" in plan_data["plan"]["failure_details"][0]["error"]
        before = _req(base, f"/api/jobs/{job_id}/plan/approve", method="POST", data=json.dumps({"selections": [["p-first"], ["p-second"]]}).encode(), headers={"Content-Type": "application/json"})
        assert before[0] == 409
        status, _, raw = _req(base, f"/api/jobs/{job_id}/retry", method="POST", data=b"{}", headers={"Content-Type": "application/json"})
        assert status == 202, raw
        deadline = time.time() + 8
        while time.time() < deadline:
            _, _, raw = _req(base, f"/api/jobs/{job_id}")
            snap = json.loads(raw)
            if snap["status"] == "awaiting_review" and snap["failed_chunks"] == 0:
                break
            time.sleep(0.03)
        assert snap["status"] == "awaiting_review" and snap["failed_chunks"] == 0, snap
        assert attempts == ["first", "second", "second"]  # first successful chunk never requested again
        status, _, raw = _req(base, f"/api/jobs/{job_id}/plan")
        assert status == 200 and json.loads(raw)["plan"]["failures"] == 0
        status, _, raw = _req(base, f"/api/jobs/{job_id}/plan/approve", method="POST", data=json.dumps({"selections": [["p-first"], ["p-second"]]}).encode(), headers={"Content-Type": "application/json"})
        assert status == 202, raw
        deadline = time.time() + 8
        while time.time() < deadline:
            _, _, raw = _req(base, f"/api/jobs/{job_id}")
            snap = json.loads(raw)
            if snap["status"] in ("partial", "succeeded", "failed"):
                break
            time.sleep(0.03)
        assert snap["status"] == "partial" and snap["failed_chunks"] == 1, snap
        assert card_attempts == ["first", "second"]
        status, _, raw = _req(base, f"/api/jobs/{job_id}/retry", method="POST", data=b"{}", headers={"Content-Type": "application/json"})
        assert status == 202, raw
        deadline = time.time() + 8
        while time.time() < deadline:
            _, _, raw = _req(base, f"/api/jobs/{job_id}")
            snap = json.loads(raw)
            if snap["status"] in ("succeeded", "failed"):
                break
            time.sleep(0.03)
        assert snap["status"] == "succeeded", snap
        assert card_attempts == ["first", "second", "second"]
        _, _, raw = _req(base, f"/api/jobs/{job_id}/result")
        assert len(json.loads(raw)["cards"]) == 2
    finally:
        server.shutdown(); server.server_close(); thread.join(timeout=5); server.cleanup()


def test_staged_plan_and_cards_process_chunks_concurrently_with_cap(tmp_path, monkeypatch):
    lock = threading.Lock()
    active = {"plan": 0, "cards": 0}
    peak = {"plan": 0, "cards": 0}

    def fake_plan(cfg, chunk):
        with lock:
            active["plan"] += 1
            peak["plan"] = max(peak["plan"], active["plan"])
        try:
            time.sleep(0.08)
            ident = f"kp-{chunk.index}"
            return [KnowledgePoint(
                id=ident, topic=f"主题{ident}", statement=f"结论{ident}", kind="point",
                importance="core", why="值得", route_reason="简答", evidence=f"依据{ident}",
                source=chunk.source, chunk=chunk.index,
            )], [], f"章节{chunk.index}", ""
        finally:
            with lock:
                active["plan"] -= 1

    def fake_cards(cfg, chunk, points):
        with lock:
            active["cards"] += 1
            peak["cards"] = max(peak["cards"], active["cards"])
        try:
            time.sleep(0.08)
            return [Card(
                kind="point", front=f"{point.topic}是什么？", back=point.statement,
                fields={"_kp_id": point.id, "_expected_kind": "point"},
            ) for point in points]
        finally:
            with lock:
                active["cards"] -= 1

    monkeypatch.setattr(service, "plan_politics_chunk", fake_plan)
    monkeypatch.setattr(service, "write_planned_cards", fake_cards)
    monkeypatch.setattr(service, "validate_all", lambda cards, chunk, profile: (cards, []))
    source = tmp_path / "concurrent.md"
    source.write_text("\n\n".join(f"# 章节{i}\n\n" + "甲乙丙丁。" * 20 for i in range(5)), encoding="utf-8")
    cfg = {
        "provider": "openai", "model": "test-model", "base_url": "http://127.0.0.1:9/v1",
        "api_key": "dummy", "chunk_size": 150, "concurrency": 3, "timeout": 5,
    }
    plan = service.build_plan([source], cfg, cache_root=tmp_path / "cache", no_cache=True)
    assert len(plan.sections) == 5 and plan.failures == 0
    assert 2 <= peak["plan"] <= 3
    selections = [[f"kp-{section['chunk']}"] for section in plan.sections]
    outcome = service.build_cards_from_plan(
        plan, selections, cache_root=tmp_path / "cache", no_cache=True, output_dir=tmp_path / "out",
    )
    assert outcome.failures == 0 and len(outcome.accepted) == 5
    assert 2 <= peak["cards"] <= 3
