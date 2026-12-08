"""The model client, with `requests.post` replaced by a fake. No network."""

import sys
from pathlib import Path

import pytest
import requests

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import llm  # noqa: E402


class FakeResponse:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code = status
        self._payload = payload if payload is not None else {}
        self.text = text

    def json(self):
        return self._payload


@pytest.fixture
def post(monkeypatch):
    """Installs a fake requests.post fed from a script of responses or exceptions."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    monkeypatch.delenv("OZYN_MODEL", raising=False)
    monkeypatch.delenv("OZYN_FAST_MODEL", raising=False)
    monkeypatch.setattr(llm, "_sleep", lambda seconds: None)

    class Fake:
        script = []
        calls = []

    def fake_post(url, headers=None, json=None, timeout=None):
        Fake.calls.append({"url": url, "headers": headers, "body": json})
        item = Fake.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    monkeypatch.setattr(llm.requests, "post", fake_post)
    Fake.script, Fake.calls = [], []
    return Fake


def test_success_returns_json(post):
    post.script = [FakeResponse(200, {"content": [{"type": "text", "text": "hi"}]})]
    assert llm.create("sys", [{"role": "user", "content": "x"}]) == {"content": [{"type": "text", "text": "hi"}]}
    assert len(post.calls) == 1


def test_request_shape(post):
    post.script = [FakeResponse(200, {}), FakeResponse(200, {})]
    llm.create("sys", [{"role": "user", "content": "x"}], model="m1")
    plain = post.calls[0]
    assert plain["headers"]["x-api-key"] == "test-key"
    assert plain["headers"]["anthropic-version"] == "2023-06-01"
    assert plain["body"]["model"] == "m1"
    assert "tools" not in plain["body"] and "tool_choice" not in plain["body"]
    llm.create("sys", [], tools=[{"name": "t"}], tool_choice={"type": "tool", "name": "t"})
    with_tools = post.calls[1]["body"]
    assert with_tools["tools"] == [{"name": "t"}]
    assert with_tools["tool_choice"] == {"type": "tool", "name": "t"}
    assert with_tools["model"] == "claude-sonnet-5-5"


def test_retries_overloaded_then_succeeds(post):
    post.script = [FakeResponse(529, text="overloaded"), FakeResponse(200, {"ok": 1})]
    assert llm.create("s", []) == {"ok": 1}
    assert len(post.calls) == 2


def test_client_error_is_not_retried(post):
    post.script = [FakeResponse(400, text="bad request")]
    with pytest.raises(llm.LLMError, match="400"):
        llm.create("s", [])
    assert len(post.calls) == 1


def test_network_error_then_success(post):
    post.script = [requests.ConnectionError("down"), FakeResponse(200, {"ok": 1})]
    assert llm.create("s", []) == {"ok": 1}
    assert len(post.calls) == 2


def test_five_server_errors_give_up(post):
    post.script = [FakeResponse(500, text="boom") for _ in range(5)]
    with pytest.raises(llm.LLMError, match="500"):
        llm.create("s", [])
    assert len(post.calls) == 5


def test_no_sleep_after_the_last_attempt(post, monkeypatch):
    sleeps = []
    monkeypatch.setattr(llm, "_sleep", sleeps.append)
    post.script = [FakeResponse(500, text="boom") for _ in range(5)]
    with pytest.raises(llm.LLMError):
        llm.create("s", [])
    assert sleeps == [1, 2, 4, 8]


def test_missing_key_raises_before_http(post, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY")
    with pytest.raises(llm.LLMError, match="ANTHROPIC_API_KEY is not set"):
        llm.create("s", [])
    assert post.calls == []


def test_structured_returns_tool_input(post):
    post.script = [FakeResponse(200, {"content": [{"type": "text", "text": "ok"}, {"type": "tool_use", "input": {"a": 1}}]})]
    assert llm.structured("s", "p", "fill", "d", {"type": "object"}) == {"a": 1}
    body = post.calls[0]["body"]
    assert body["tool_choice"] == {"type": "auto", "disable_parallel_tool_use": True}  # forced choice is a 400 now
    assert "calling the fill tool" in body["system"]


def test_structured_without_tool_use_raises(post):
    post.script = [FakeResponse(200, {"content": [{"type": "text", "text": "no"}]})]
    with pytest.raises(llm.LLMError, match="fill"):
        llm.structured("s", "p", "fill", "d", {"type": "object"})


def test_text_joins_text_blocks(post):
    post.script = [FakeResponse(200, {"content": [{"type": "text", "text": "Hello "}, {"type": "tool_use", "input": {}}, {"type": "text", "text": "world "}]})]
    assert llm.text("s", "p") == "Hello world"
