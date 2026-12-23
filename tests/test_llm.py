import io
import urllib.error

from ankiauto import llm


def _http_error(code: int, body: str) -> urllib.error.HTTPError:
    return urllib.error.HTTPError("http://x", code, "err", {}, io.BytesIO(body.encode()))


def test_400_drops_response_format_and_retries(monkeypatch):
    calls: list[dict] = []

    def fake_post(cfg, payload, timeout):
        calls.append(dict(payload))
        if len(calls) == 1:
            raise _http_error(400, '{"error":"无效参数: response_format"}')
        return {"choices": [{"message": {"content": '{"cards":[]}'}}]}

    monkeypatch.setattr(llm, "_post", fake_post)
    cfg = {"base_url": "http://x", "model": "m", "api_key": "k", "max_retries": 3, "timeout": 5}
    assert llm.chat(cfg, "sys", "user") == '{"cards":[]}'
    assert "response_format" in calls[0]
    assert "response_format" not in calls[1]


def test_401_is_not_retried(monkeypatch):
    calls = []

    def fake_post(cfg, payload, timeout):
        calls.append(1)
        raise _http_error(401, '{"error":"bad key"}')

    monkeypatch.setattr(llm, "_post", fake_post)
    cfg = {"base_url": "http://x", "model": "m", "api_key": "k", "max_retries": 3, "timeout": 5}
    try:
        llm.chat(cfg, "sys", "user")
    except llm.LLMError as exc:
        assert "401" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected LLMError")
    assert len(calls) == 1


def test_response_format_fallback_does_not_consume_the_only_retry(monkeypatch):
    calls: list[dict] = []

    def fake_post(cfg, payload, timeout):
        calls.append(dict(payload))
        if len(calls) == 1:
            raise _http_error(400, '{"error":"response_format is not supported"}')
        return {"choices": [{"message": {"content": '{"cards":[]}'}}]}

    monkeypatch.setattr(llm, "_post", fake_post)
    cfg = {"base_url": "http://x", "model": "m", "api_key": "k", "max_retries": 1, "timeout": 5}
    assert llm.chat(cfg, "sys", "user") == '{"cards":[]}'
    assert len(calls) == 2
    assert "response_format" in calls[0] and "response_format" not in calls[1]


def test_opencode_requests_identify_client_and_session():
    cfg = {"base_url": "https://opencode.ai/inference/go/openai/v1"}
    headers = llm.request_headers(cfg)
    assert headers["User-Agent"].startswith("AnkiAuto/")
    assert headers["User-Agent"] != "Python-urllib"
    assert headers["Accept"] == "application/json"
    # Stable for every request in one process, as Go's routing expects.
    assert headers["x-opencode-session"] == llm.request_headers(cfg)["x-opencode-session"]
    assert headers["x-opencode-session"].startswith("ankiauto-")

    other = llm.request_headers({"base_url": "https://api.deepseek.com/v1"})
    assert other["User-Agent"] == headers["User-Agent"]
    assert "x-opencode-session" not in other


def test_post_sends_identity_headers_and_bearer(monkeypatch):
    captured = {}

    class FakeResponse:
        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def read(self):
            return b'{"choices":[{"message":{"content":"{}"}}]}'

    def fake_urlopen(request, timeout):
        captured["request"] = request
        return FakeResponse()

    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen)
    cfg = {
        "base_url": "https://opencode.ai/inference/go/openai/v1",
        "model": "deepseek-v4.1-flash",
        "api_key": "oc_test",
        "timeout": 5,
    }
    assert llm._post(cfg, {"model": "m"}, 5)["choices"]
    request = captured["request"]
    assert request.full_url.endswith("/chat/completions")
    assert request.get_header("User-agent") == llm.USER_AGENT
    assert request.get_header("X-opencode-session") == llm.SESSION_ID
    assert request.get_header("Authorization") == "Bearer oc_test"
