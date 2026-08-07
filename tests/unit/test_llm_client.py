"""tests/unit/test_llm_client.py — 用 mock，不打真 API."""
from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from infra.llm import (
    LLMAuthError,
    LLMClient,
    LLMContentError,
    LLMRateLimitError,
    LLMServerError,
    LLMTimeoutError,
    reset_client,
    resolve_model,
)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("LLM_API_KEY", "test-key")
    monkeypatch.setenv("LLM_BASE_URL", "https://fake.example/v1")
    monkeypatch.setenv("LLM_MODEL", "test-default-model")
    monkeypatch.setenv("LLM_MAX_RETRIES", "2")
    monkeypatch.setenv("LLM_TIMEOUT", "5")
    monkeypatch.setenv("NF_PROJECT_ROOT", str(tmp_path))
    reset_client()
    yield
    reset_client()


def test_resolve_model_role_env(monkeypatch):
    monkeypatch.setenv("NF_MODEL_REVIEW", "role-model")
    assert resolve_model("review") == "role-model"


def test_resolve_model_fallback_to_default():
    assert resolve_model(None) == "test-default-model"


def test_resolve_model_override_wins(monkeypatch):
    monkeypatch.setenv("NF_MODEL_REVIEW", "role-model")
    assert resolve_model("review", override="explicit") == "explicit"


def test_missing_api_key_raises(monkeypatch):
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    reset_client()
    with pytest.raises(LLMAuthError):
        LLMClient()


def _make_response(content: str = "hi"):
    msg = MagicMock()
    msg.content = content
    msg.reasoning_content = ""
    choice = MagicMock()
    choice.message = msg
    choice.finish_reason = "stop"
    usage = MagicMock()
    usage.prompt_tokens = 10
    usage.completion_tokens = 5
    usage.total_tokens = 15
    resp = MagicMock()
    resp.choices = [choice]
    resp.usage = usage
    return resp


def test_complete_happy_path():
    client = LLMClient()
    with patch.object(client._openai.chat.completions, "create",
                      return_value=_make_response("hello world")):
        out = client.complete(prompt="ping", role="draft")
    assert out == "hello world"


def test_timeout_retried_then_bubbles():
    from openai import APITimeoutError as OAT
    client = LLMClient()
    with patch.object(client._openai.chat.completions, "create",
                      side_effect=OAT(request=MagicMock())) as m:
        with pytest.raises(LLMTimeoutError):
            client.complete(prompt="x")
    assert m.call_count == 2  # max_retries=2


def test_rate_limit_classified():
    from openai import RateLimitError
    client = LLMClient()
    err = RateLimitError("rate", response=MagicMock(status_code=429), body=None)
    with patch.object(client._openai.chat.completions, "create", side_effect=err):
        with pytest.raises(LLMRateLimitError):
            client.complete(prompt="x")


def test_auth_error_classified_and_not_retried():
    from openai import AuthenticationError
    client = LLMClient()
    err = AuthenticationError("bad", response=MagicMock(status_code=401), body=None)
    with patch.object(client._openai.chat.completions, "create", side_effect=err) as m:
        with pytest.raises(LLMAuthError):
            client.complete(prompt="x")
    assert m.call_count == 1  # 认证错误不重试


def test_bad_request_classified_and_not_retried():
    from openai import BadRequestError
    client = LLMClient()
    err = BadRequestError("bad", response=MagicMock(status_code=400), body=None)
    with patch.object(client._openai.chat.completions, "create", side_effect=err) as m:
        with pytest.raises(LLMContentError):
            client.complete(prompt="x")
    assert m.call_count == 1


def test_cost_ledger_written(tmp_path, monkeypatch):
    import json
    ledger = tmp_path / "_global" / "cost_ledger.jsonl"
    monkeypatch.setenv("NF_COST_LEDGER", str(ledger))
    client = LLMClient()
    with patch.object(client._openai.chat.completions, "create",
                      return_value=_make_response("ok")):
        client.complete(prompt="x", role="draft")
    assert ledger.exists()
    rec = json.loads(ledger.read_text(encoding="utf-8").strip())
    assert rec["success"] is True
    assert rec["prompt_tokens"] == 10
    assert rec["completion_tokens"] == 5
