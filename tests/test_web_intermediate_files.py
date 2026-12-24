from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

from ankiauto.web import AnkiAutoHTTPServer, Job

TOKEN = "intermediate-files-test-token"


def _request(base: str, path: str, *, token: bool = True):
    headers = {"X-AnkiAuto-Token": TOKEN} if token else {}
    request = urllib.request.Request(base + path, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, {key.lower(): value for key, value in response.headers.items()}, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, {key.lower(): value for key, value in exc.headers.items()}, exc.read()


def test_intermediate_file_preview_is_authenticated_json_and_blocks_binary(tmp_path, monkeypatch):
    monkeypatch.setenv("ANKIAUTO_API_KEY", "dummy-intermediate-file-test-key")
    monkeypatch.setattr("ankiauto.config.config_path", lambda: tmp_path / "absent-user-config.toml")
    root = tmp_path / "app"
    out = tmp_path / "out"
    out.mkdir(parents=True)
    guide = out / "测试_政治.学习地图.md"
    guide_text = '# 测试牌组 · 学习地图\n\n<script>alert("x")</script>\n\n## 原文依据\n- 要点：社会存在决定社会意识。\n'
    guide.write_text(guide_text, encoding="utf-8")
    binary = out / "测试_政治.apkg"
    binary.write_bytes(b"PK\x00not-utf8")
    server = AnkiAutoHTTPServer(("127.0.0.1", 0), root=root, token=TOKEN, quiet=True)
    job = Job("preview-job", profile="politics", fmt="apkg", mock=False, cfg={"provider": "openai", "model": "m"}, deck="测试")
    outputs = [
        {
            "index": 0, "name": guide.name, "kind": "md", "size": guide.stat().st_size,
            "url": "/api/jobs/preview-job/files/0", "role": "intermediate",
            "preview_url": "/api/jobs/preview-job/files/0/text",
        },
        {
            "index": 1, "name": binary.name, "kind": "apkg", "size": binary.stat().st_size,
            "url": "/api/jobs/preview-job/files/1",
        },
    ]
    job.status, job.phase = "succeeded", "done"
    job.result = {"summary": {"accepted": 1}, "cards": [], "dropped": [], "outputs": outputs, "failures": [], "study_map": None}
    job.outputs_meta = outputs
    job.file_paths = [guide, binary]
    server.jobs[job.id] = job
    thread = threading.Thread(target=server.serve_forever, kwargs={"poll_interval": 0.03}, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        status, _, result_body = _request(base, "/api/jobs/preview-job/result")
        assert status == 200
        result = json.loads(result_body)
        md, apkg = result["outputs"]
        assert md["role"] == "intermediate" and md["preview_url"] == "/api/jobs/preview-job/files/0/text"
        assert "role" not in apkg and "preview_url" not in apkg

        status, _, _ = _request(base, md["preview_url"], token=False)
        assert status == 401
        status, headers, body = _request(base, md["preview_url"])
        assert status == 200 and headers["content-type"].startswith("application/json")
        payload = json.loads(body)
        assert payload == {
            "name": guide.name, "kind": "md", "size": guide.stat().st_size,
            "role": "intermediate", "content": guide_text,
        }
        assert payload["content"].count("社会存在决定社会意识") == 1

        status, _, error = _request(base, "/api/jobs/preview-job/files/1/text")
        assert status == 415 and "不是可在页面预览的文本" in json.loads(error)["error"]
        status, _, _ = _request(base, "/api/jobs/preview-job/files/99/text")
        assert status == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
        server.cleanup()
