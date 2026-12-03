"""Unit tests for the Zero-Shot single-prompt verification baseline (Phase 09, Step 9.4)."""

from __future__ import annotations

from eval.baselines.zero_shot import ZeroShotBaseline, ZeroShotConditionJudgment
from reqverify.llm.client import DEFAULT_MODEL
from reqverify.llm.fake_client import FakeLLMClient
from reqverify.schemas.contracts import RequirementVerificationResult
from reqverify.schemas.reports import VerificationSummary


def test_zero_shot_output_conforms_to_schema() -> None:
    """Zero-shot baseline returns VerificationSummary with canonical RequirementVerificationResults."""
    fake = FakeLLMClient(run_id="zs-run-01")
    fake.register_prompt_response(
        "C-01.1",
        ZeroShotConditionJudgment(
            condition_id="C-01.1",
            execution_status="PASS",
            untested_reason=None,
            confidence=0.91,
            rationale="Sign-in controls and catalog navigation are visible in the supplied DOM snapshot.",
        ),
    )
    fake.register_prompt_response(
        "C-09.1",
        ZeroShotConditionJudgment(
            condition_id="C-09.1",
            execution_status="UNTESTED",
            untested_reason="not_ui_observable",
            confidence=0.85,
            rationale="Internal database connection pool constraint is not observable from DOM elements.",
        ),
    )

    conditions = [
        {
            "req_id": "REQ-01",
            "condition_id": "C-01.1",
            "predicate": "Registered users shall be able to log in with email and password.",
            "source_span": "Registered users shall be able to log in with email and password.",
        },
        {
            "req_id": "REQ-09",
            "condition_id": "C-09.1",
            "predicate": "Backend pool keeps max 20 connections without UI exposure.",
            "source_span": "Backend pool keeps max 20 connections without UI exposure.",
        },
    ]
    dom_snapshot = '- heading "Sign in"\n- textbox "Email"\n- textbox "Password"\n- button "Sign in"'

    baseline = ZeroShotBaseline(llm_client=fake)
    summary = baseline.verify_all(
        conditions,
        dom_snapshot,
        run_id="zs-run-01",
        mutant_id="clean",
    )

    assert isinstance(summary, VerificationSummary)
    assert summary.total_conditions == 2
    assert summary.status_counts["PASS"] == 1
    assert summary.status_counts["UNTESTED"] == 1
    assert all(isinstance(r, RequirementVerificationResult) for r in summary.results)

    pass_res, unt_res = summary.results
    assert pass_res.critic_iterations == 0
    assert pass_res.test_script_ref is None
    assert pass_res.overall_confidence == 0.91

    # Canonical UNTESTED confidence invariant (0.0 for UNTESTED)
    assert unt_res.execution_status == "UNTESTED"
    assert unt_res.untested_reason == "not_ui_observable"
    assert unt_res.overall_confidence == 0.0


def test_zero_shot_uses_default_sonnet_5_5_and_no_forbidden_params() -> None:
    """Enforces Invariant D1 (claude-sonnet-5-5) and Invariant D6 (zero mutant leakage)."""
    fake = FakeLLMClient(run_id="zs-run-02")
    fake.register_response(
        ZeroShotConditionJudgment,
        ZeroShotConditionJudgment(
            condition_id="C-02.1",
            execution_status="FAIL",
            untested_reason=None,
            confidence=0.72,
            rationale="Email validation hint is missing from the captured login snapshot.",
        ),
    )

    baseline = ZeroShotBaseline(llm_client=fake)
    assert baseline.model == DEFAULT_MODEL == "claude-sonnet-5-5"

    baseline.verify_condition(
        {
            "req_id": "REQ-02",
            "condition_id": "C-02.1",
            "predicate": "Email validation rejects addresses without a top-level domain.",
            "source_span": "Email validation rejects addresses without a top-level domain.",
        },
        '- heading "Sign in"\n- textbox "Email"',
    )

    assert len(fake.call_history) == 1
    call = fake.call_history[0]
    for forbidden in ("temperature", "top_p", "top_k"):
        assert forbidden not in call["kwargs"]
    user_prompt = call["user"].lower()
    assert "c-02.1" in user_prompt
    assert "mutant" not in user_prompt
    assert "registry.yaml" not in user_prompt
