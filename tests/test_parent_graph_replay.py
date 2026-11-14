"""Integration tests executing the Parent LangGraph offline using FakeLLMClient (Step 8.2)."""

from __future__ import annotations

import json
from pathlib import Path

from reqverify.agents.analyst import RequirementsAnalystAgent
from reqverify.agents.critic import TestCritic
from reqverify.agents.generator import TestGenerator
from reqverify.agents.verifier import VerificationAgent
from reqverify.checkpointer.sqlite_store import list_thread_ids, sqlite_checkpointer_session
from reqverify.graph.parent_graph import build_parent_graph, run_parent_graph
from reqverify.llm.fake_client import FakeLLMClient
from reqverify.schemas.contracts import LLMExtraction, ProbeResult
from reqverify.schemas.probes import CriticDecision, GeneratedTest
from reqverify.schemas.reports import VerificationSummary
from reqverify.schemas.selectors import PageSnapshot, SelectorMap, UIElementSelector


class _StubExplorer:
    """Offline stand-in for Agent 2 returning a deterministic SelectorMap without launching a browser."""

    def __init__(self, selector_map: SelectorMap) -> None:
        self.selector_map = selector_map
        self.calls: list[str] = []

    def explore(self, **kwargs) -> SelectorMap:
        self.calls.append(self.selector_map.base_url)
        return self.selector_map


class _RecordingProber:
    """Offline stand-in for Agent 3 TestProber recording every condition_id executed."""

    def __init__(self) -> None:
        self.probed_conditions: list[tuple[str, int]] = []

    def probe(self, script: str, condition_id: str, iteration: int = 1) -> ProbeResult:
        self.probed_conditions.append((condition_id, iteration))
        return ProbeResult(
            exit_code=0,
            outcome="passed",
            exception_type=None,
            stdout_tail="1 passed in 0.42s",
            duration_s=0.42,
            trace_path=f"traces/replay/{condition_id}/iter-{iteration}/trace.zip",
        )


def _write_sample_requirements(tmp_path: Path) -> Path:
    req_file = tmp_path / "requirements.md"
    req_file.write_text(
        "# Sample Specification\n\n"
        "### REQ-01: User Login\n"
        "Users shall sign in with email and password to view the catalog.\n\n"
        "### REQ-09: Backend Audit Pool\n"
        "The database pool shall maintain 20 connections internally without UI visibility.\n",
        encoding="utf-8",
    )
    return req_file


def _wire_fake_llm(req_file: Path) -> FakeLLMClient:
    fake = FakeLLMClient(run_id="run-parent-replay")
    fake.register_prompt_response(
        "Requirement ID: REQ-01",
        LLMExtraction(
            conditions=[
                {
                    "source_requirement_id": "REQ-01",
                    "source_span": "Users shall sign in with email and password to view the catalog.",
                    "predicate_text": "Signing in with valid credentials opens the product catalog.",
                    "is_testable": True,
                    "untestable_reason": None,
                    "extraction_confidence": 0.96,
                    "rationale": "Single observable login workflow post-condition.",
                }
            ]
        ),
    )
    fake.register_prompt_response(
        "Requirement ID: REQ-09",
        LLMExtraction(
            conditions=[
                {
                    "source_requirement_id": "REQ-09",
                    "source_span": "The database pool shall maintain 20 connections internally without UI visibility.",
                    "predicate_text": "Database pool maintains at most 20 connections.",
                    "is_testable": False,
                    "untestable_reason": "Internal database metric is not UI-observable.",
                    "extraction_confidence": 0.94,
                    "rationale": "Backend infrastructure invariant hidden from the browser UI.",
                }
            ]
        ),
    )
    fake.register_response(
        GeneratedTest,
        GeneratedTest(
            script=(
                "from playwright.sync_api import Page, expect\n\n"
                "def test_req01_login(page: Page, base_url: str, test_user):\n"
                '    """Verify login."""\n'
                '    page.goto(f"{base_url}/login")\n'
                '    page.get_by_role("button", name="Sign in", exact=True).click()\n'
                '    expect(page.get_by_role("heading", name="Product Catalog", exact=True)).to_be_visible()\n'
            )
        ),
    )
    fake.register_response(
        CriticDecision,
        CriticDecision(
            verdict="APPROVE",
            assertion_validity_score=0.95,
            critique_notes="Test cleanly checks catalog heading after sign-in.",
            suggested_refinement=None,
            is_test_bug=False,
        ),
    )
    return fake


def _sample_selector_map() -> SelectorMap:
    return SelectorMap(
        base_url="http://localhost:3000",
        pages={
            "/login": PageSnapshot(
                route="/login",
                title="Sign in to TechStore",
                raw_aria_tree='- button "Sign in"\n- heading "Product Catalog"',
                elements=[
                    UIElementSelector(
                        element_id="el-login-001",
                        role="button",
                        accessible_name="Sign in",
                        locator_recipe='page.get_by_role("button", name="Sign in", exact=True)',
                        page_route="/login",
                    ),
                    UIElementSelector(
                        element_id="el-products-001",
                        role="heading",
                        accessible_name="Product Catalog",
                        locator_recipe='page.get_by_role("heading", name="Product Catalog", exact=True)',
                        page_route="/products",
                    ),
                ],
            )
        },
    )


def test_parent_graph_node_transitions(tmp_path: Path) -> None:
    """Verifies execution flow: ingest -> explore -> verify_conditions -> report."""
    req_file = _write_sample_requirements(tmp_path)
    fake = _wire_fake_llm(req_file)
    explorer = _StubExplorer(_sample_selector_map())
    prober = _RecordingProber()

    db_path = tmp_path / "checkpoints.sqlite"
    with sqlite_checkpointer_session(db_path) as checkpointer:
        graph = build_parent_graph(
            analyst=RequirementsAnalystAgent(llm_client=fake),
            explorer=explorer,
            generator=TestGenerator(fake),
            prober=prober,
            critic=TestCritic(fake),
            checkpointer=checkpointer,
            llm_client=fake,
            output_dir=tmp_path / "reports",
            runs_dir=tmp_path / "runs",
        )
        final_state = graph.invoke(
            {
                "run_id": "run-transitions-01",
                "requirements_path": str(req_file),
                "app_url": "http://localhost:3000",
            }
        )

    assert final_state["executed_nodes"] == [
        "ingest",
        "explore",
        "verify_conditions",
        "report",
    ]
    assert Path(final_state["report_paths"]["results_json"]).exists()
    assert Path(final_state["report_paths"]["report_html"]).exists()
    assert Path(final_state["report_paths"]["manifest_json"]).exists()

    summary = VerificationSummary.model_validate_json(
        Path(final_state["report_paths"]["results_json"]).read_text(encoding="utf-8")
    )
    assert summary.status_counts == {"PASS": 1, "FAIL": 0, "ERROR": 0, "UNTESTED": 1}


def test_untested_conditions_bypass_agent3(tmp_path: Path) -> None:
    """Verifies conditions with is_testable=False skip Agent 3 and receive UNTESTED in Agent 4."""
    req_file = _write_sample_requirements(tmp_path)
    fake = _wire_fake_llm(req_file)
    explorer = _StubExplorer(_sample_selector_map())
    prober = _RecordingProber()
    db_path = tmp_path / "checkpoints.sqlite"

    with sqlite_checkpointer_session(db_path) as checkpointer:
        final_state = run_parent_graph(
            run_id="run-bypass-01",
            requirements_path=req_file,
            app_url="http://localhost:3000",
            analyst=RequirementsAnalystAgent(llm_client=fake),
            explorer=explorer,
            generator=TestGenerator(fake),
            prober=prober,
            critic=TestCritic(fake),
            verifier=VerificationAgent(run_id="run-bypass-01"),
            checkpointer=checkpointer,
            llm_client=fake,
            output_dir=tmp_path / "reports",
            runs_dir=tmp_path / "runs",
        )
        threads = list_thread_ids(checkpointer)

    # Only REQ-01 was routed into Agent 3; REQ-09 bypassed Agent 3 completely
    assert len(prober.probed_conditions) == 1
    assert prober.probed_conditions[0][0].startswith("REQ-01.")
    assert len(threads) == 1
    assert threads[0].startswith("run-bypass-01:REQ-01.")

    verdicts = {r["requirement_id"]: r for r in final_state["verification_results"]}
    assert verdicts["REQ-01"]["execution_status"] == "PASS"
    assert verdicts["REQ-09"]["execution_status"] == "UNTESTED"
    assert verdicts["REQ-09"]["untested_reason"] == "not_ui_observable"
    assert verdicts["REQ-09"]["overall_confidence"] == 0.0
    assert verdicts["REQ-09"]["critic_iterations"] == 0

    manifest_data = json.loads(
        Path(final_state["report_paths"]["manifest_json"]).read_text(encoding="utf-8")
    )
    assert manifest_data["run_id"] == "run-bypass-01"
    assert manifest_data["total_input_tokens"] > 0


def test_empty_selectors_bypass_agent3_with_no_selector_found(tmp_path: Path) -> None:
    """When Agent 2 discovers zero usable selectors, testable conditions bypass Agent 3 -> UNTESTED: no_selector_found."""
    req_file = _write_sample_requirements(tmp_path)
    fake = _wire_fake_llm(req_file)
    empty_map = SelectorMap(base_url="http://localhost:3000", pages={})
    explorer = _StubExplorer(empty_map)
    prober = _RecordingProber()

    final_state = run_parent_graph(
        run_id="run-noselector-01",
        requirements_path=req_file,
        app_url="http://localhost:3000",
        analyst=RequirementsAnalystAgent(llm_client=fake),
        explorer=explorer,
        generator=TestGenerator(fake),
        prober=prober,
        critic=TestCritic(fake),
        llm_client=fake,
        output_dir=tmp_path / "reports",
        runs_dir=tmp_path / "runs",
    )

    assert len(prober.probed_conditions) == 0
    verdicts = {r["requirement_id"]: r for r in final_state["verification_results"]}
    assert verdicts["REQ-01"]["execution_status"] == "UNTESTED"
    assert verdicts["REQ-01"]["untested_reason"] == "no_selector_found"
    assert verdicts["REQ-09"]["execution_status"] == "UNTESTED"
    assert verdicts["REQ-09"]["untested_reason"] == "not_ui_observable"
