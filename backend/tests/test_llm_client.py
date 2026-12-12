"""Unit tests for the LLM client. No network: all HTTP is served by httpx.MockTransport."""

import json

import httpx
import pytest

from app.config import Settings
from app.llm.client import LLMClient, LLMError, parse_json_object


def make_settings(tmp_path, **kw) -> Settings:
    base = dict(
        llm_api_key="test-key",
        llm_base_url="https://example.test/api/v1",
        llm_model="primary",
        llm_fallback_models="backup",
        llm_max_retries=2,
        data_dir=tmp_path,
    )
    base.update(kw)
    return Settings(_env_file=None, **base)


def ok(content="hello", model="primary", cost=0.0001):
    return httpx.Response(200, json={
        "model": model,
        "choices": [{"message": {"content": content}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 10, "completion_tokens": 3, "cost": cost,
                  "completion_tokens_details": {"reasoning_tokens": 0}},
    })


def client_with(handler, tmp_path, **kw):
    return LLMClient(make_settings(tmp_path, **kw), transport=httpx.MockTransport(handler),
                     sleep=lambda s: None)


def test_missing_key_raises(tmp_path):
    with pytest.raises(LLMError, match="LLM_API_KEY"):
        LLMClient(make_settings(tmp_path, llm_api_key=""))


def test_success_and_request_body(tmp_path):
    seen = {}

    def handler(req):
        seen["body"] = json.loads(req.content)
        seen["auth"] = req.headers["authorization"]
        return ok("مرحبا")

    with client_with(handler, tmp_path) as c:
        r = c.chat([{"role": "user", "content": "hi"}], reasoning=True, json_mode=True)
    assert r.content == "مرحبا"
    assert seen["auth"] == "Bearer test-key"
    assert seen["body"]["model"] == "primary"
    assert seen["body"]["reasoning"] == {"enabled": True}
    assert seen["body"]["response_format"] == {"type": "json_object"}


def test_retries_on_429_then_succeeds(tmp_path):
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(429, json={"error": {"message": "busy"}}) if calls["n"] < 3 else ok()

    with client_with(handler, tmp_path) as c:
        assert c.chat([{"role": "user", "content": "x"}]).content == "hello"
    assert calls["n"] == 3


def test_falls_back_to_backup_model(tmp_path):
    def handler(req):
        model = json.loads(req.content)["model"]
        return httpx.Response(503) if model == "primary" else ok(model="backup")

    with client_with(handler, tmp_path) as c:
        assert c.chat([{"role": "user", "content": "x"}]).model == "backup"


def test_empty_reply_is_retried(tmp_path):
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return ok(content="") if calls["n"] == 1 else ok("done")

    with client_with(handler, tmp_path) as c:
        assert c.chat([{"role": "user", "content": "x"}]).content == "done"


def test_auth_error_fails_without_retry(tmp_path):
    calls = {"n": 0}

    def handler(req):
        calls["n"] += 1
        return httpx.Response(401, json={"error": {"message": "invalid key"}})

    with client_with(handler, tmp_path) as c, pytest.raises(LLMError, match="invalid key"):
        c.chat([{"role": "user", "content": "x"}])
    assert calls["n"] == 2  # one call per model (primary + backup), no retries


def test_usage_is_logged(tmp_path):
    with client_with(lambda req: ok(cost=0.0005), tmp_path) as c:
        c.chat([{"role": "user", "content": "x"}], purpose="unit-test")
    record = json.loads((tmp_path / "llm_usage.jsonl").read_text(encoding="utf-8").strip())
    assert record["purpose"] == "unit-test"
    assert record["cost_usd"] == 0.0005
    assert record["prompt_tokens"] == 10


def test_chat_json_repairs_bad_json(tmp_path):
    replies = iter(["sure! here it is: {broken", '{"total": 42}'])
    with client_with(lambda req: ok(next(replies)), tmp_path) as c:
        assert c.chat_json([{"role": "user", "content": "x"}]) == {"total": 42}


@pytest.mark.parametrize("text, expected", [
    ('{"a": 1}', {"a": 1}),
    ('```json\n{"a": 1}\n```', {"a": 1}),
    ('Result:\n{"a": {"b": [1, 2]}}\nThanks', {"a": {"b": [1, 2]}}),
])
def test_parse_json_object(text, expected):
    assert parse_json_object(text) == expected


@pytest.mark.parametrize("text", ["no json here", "[1, 2, 3]", "{not: valid}"])
def test_parse_json_object_rejects(text):
    with pytest.raises(ValueError):
        parse_json_object(text)
