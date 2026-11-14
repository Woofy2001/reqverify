"""End-to-End Clean TechStore Verification Tests (Phase 08, Step 8.5).

Includes:
- ``test_full_pipeline_clean_techstore_offline_replay``: deterministic offline execution
  against ``eval/ground_truth/requirements.md`` exercising ``ReqVerifyPipeline``,
  ``TokenBudgetGuard``, ``SqliteSaver``, Parent LangGraph, Agents 1-4, and reports.
- ``test_full_pipeline_clean_techstore`` (``@pytest.mark.live``): full live execution
  against running Clean TechStore + Anthropic API (skipped automatically when
  ``ANTHROPIC_API_KEY`` is unset or TechStore SUT is unavailable).
"""

from __future__ import annotations

import os
import re
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from reqverify.agents.ingestion import ingest_document, split_requirements
from reqverify.checkpointer.sqlite_store import list_thread_ids, sqlite_checkpointer_session
from reqverify.llm.fake_client import FakeLLMClient
from reqverify.orchestrator.pipeline import ReqVerifyPipeline
from reqverify.reports.json_reporter import load_json_report
from reqverify.schemas.contracts import LLMExtraction, ProbeResult
from reqverify.schemas.manifest import load_manifest
from reqverify.schemas.probes import CriticDecision, GeneratedTest
from reqverify.schemas.selectors import PageSnapshot, SelectorMap, UIElementSelector

REPO_ROOT = Path(__file__).resolve().parent.parent
GROUND_TRUTH_REQS = REPO_ROOT / "eval" / "ground_truth" / "requirements.md"


class _TechStoreStubExplorer:
    """Offline explorer returning clean TechStore route & widget selectors."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url

    def explore(self, **kwargs) -> SelectorMap:
        return SelectorMap(
            base_url=self.base_url,
            pages={
                "/login": PageSnapshot(
                    route="/login",
                    title="Sign in - TechStore",
                    raw_aria_tree='- heading "Sign in"\n- textbox "Email"\n- textbox "Password"\n- button "Sign in"',
                    elements=[
                        UIElementSelector(
                            element_id="ts-login-email",
                            role="textbox",
                            accessible_name="Email",
                            locator_recipe='page.get_by_role("textbox", name="Email", exact=True)',
                            page_route="/login",
                        ),
                        UIElementSelector(
                            element_id="ts-login-submit",
                            role="button",
                            accessible_name="Sign in",
                            locator_recipe='page.get_by_role("button", name="Sign in", exact=True)',
                            page_route="/login",
                        ),
                    ],
                ),
                "/products": PageSnapshot(
                    route="/products",
                    title="Product Catalog - TechStore",
                    raw_aria_tree='- heading "Product Catalog"\n- textbox "Search products"\n- button "Add to Cart"',
                    elements=[
                        UIElementSelector(
                            element_id="ts-catalog-heading",
                            role="heading",
                            accessible_name="Product Catalog",
                            locator_recipe='page.get_by_role("heading", name="Product Catalog", exact=True)',
                            page_route="/products",
                        ),
                        UIElementSelector(
                            element_id="ts-add-to-cart",
                            role="button",
                            accessible_name="Add to Cart",
                            locator_recipe='page.get_by_role("button", name="Add to Cart", exact=True)',
                            page_route="/products",
                        ),
                    ],
                ),
            },
        )


class _TechStorePassingProber:
    """Offline Playwright probe stand-in simulating a clean TechStore pass."""

    def __init__(self, run_id: str, traces_root: Path) -> None:
        self.run_id = run_id
        self.traces_root = traces_root
        self.probed: list[str] = []

    def probe(self, script: str, condition_id: str, iteration: int = 1) -> ProbeResult:
        self.probed.append(condition_id)
        return ProbeResult(
            exit_code=0,
            outcome="passed",
            exception_type=None,
            stdout_tail="1 passed in 0.25s",
            duration_s=0.25,
            trace_path=str(self.traces_root / self.run_id / condition_id / f"iter-{iteration}" / "trace.zip"),
        )


def _split_clauses_verbatim(chunk_text: str) -> list[str]:
    """Extract verbatim atomic spans (>= 20 chars) from requirement chunk text."""
    spans: list[str] = []
    for raw_line in chunk_text.splitlines():
        line = raw_line.strip().lstrip("-*").strip()
        if not line or line.startswith("#"):
            continue
        for clause in re.split(r"(?<=[.;])\s+", line):
            candidate = clause.strip()
            if len(candidate) >= 20:
                spans.append(candidate)
    if not spans:
        fallback = next(
            (ln.strip() for ln in chunk_text.splitlines() if ln.strip() and not ln.strip().startswith("#")),
            chunk_text.strip(),
        )
        spans.append(fallback)
    return spans


def _wire_offline_techstore_llm(req_path: Path, run_id: str) -> FakeLLMClient:
    """Build FakeLLMClient covering all 16 ground-truth requirements deterministically."""
    text, _ = ingest_document(req_path)
    chunks = split_requirements(text)

    fake = FakeLLMClient(run_id=run_id)
    for chunk in chunks:
        spans = _split_clauses_verbatim(chunk.text)
        is_req09 = chunk.req_id == "REQ-09"
        conditions_payload = []
        for idx, span in enumerate(spans, start=1):
            conditions_payload.append(
                {
                    "source_requirement_id": chunk.req_id,
                    "source_span": span,
                    "predicate_text": f"TechStore condition {chunk.req_id}.{idx}: {span}",
                    "is_testable": not is_req09,
                    "untestable_reason": "Backend-only persistence constraint is not UI-observable."
                    if is_req09
                    else None,
                    "extraction_confidence": 0.96,
                    "rationale": f"Atomic clause {idx} grounded verbatim in {chunk.req_id}.",
                }
            )
        fake.register_prompt_response(
            f"Requirement ID: {chunk.req_id}",
            LLMExtraction(conditions=conditions_payload),
        )

    fake.register_response(
        GeneratedTest,
        GeneratedTest(
            script=(
                "from playwright.sync_api import Page, expect\n\n"
                "def test_clean_techstore_condition(page: Page, base_url: str):\n"
                '    """Clean TechStore Playwright assertion."""\n'
                '    page.goto(f"{base_url}/products")\n'
                '    expect(page.get_by_role("heading", name="Product Catalog", exact=True)).to_be_visible()\n'
            )
        ),
    )
    fake.register_response(
        CriticDecision,
        CriticDecision(
            verdict="APPROVE",
            assertion_validity_score=0.96,
            critique_notes="Playwright assertions directly verify observable TechStore UI state.",
            suggested_refinement=None,
            is_test_bug=False,
        ),
    )
    return fake


def test_full_pipeline_clean_techstore_offline_replay(tmp_path: Path) -> None:
    """Replays full pipeline over all 16 TechStore requirements offline and checks Gate invariants."""
    assert GROUND_TRUTH_REQS.exists(), f"Missing {GROUND_TRUTH_REQS}"
    run_id = "clean-techstore-offline"
    out_dir = tmp_path / "reports"
    runs_dir = tmp_path / "runs"
    checkpoints_db = tmp_path / "checkpoints.db"
    traces_root = tmp_path / "traces"

    fake_llm = _wire_offline_techstore_llm(GROUND_TRUTH_REQS, run_id)
    explorer = _TechStoreStubExplorer(base_url="http://localhost:3000")
    prober = _TechStorePassingProber(run_id=run_id, traces_root=traces_root)

    pipeline = ReqVerifyPipeline(
        max_token_budget=100_000,
        checkpoints_db_path=checkpoints_db,
        output_dir=out_dir,
        runs_dir=runs_dir,
        traces_root=traces_root,
        llm_client=fake_llm,
        explorer=explorer,
        prober=prober,
    )
    state = pipeline.run(
        requirements_path=GROUND_TRUTH_REQS,
        app_url="http://localhost:3000",
        run_id=run_id,
    )

    assert state["executed_nodes"] == ["ingest", "explore", "verify_conditions", "report"]

    results_json = Path(state["report_paths"]["results_json"])
    report_html = Path(state["report_paths"]["report_html"])
    manifest_json = Path(state["report_paths"]["manifest_json"])
    assert results_json.exists()
    assert report_html.exists()
    assert manifest_json.exists()

    summary = load_json_report(results_json)
    manifest = load_manifest(manifest_json)
    assert summary.run_id == run_id
    assert manifest.run_id == run_id
    assert manifest.total_tokens > 0

    # Assert Clean TechStore baseline: >= 24 conditions, REQ-09 -> UNTESTED, zero FAIL/ERROR
    assert summary.total_conditions >= 24
    assert summary.status_counts["FAIL"] == 0
    assert summary.status_counts["ERROR"] == 0
    assert summary.status_counts["UNTESTED"] >= 1
    assert summary.status_counts["PASS"] == summary.total_conditions - summary.status_counts["UNTESTED"]

    req09_results = [r for r in summary.results if r.condition_id.startswith("REQ-09.")]
    assert req09_results
    assert all(r.execution_status == "UNTESTED" for r in req09_results)
    assert all(r.untested_reason == "not_ui_observable" for r in req09_results)

    with sqlite_checkpointer_session(checkpoints_db) as saver:
        threads = list_thread_ids(saver)
    assert len(threads) == summary.status_counts["PASS"]
    assert all(tid.startswith(f"{run_id}:") for tid in threads)


def _is_techstore_reachable(base_url: str) -> bool:
    """Confirm TechStore is listening at base_url (guarding against unrelated host services)."""
    try:
        with urllib.request.urlopen(f"{base_url.rstrip('/')}/login", timeout=3.0) as resp:
            body = resp.read().decode("utf-8", errors="ignore").lower()
            return resp.status == 200 and "techstore" in body
    except (urllib.error.URLError, TimeoutError, ValueError):
        return False


@pytest.mark.live
def test_full_pipeline_clean_techstore(tmp_path: Path) -> None:
    """Executes the real end-to-end pipeline against running Clean TechStore + Anthropic API."""
    app_url = os.getenv("TECHSTORE_URL", "http://localhost:3000")
    if not _is_techstore_reachable(app_url):
        pytest.skip(f"Clean TechStore SUT is not reachable at {app_url}")

    run_id = "clean-techstore-live"
    out_dir = tmp_path / "reports"
    runs_dir = tmp_path / "runs"
    checkpoints_db = tmp_path / "checkpoints.db"
    cache_db = tmp_path / "llm_cache.sqlite"
    traces_root = tmp_path / "traces"

    pipeline = ReqVerifyPipeline(
        max_token_budget=int(os.getenv("MAX_TOKEN_BUDGET", "100000")),
        cache_db_path=cache_db,
        checkpoints_db_path=checkpoints_db,
        output_dir=out_dir,
        runs_dir=runs_dir,
        traces_root=traces_root,
    )
    state = pipeline.run(
        requirements_path=GROUND_TRUTH_REQS,
        app_url=app_url,
        run_id=run_id,
    )

    summary = load_json_report(state["report_paths"]["results_json"])
    manifest = load_manifest(state["report_paths"]["manifest_json"])
    assert Path(state["report_paths"]["report_html"]).exists()
    assert manifest.run_id == run_id
    assert manifest.total_tokens <= pipeline.max_token_budget

    assert summary.total_conditions >= 24
    assert summary.status_counts["FAIL"] == 0
    assert summary.status_counts["ERROR"] == 0

    req09_results = [r for r in summary.results if r.condition_id.startswith("REQ-09.")]
    assert req09_results
    assert all(r.execution_status == "UNTESTED" for r in req09_results)
    assert all(r.untested_reason == "not_ui_observable" for r in req09_results)
