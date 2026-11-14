"""Unit tests for TokenBudgetGuard and cumulative token tracking (Step 8.3, Invariant D9)."""

from __future__ import annotations

import pytest
from pydantic import BaseModel

from reqverify.llm.client import BudgetExceededError, CallMeta, LLMClient
from reqverify.llm.fake_client import FakeLLMClient
from reqverify.orchestrator.pipeline import TokenBudgetExceededError, TokenBudgetGuard


class _DummyOutput(BaseModel):
    answer: str


def test_budget_guard_permits_under_budget() -> None:
    """Allows normal LLM operations while cumulative token count stays below threshold."""
    fake = FakeLLMClient(run_id="run-budget-ok")
    fake.register_response(_DummyOutput, _DummyOutput(answer="ok"))

    # FakeLLMClient emits 100 input + 50 output = 150 tokens per call
    guard = TokenBudgetGuard(fake, max_tokens=500)

    out1, meta1 = guard.parse("sys", "u1", _DummyOutput)
    out2, meta2 = guard.parse("sys", "u2", _DummyOutput)

    assert out1.answer == "ok"
    assert out2.answer == "ok"
    assert meta1.input_tokens == 100
    assert meta2.output_tokens == 50
    assert guard.cumulative_input_tokens == 200
    assert guard.cumulative_output_tokens == 100
    assert guard.total_tokens == 300
    assert guard.remaining_tokens == 200


def test_budget_guard_raises_on_breach() -> None:
    """Raises TokenBudgetExceededError before dispatching once total tokens breach limit."""
    fake = FakeLLMClient(run_id="run-budget-breach")
    fake.register_response(_DummyOutput, _DummyOutput(answer="ok"))

    # Each call uses 150 tokens; limit=250 permits call 1 (0 -> 150) and call 2 (150 -> 300),
    # then blocks call 3 BEFORE invoking inner client.
    guard = TokenBudgetGuard(fake, max_tokens=250)

    guard.parse("sys", "call-1", _DummyOutput)
    assert guard.total_tokens == 150

    guard.parse("sys", "call-2", _DummyOutput)
    assert guard.total_tokens == 300

    calls_before_breach = len(fake.call_history)
    assert calls_before_breach == 2

    with pytest.raises(TokenBudgetExceededError, match="Token budget"):
        guard.parse("sys", "call-3-blocked", _DummyOutput)

    # Confirm interceptor blocked before calling inner client
    assert len(fake.call_history) == calls_before_breach
    assert issubclass(TokenBudgetExceededError, BudgetExceededError)


def test_llm_client_cumulative_token_budget_guard() -> None:
    """LLMClient itself enforces max_token_budget before dispatching live or cached calls."""
    client = LLMClient(db_path=":memory:", max_token_budget=100)
    client.cumulative_input_tokens = 60
    client.cumulative_output_tokens = 45
    assert client.total_tokens == 105

    with pytest.raises(TokenBudgetExceededError, match="Token budget"):
        client.parse("sys", "user", _DummyOutput)
