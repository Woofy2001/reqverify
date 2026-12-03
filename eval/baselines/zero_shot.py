"""Zero-shot single-prompt LLM verification baseline (Decision D10a, Phase 09 Step 9.4)."""

from __future__ import annotations

import time
from typing import Any, List, Literal, Mapping, Optional, Sequence

from pydantic import BaseModel, Field

from reqverify.llm.client import DEFAULT_MODEL
from reqverify.schemas.contracts import RequirementVerificationResult, UntestedReason
from reqverify.schemas.reports import ReportManifest, VerificationSummary

_ZERO_SHOT_SYSTEM_PROMPT = (
    "You are an independent QA verification judge evaluating a web application from a "
    "captured DOM / ARIA accessibility snapshot alone. Given one atomic requirement "
    "condition and the DOM snapshot, decide whether the requirement holds:\n"
    "- PASS: UI controls and expected observable semantics support the requirement.\n"
    "- FAIL: The DOM snapshot contradicts or omits required observable behavior.\n"
    "- UNTESTED: The requirement is internal/backend-only (`not_ui_observable`) or no "
    "matching UI element exists in the snapshot (`no_selector_found`).\n"
    "Output valid structured JSON matching the schema with a concise one-sentence rationale."
)

_MAX_SNAPSHOT_CHARS = 12_000


class ZeroShotConditionJudgment(BaseModel):
    """Structured zero-shot LLM verdict for a single requirement condition."""

    condition_id: str
    execution_status: Literal["PASS", "FAIL", "UNTESTED"]
    untested_reason: Optional[Literal["not_ui_observable", "no_selector_found"]] = None
    confidence: float = Field(ge=0.0, le=1.0)
    rationale: str = Field(min_length=10)


class ZeroShotBatchJudgment(BaseModel):
    """Optional container for batched zero-shot judgments."""

    judgments: List[ZeroShotConditionJudgment]


def _read_field(item: Any, key: str, default: Any = "") -> Any:
    if isinstance(item, Mapping):
        return item.get(key, default)
    return getattr(item, key, default)


class ZeroShotBaseline:
    """Single-pass Claude Sonnet 5.5 baseline without exploration loop or Playwright execution."""

    def __init__(
        self,
        llm_client: Any,
        *,
        model: str = DEFAULT_MODEL,
        effort: str = "medium",
    ) -> None:
        self.llm_client = llm_client
        self.model = model
        self.effort = effort

    def verify_condition(
        self,
        condition: Any,
        dom_snapshot: str,
    ) -> RequirementVerificationResult:
        """Judge a single condition from the requirement text and DOM/ARIA snapshot."""
        req_id = str(_read_field(condition, "source_requirement_id") or _read_field(condition, "req_id") or "REQ")
        cond_id = str(_read_field(condition, "condition_id") or req_id)
        predicate = str(_read_field(condition, "predicate_text") or _read_field(condition, "predicate") or "")
        span = str(_read_field(condition, "source_span") or predicate)

        t0 = time.monotonic()
        user_prompt = (
            f"Condition ID: {cond_id}\n"
            f"Requirement ID: {req_id}\n"
            f"Source Span: {span}\n"
            f"Predicate: {predicate}\n\n"
            "Captured DOM / ARIA Snapshot:\n"
            f"{dom_snapshot[:_MAX_SNAPSHOT_CHARS]}"
        )
        judgment, _meta = self.llm_client.parse(
            _ZERO_SHOT_SYSTEM_PROMPT,
            user_prompt,
            ZeroShotConditionJudgment,
        )
        elapsed_s = round(time.monotonic() - t0, 4)

        status = judgment.execution_status
        untested_reason: Optional[UntestedReason] = None
        if status == "UNTESTED":
            untested_reason = judgment.untested_reason or "not_ui_observable"
            confidence = 0.0
        else:
            confidence = round(min(1.0, max(0.0, float(judgment.confidence))), 4)

        return RequirementVerificationResult(
            requirement_id=req_id,
            condition_id=cond_id,
            execution_status=status,
            untested_reason=untested_reason,
            test_script_ref=None,
            critic_iterations=0,
            overall_confidence=confidence,
            audit_rationale=judgment.rationale.strip(),
            needs_human_review=False,
            predicate_text=predicate,
            source_span=span,
            duration_s=elapsed_s,
        )

    def verify_all(
        self,
        conditions: Sequence[Any],
        dom_snapshot: str,
        *,
        run_id: str,
        mutant_id: str = "clean",
        app_url: str = "http://localhost:3000",
        document_hash: str = "unknown",
    ) -> VerificationSummary:
        """Evaluate all supplied conditions against a DOM snapshot and emit VerificationSummary."""
        t0 = time.monotonic()
        results = [self.verify_condition(cond, dom_snapshot) for cond in conditions]
        elapsed_s = round(time.monotonic() - t0, 4)

        manifest = ReportManifest(
            run_id=run_id,
            model=self.model,
            effort=self.effort,
            app_url=app_url,
            mutant_id=mutant_id,
            document_hash=document_hash,
            total_input_tokens=int(getattr(self.llm_client, "cumulative_input_tokens", 0)),
            total_output_tokens=int(getattr(self.llm_client, "cumulative_output_tokens", 0)),
            cost_estimate_usd=float(getattr(self.llm_client, "cumulative_cost_usd", 0.0)),
            total_duration_s=elapsed_s,
        )
        return VerificationSummary(run_id=run_id, manifest=manifest, results=results)
