"""Tests para expertos.llm.ClaudeClient (R2 de fase 05), con un cliente Anthropic falso."""

import sqlite3
from pathlib import Path
from types import SimpleNamespace
from typing import Literal
from unittest.mock import Mock

import anthropic
import httpx2
import pytest
from pydantic import BaseModel

from expertos.llm import ClaudeClient, LLMOutputError


class Verdict(BaseModel):
    verdict: Literal["supported", "not_supported"]
    reason: str


def _response(text: str, stop_reason: str = "end_turn", input_tokens: int = 10, output_tokens: int = 5):
    return SimpleNamespace(
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        stop_reason=stop_reason,
        stop_details=None,
        usage=SimpleNamespace(input_tokens=input_tokens, output_tokens=output_tokens),
    )


def _status_error(cls: type[anthropic.APIStatusError], status: int) -> anthropic.APIStatusError:
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    return cls(f"{status}", response=httpx2.Response(status, request=request), body=None)


class _FakeMessages:
    def __init__(self, results: list) -> None:
        self._results = list(results)
        self.calls: list[dict] = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        item = self._results.pop(0)
        if isinstance(item, BaseException):
            raise item
        return item


def _client(tmp_path: Path, results: list, **kwargs) -> tuple[ClaudeClient, _FakeMessages]:
    fake = SimpleNamespace(messages=_FakeMessages(results))
    client = ClaudeClient(
        api_key="fake-key", model="claude-test", rpm=60, db_path=tmp_path / "x.db", client=fake, **kwargs
    )
    client._sleep = Mock()  # type: ignore[method-assign]
    return client, fake.messages


def _rows(tmp_path: Path) -> list[tuple]:
    conn = sqlite3.connect(tmp_path / "x.db")
    return conn.execute("SELECT provider, model, input_tokens, output_tokens, ok, context FROM llm_calls ORDER BY id").fetchall()


def test_valid_json_returns_instance_and_logs_row(tmp_path: Path) -> None:
    client, _ = _client(tmp_path, [_response('{"verdict": "supported", "reason": "r"}', input_tokens=7, output_tokens=3)])

    result = client.complete_json("sys", "user", Verdict, context={"task": "t"})

    assert result == Verdict(verdict="supported", reason="r")
    assert _rows(tmp_path) == [("anthropic", "claude-test", 7, 3, 1, '{"task": "t"}')]


def test_schema_travels_in_output_config_and_effort_only_when_set(tmp_path: Path) -> None:
    ok = '{"verdict": "supported", "reason": "r"}'
    client, calls = _client(tmp_path, [_response(ok)])
    client.complete_json("sys", "user", Verdict)
    client_e, calls_e = _client(tmp_path, [_response(ok)], effort="low")
    client_e.complete_json("sys", "user", Verdict)

    fmt = calls.calls[0]["output_config"]["format"]
    assert fmt["type"] == "json_schema"
    assert set(fmt["schema"]["properties"]) == {"verdict", "reason"}
    assert "effort" not in calls.calls[0]["output_config"]
    assert calls_e.calls[0]["output_config"]["effort"] == "low"
    assert calls.calls[0]["system"] == "sys"


@pytest.mark.parametrize("stop_reason", ["max_tokens", "refusal"])
def test_truncation_or_refusal_raises_without_retry(tmp_path: Path, stop_reason: str) -> None:
    client, calls = _client(tmp_path, [_response('{"verdict": "supp', stop_reason=stop_reason)])

    with pytest.raises(LLMOutputError, match="max_tokens" if stop_reason == "max_tokens" else "rechazo"):
        client.complete_json("sys", "user", Verdict)

    assert len(calls.calls) == 1
    assert [r[4] for r in _rows(tmp_path)] == [0]


@pytest.mark.parametrize(
    "error",
    [
        _status_error(anthropic.RateLimitError, 429),
        _status_error(anthropic.InternalServerError, 529),
        anthropic.APITimeoutError(httpx2.Request("POST", "https://api.anthropic.com/v1/messages")),
    ],
)
def test_retryable_errors_retry_and_log_each_attempt(tmp_path: Path, error: Exception) -> None:
    client, calls = _client(tmp_path, [error, _response('{"verdict": "not_supported", "reason": "r"}')])

    client.complete_json("sys", "user", Verdict)

    assert len(calls.calls) == 2
    assert [r[4] for r in _rows(tmp_path)] == [0, 1]


def test_400_raises_immediately(tmp_path: Path) -> None:
    client, calls = _client(tmp_path, [_status_error(anthropic.BadRequestError, 400)])

    with pytest.raises(anthropic.BadRequestError):
        client.complete_json("sys", "user", Verdict)

    assert len(calls.calls) == 1
