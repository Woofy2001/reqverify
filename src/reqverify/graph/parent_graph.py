"""Parent LangGraph pipeline orchestrating Agent 1 -> Agent 2 -> Agent 3 loop -> Agent 4 (Phase 08, Step 8.2)."""

from __future__ import annotations

import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Sequence, TypedDict, Union

from langgraph.graph import END, START, StateGraph

from reqverify.agents.analyst import RequirementsAnalystAgent
from reqverify.agents.critic import TestCritic
from reqverify.agents.explorer import AppExplorerAgent
from reqverify.agents.generator import TestGenerator
from reqverify.agents.prober import TestProber
from reqverify.agents.verifier import VerificationAgent
from reqverify.checkpointer.sqlite_store import make_thread_config
from reqverify.graph.agent3_subgraph import build_agent3, snapshot_excerpt
from reqverify.reports.html_reporter import write_html_report
from reqverify.reports.json_reporter import write_json_report
from reqverify.schemas.contracts import CoverageMatrix, RequirementVerificationResult
from reqverify.schemas.manifest import (
    RunManifest,
    get_git_commit,
    get_installed_package_versions,
    get_playwright_browser_build,
    to_report_manifest,
    write_manifest,
)
from reqverify.schemas.selectors import SelectorMap


class PipelineState(TypedDict, total=False):
    """State carried across top-level ReqVerify pipeline nodes."""

    run_id: str
    requirements_path: str
    app_url: str
    output_dir: str
    runs_dir: str
    model: str
    effort: str
    mutant_id: str
    coverage_matrix: Dict[str, Any]
    selector_map: Dict[str, Any]
    verification_results: List[Dict[str, Any]]
    summary: Dict[str, Any]
    manifest: Dict[str, Any]
    report_paths: Dict[str, str]
    executed_nodes: List[str]


def _extract_usage_stats(llm_client: Any) -> Dict[str, Any]:
    """Read cumulative token/cost/cache telemetry from LLMClient, FakeLLMClient, or TokenBudgetGuard."""
    if llm_client is None:
        return {
            "input_tokens": 0,
            "output_tokens": 0,
            "cost_usd": 0.0,
            "cache_hit_ratio": 0.0,
            "response_ids": [],
        }
    in_tok = int(getattr(llm_client, "cumulative_input_tokens", 0))
    out_tok = int(getattr(llm_client, "cumulative_output_tokens", 0))
    cost = float(getattr(llm_client, "cumulative_cost_usd", 0.0))
    hits = int(getattr(llm_client, "cache_hits", 0))
    misses = int(getattr(llm_client, "cache_misses", 0))
    total_calls = hits + misses
    ratio = round(hits / total_calls, 4) if total_calls > 0 else float(getattr(llm_client, "cache_hit_ratio", 0.0))
    resp_ids = list(getattr(llm_client, "response_ids", []))
    return {
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cost_usd": round(cost, 6),
        "cache_hit_ratio": ratio,
        "response_ids": resp_ids,
    }


def _has_terminal_checkpoint(snapshot: Any) -> bool:
    """Return True if a checkpointed Agent 3 thread already reached a terminal state."""
    if snapshot is None or not getattr(snapshot, "values", None):
        return False
    final = snapshot.values.get("final")
    return final in ("approved", "not_converged") and not getattr(snapshot, "next", ())


def build_parent_graph(
    *,
    analyst: Optional[RequirementsAnalystAgent] = None,
    explorer: Optional[Any] = None,
    generator: Optional[TestGenerator] = None,
    prober: Optional[Any] = None,
    critic: Optional[TestCritic] = None,
    verifier: Optional[VerificationAgent] = None,
    checkpointer: Any = None,
    llm_client: Any = None,
    output_dir: Union[str, Path] = "reports",
    runs_dir: Union[str, Path] = "runs",
    app_url: str = "http://localhost:3000",
    model: str = "claude-sonnet-5-5",
    effort: str = "medium",
    mutant_id: str = "clean",
    traces_root: Union[str, Path] = "traces",
    on_condition_done: Optional[Callable[[RequirementVerificationResult], None]] = None,
):
    """Build and compile the top-level ReqVerify pipeline graph (Invariant D8).

    Node sequence: ``ingest -> explore -> verify_conditions -> report``.
    Agent 3 is compiled once and invoked per testable condition under
    ``thread_id = f"{run_id}:{condition_id}"`` with ``recursion_limit = 25``.
    """
    active_analyst = analyst or RequirementsAnalystAgent(llm_client=llm_client, model=model)
    active_generator = generator or TestGenerator(llm_client)
    active_critic = critic or TestCritic(llm_client)
    start_wall = time.monotonic()

    def ingest_node(state: PipelineState) -> Dict[str, Any]:
        req_path = state["requirements_path"]
        matrix: CoverageMatrix = active_analyst.analyze_document(req_path)
        return {
            "coverage_matrix": matrix.model_dump(mode="json"),
            "executed_nodes": [*state.get("executed_nodes", []), "ingest"],
        }

    def explore_node(state: PipelineState) -> Dict[str, Any]:
        target_url = state.get("app_url") or app_url
        matrix = (
            CoverageMatrix.model_validate(state["coverage_matrix"])
            if state.get("coverage_matrix")
            else None
        )
        active_explorer = explorer or AppExplorerAgent(
            base_url=target_url,
            coverage_matrix=matrix,
        )
        sel_map: SelectorMap = active_explorer.explore()
        return {
            "selector_map": sel_map.model_dump(mode="json"),
            "executed_nodes": [*state.get("executed_nodes", []), "explore"],
        }

    def verify_conditions_node(state: PipelineState) -> Dict[str, Any]:
        run_id = state["run_id"]
        target_url = state.get("app_url") or app_url
        active_prober = prober or TestProber(
            base_url=target_url,
            run_id=run_id,
            traces_root=traces_root,
        )
        active_verifier = verifier or VerificationAgent(run_id=run_id)
        agent3 = build_agent3(
            active_generator,
            active_prober,
            active_critic,
            checkpointer=checkpointer,
        )

        smap = SelectorMap.model_validate(state["selector_map"])
        flat_selectors = [
            el.model_dump(mode="json")
            for el in smap.get_all_elements()
            if el.locator_recipe
        ]
        excerpt = snapshot_excerpt(smap)
        conditions = state.get("coverage_matrix", {}).get("conditions", [])

        verified: List[Dict[str, Any]] = []
        for cond in conditions:
            is_testable = bool(cond.get("is_testable", True)) and bool(
                cond.get("ui_observable", True)
            )
            if not is_testable:
                res = active_verifier.verify_condition(cond)
                verified.append(res.model_dump(mode="json"))
                if on_condition_done:
                    on_condition_done(res)
                continue

            if not flat_selectors or cond.get("no_selector_found"):
                res = active_verifier.verify_condition(cond, no_selector_found=True)
                verified.append(res.model_dump(mode="json"))
                if on_condition_done:
                    on_condition_done(res)
                continue

            cond_id = cond["condition_id"]
            cfg = make_thread_config(run_id, cond_id, recursion_limit=25)

            agent3_out: Optional[Dict[str, Any]] = None
            if checkpointer is not None:
                snap = agent3.get_state(cfg)
                if _has_terminal_checkpoint(snap):
                    agent3_out = dict(snap.values)
                elif getattr(snap, "next", ()):
                    agent3_out = agent3.invoke(None, cfg)

            if agent3_out is None:
                agent3_out = agent3.invoke(
                    {
                        "condition": cond,
                        "selectors": flat_selectors,
                        "snapshot_excerpt": excerpt,
                    },
                    cfg,
                )

            res = active_verifier.verify_condition(cond, agent3_result=agent3_out)
            verified.append(res.model_dump(mode="json"))
            if on_condition_done:
                on_condition_done(res)

        return {
            "verification_results": verified,
            "executed_nodes": [*state.get("executed_nodes", []), "verify_conditions"],
        }

    def report_node(state: PipelineState) -> Dict[str, Any]:
        run_id = state["run_id"]
        out_base = Path(state.get("output_dir") or output_dir)
        runs_base = Path(state.get("runs_dir") or runs_dir)

        active_verifier = verifier or VerificationAgent(run_id=run_id)
        parsed_results = [
            RequirementVerificationResult.model_validate(item)
            for item in state.get("verification_results", [])
        ]

        usage = _extract_usage_stats(llm_client)
        elapsed_s = round(time.monotonic() - start_wall, 3)
        doc_hash = state.get("coverage_matrix", {}).get("document_hash", "unknown")

        run_manifest = RunManifest(
            run_id=run_id,
            model=state.get("model") or model,
            effort=state.get("effort") or effort,
            app_url=state.get("app_url") or app_url,
            requirements_path=str(state.get("requirements_path") or ""),
            sdk_versions=get_installed_package_versions(),
            playwright_browser_build=get_playwright_browser_build(),
            reqverify_commit=get_git_commit(),
            sut_commit="clean" if (state.get("mutant_id") or mutant_id) == "clean" else (state.get("mutant_id") or mutant_id),
            mutant_id=state.get("mutant_id") or mutant_id,
            document_sha256=doc_hash,
            total_input_tokens=usage["input_tokens"],
            total_output_tokens=usage["output_tokens"],
            cost_estimate_usd=usage["cost_usd"],
            total_duration_s=elapsed_s,
            cache_hit_ratio=usage["cache_hit_ratio"],
            response_ids=usage["response_ids"],
        )
        summary = active_verifier.build_summary(
            results=parsed_results,
            manifest=to_report_manifest(run_manifest),
        )

        json_path = write_json_report(summary, base_dir=out_base)
        html_path = write_html_report(summary, base_dir=out_base)
        manifest_path = write_manifest(run_manifest, base_dir=str(runs_base))

        return {
            "summary": summary.model_dump(mode="json"),
            "manifest": run_manifest.model_dump(mode="json"),
            "report_paths": {
                "results_json": str(json_path),
                "report_html": str(html_path),
                "manifest_json": str(manifest_path),
            },
            "executed_nodes": [*state.get("executed_nodes", []), "report"],
        }

    builder = StateGraph(PipelineState)
    builder.add_node("ingest", ingest_node)
    builder.add_node("explore", explore_node)
    builder.add_node("verify_conditions", verify_conditions_node)
    builder.add_node("report", report_node)

    builder.add_edge(START, "ingest")
    builder.add_edge("ingest", "explore")
    builder.add_edge("explore", "verify_conditions")
    builder.add_edge("verify_conditions", "report")
    builder.add_edge("report", END)

    return builder.compile()


def run_parent_graph(
    *,
    requirements_path: Union[str, Path],
    app_url: str = "http://localhost:3000",
    run_id: Optional[str] = None,
    analyst: Optional[RequirementsAnalystAgent] = None,
    explorer: Optional[Any] = None,
    generator: Optional[TestGenerator] = None,
    prober: Optional[Any] = None,
    critic: Optional[TestCritic] = None,
    verifier: Optional[VerificationAgent] = None,
    checkpointer: Any = None,
    llm_client: Any = None,
    output_dir: Union[str, Path] = "reports",
    runs_dir: Union[str, Path] = "runs",
    model: str = "claude-sonnet-5-5",
    effort: str = "medium",
    mutant_id: str = "clean",
    traces_root: Union[str, Path] = "traces",
    on_condition_done: Optional[Callable[[RequirementVerificationResult], None]] = None,
) -> Dict[str, Any]:
    """Convenience runner compiling and executing the ReqVerify parent pipeline graph."""
    effective_run_id = run_id or str(uuid.uuid4())
    graph = build_parent_graph(
        analyst=analyst,
        explorer=explorer,
        generator=generator,
        prober=prober,
        critic=critic,
        verifier=verifier,
        checkpointer=checkpointer,
        llm_client=llm_client,
        output_dir=output_dir,
        runs_dir=runs_dir,
        app_url=app_url,
        model=model,
        effort=effort,
        mutant_id=mutant_id,
        traces_root=traces_root,
        on_condition_done=on_condition_done,
    )
    return graph.invoke(
        {
            "run_id": effective_run_id,
            "requirements_path": str(requirements_path),
            "app_url": app_url,
            "output_dir": str(output_dir),
            "runs_dir": str(runs_dir),
            "model": model,
            "effort": effort,
            "mutant_id": mutant_id,
            "executed_nodes": [],
        }
    )
