"""End-to-end pipeline orchestrator, TokenBudgetGuard, and run inspector (Step 8.3)."""

from __future__ import annotations

import os
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Type, TypeVar, Union

from pydantic import BaseModel

from reqverify.agents.analyst import RequirementsAnalystAgent
from reqverify.agents.critic import TestCritic
from reqverify.agents.generator import TestGenerator
from reqverify.agents.ingestion import ingest_document, split_requirements
from reqverify.agents.verifier import VerificationAgent
from reqverify.checkpointer.sqlite_store import list_thread_ids, sqlite_checkpointer_session
from reqverify.graph.parent_graph import run_parent_graph
from reqverify.llm.client import (
    DEFAULT_MODEL,
    CallMeta,
    LLMClient,
    TokenBudgetExceededError,
)
from reqverify.llm.fake_client import FakeLLMClient
from reqverify.reports.json_reporter import load_json_report
from reqverify.schemas.contracts import LLMExtraction, ProbeResult, RequirementVerificationResult
from reqverify.schemas.manifest import load_manifest
from reqverify.schemas.probes import CriticDecision, GeneratedTest
from reqverify.schemas.selectors import PageSnapshot, SelectorMap, UIElementSelector

T = TypeVar("T", bound=BaseModel)

DEFAULT_MAX_TOKEN_BUDGET = 100_000


def _resolve_default_token_budget(explicit: Optional[int]) -> int:
    if explicit is not None:
        if explicit <= 0:
            raise ValueError("max_tokens must be positive.")
        return int(explicit)
    env_val = os.getenv("MAX_TOKEN_BUDGET")
    if env_val is not None:
        try:
            parsed = int(env_val)
            if parsed > 0:
                return parsed
        except ValueError:
            pass
    return DEFAULT_MAX_TOKEN_BUDGET


class TokenBudgetGuard:
    """Thread-safe LLM client wrapper enforcing a cumulative token budget (Invariant D9)."""

    def __init__(self, inner_client: Any, max_tokens: Optional[int] = None) -> None:
        self.inner_client = inner_client
        self.max_tokens = _resolve_default_token_budget(max_tokens)
        self._lock = threading.Lock()
        self.cumulative_input_tokens: int = 0
        self.cumulative_output_tokens: int = 0
        self.cumulative_cost_usd: float = float(getattr(inner_client, "cumulative_cost_usd", 0.0))
        self.response_ids: List[str] = []
        self.cache_hits: int = 0
        self.cache_misses: int = 0

    @property
    def total_tokens(self) -> int:
        return self.cumulative_input_tokens + self.cumulative_output_tokens

    @property
    def remaining_tokens(self) -> int:
        return max(0, self.max_tokens - self.total_tokens)

    @property
    def model(self) -> str:
        return str(getattr(self.inner_client, "model", DEFAULT_MODEL))

    @property
    def run_id(self) -> str:
        return str(getattr(self.inner_client, "run_id", "dev"))

    def parse(self, system: str, user: str, schema: Type[T], **kwargs: Any) -> tuple[T, CallMeta]:
        """Enforce token budget pre-dispatch, delegate parse, and accumulate usage."""
        with self._lock:
            used = self.total_tokens
            if used >= self.max_tokens:
                raise TokenBudgetExceededError(
                    f"Token budget limit of {self.max_tokens} exceeded (used: {used} tokens)."
                )

        result, meta = self.inner_client.parse(system, user, schema, **kwargs)

        with self._lock:
            self.cumulative_input_tokens += int(getattr(meta, "input_tokens", 0))
            self.cumulative_output_tokens += int(getattr(meta, "output_tokens", 0))
            self.cumulative_cost_usd = float(
                getattr(self.inner_client, "cumulative_cost_usd", self.cumulative_cost_usd)
            )
            if getattr(meta, "cache_hit", False):
                self.cache_hits += 1
            else:
                self.cache_misses += 1
            response_id = getattr(meta, "response_id", None)
            if response_id:
                self.response_ids.append(str(response_id))

        return result, meta

    def close(self) -> None:
        close_fn = getattr(self.inner_client, "close", None)
        if callable(close_fn):
            close_fn()

    def __getattr__(self, name: str) -> Any:
        return getattr(self.inner_client, name)


class _DryRunExplorer:
    """Offline explorer stand-in producing representative TechStore selectors."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url

    def explore(self, **kwargs: Any) -> SelectorMap:
        return SelectorMap(
            base_url=self.base_url,
            pages={
                "/login": PageSnapshot(
                    route="/login",
                    title="TechStore Login",
                    raw_aria_tree='- heading "Sign in"\n- textbox "Email"\n- textbox "Password"\n- button "Sign in"',
                    elements=[
                        UIElementSelector(
                            element_id="dry-login-email",
                            role="textbox",
                            accessible_name="Email",
                            locator_recipe='page.get_by_role("textbox", name="Email", exact=True)',
                            page_route="/login",
                        ),
                        UIElementSelector(
                            element_id="dry-login-submit",
                            role="button",
                            accessible_name="Sign in",
                            locator_recipe='page.get_by_role("button", name="Sign in", exact=True)',
                            page_route="/login",
                        ),
                    ],
                ),
                "/products": PageSnapshot(
                    route="/products",
                    title="TechStore Catalog",
                    raw_aria_tree='- heading "Product Catalog"\n- textbox "Search"\n- button "Add to Cart"',
                    elements=[
                        UIElementSelector(
                            element_id="dry-catalog-heading",
                            role="heading",
                            accessible_name="Product Catalog",
                            locator_recipe='page.get_by_role("heading", name="Product Catalog", exact=True)',
                            page_route="/products",
                        ),
                        UIElementSelector(
                            element_id="dry-add-cart",
                            role="button",
                            accessible_name="Add to Cart",
                            locator_recipe='page.get_by_role("button", name="Add to Cart", exact=True)',
                            page_route="/products",
                        ),
                    ],
                ),
            },
        )


class _DryRunProber:
    """Offline prober stand-in returning synthetic passing Playwright results."""

    def __init__(self, run_id: str, traces_root: Union[str, Path] = "traces") -> None:
        self.run_id = run_id
        self.traces_root = Path(traces_root)

    def probe(self, script: str, condition_id: str, iteration: int = 1) -> ProbeResult:
        return ProbeResult(
            exit_code=0,
            outcome="passed",
            exception_type=None,
            stdout_tail="1 passed in 0.10s (dry-run)",
            duration_s=0.10,
            trace_path=str(self.traces_root / self.run_id / condition_id / f"iter-{iteration}" / "trace.zip"),
        )


def _extract_verbatim_span(chunk_text: str) -> str:
    """Select a verbatim non-heading line from chunk_text for offline dry-run grounding."""
    for raw_line in chunk_text.splitlines():
        candidate = raw_line.strip()
        if candidate and not candidate.startswith("#"):
            return candidate
    for raw_line in chunk_text.splitlines():
        candidate = raw_line.strip()
        if candidate:
            return candidate
    return chunk_text.strip()


def _looks_backend_only(chunk_text: str) -> bool:
    """Detect explicitly non-UI/backend-only requirements during dry-run synthesis."""
    lower = chunk_text.lower()
    markers = (
        "without ui visibility",
        "no ui",
        "not exposed in the ui",
        "not ui-observable",
        "backend-only",
        "internal only",
    )
    return any(marker in lower for marker in markers)


def _build_dry_run_fake_client(requirements_path: Union[str, Path], run_id: str) -> FakeLLMClient:
    """Seed FakeLLMClient dynamically from parsed requirement chunks for --dry-run."""
    text, _ = ingest_document(requirements_path)
    chunks = split_requirements(text)

    fake = FakeLLMClient(run_id=run_id)
    for chunk in chunks:
        span = _extract_verbatim_span(chunk.text)
        backend_only = _looks_backend_only(chunk.text)
        fake.register_prompt_response(
            f"Requirement ID: {chunk.req_id}",
            LLMExtraction(
                conditions=[
                    {
                        "source_requirement_id": chunk.req_id,
                        "source_span": span,
                        "predicate_text": f"Dry-run condition verified for {chunk.req_id}: {span}",
                        "is_testable": not backend_only,
                        "untestable_reason": "Internal requirement without UI observability." if backend_only else None,
                        "extraction_confidence": 0.95,
                        "rationale": f"Synthesized deterministic dry-run condition for {chunk.req_id}.",
                    }
                ]
            ),
        )

    fake.register_response(
        GeneratedTest,
        GeneratedTest(
            script=(
                "from playwright.sync_api import Page, expect\n\n"
                "def test_dry_run_verification(page: Page, base_url: str):\n"
                '    """Synthetic offline dry-run verification script."""\n'
                '    page.goto(f"{base_url}/products")\n'
                '    expect(page.get_by_role("heading", name="Product Catalog", exact=True)).to_be_visible()\n'
            )
        ),
    )
    fake.register_response(
        CriticDecision,
        CriticDecision(
            verdict="APPROVE",
            assertion_validity_score=0.95,
            critique_notes="Dry-run verification script aligns with target selector contract.",
            suggested_refinement=None,
            is_test_bug=False,
        ),
    )
    return fake


class ReqVerifyPipeline:
    """High-level coordinator configuring LLM budget guard, SQLite checkpointer, and parent graph."""

    def __init__(
        self,
        *,
        model: str = DEFAULT_MODEL,
        effort: str = "medium",
        max_token_budget: Optional[int] = None,
        max_budget_usd: float = 10.0,
        cache_db_path: Union[str, Path] = "cache/llm_cache.sqlite",
        checkpoints_db_path: Union[str, Path] = "checkpoints.db",
        use_cache: bool = True,
        output_dir: Union[str, Path] = "reports",
        runs_dir: Union[str, Path] = "runs",
        traces_root: Union[str, Path] = "traces",
        mutant_id: str = "clean",
        llm_client: Any = None,
        analyst: Optional[RequirementsAnalystAgent] = None,
        explorer: Optional[Any] = None,
        generator: Optional[TestGenerator] = None,
        prober: Optional[Any] = None,
        critic: Optional[TestCritic] = None,
        verifier: Optional[VerificationAgent] = None,
    ) -> None:
        self.model = model
        self.effort = effort
        self.max_token_budget = _resolve_default_token_budget(max_token_budget)
        self.max_budget_usd = max_budget_usd
        self.cache_db_path = Path(cache_db_path)
        self.checkpoints_db_path = Path(checkpoints_db_path)
        self.use_cache = use_cache
        self.output_dir = Path(output_dir)
        self.runs_dir = Path(runs_dir)
        self.traces_root = Path(traces_root)
        self.mutant_id = mutant_id
        self.llm_client = llm_client
        self.analyst = analyst
        self.explorer = explorer
        self.generator = generator
        self.prober = prober
        self.critic = critic
        self.verifier = verifier

    def run(
        self,
        *,
        requirements_path: Union[str, Path],
        app_url: str = "http://localhost:3000",
        run_id: Optional[str] = None,
        dry_run: bool = False,
        on_condition_done: Optional[Callable[[RequirementVerificationResult], None]] = None,
    ) -> Dict[str, Any]:
        """Execute the complete pipeline and persist reports, manifest, and SQLite checkpoints."""
        effective_run_id = run_id or str(uuid.uuid4())
        req_path = Path(requirements_path)
        if not req_path.exists():
            raise FileNotFoundError(f"Requirements file not found: {req_path}")

        owned_client = False
        if self.llm_client is not None:
            raw_client = self.llm_client
        elif dry_run:
            raw_client = _build_dry_run_fake_client(req_path, effective_run_id)
            owned_client = True
        else:
            raw_client = LLMClient(
                db_path=str(self.cache_db_path),
                model=self.model,
                run_id=effective_run_id,
                use_cache=self.use_cache,
                effort=self.effort,
                max_budget_usd=self.max_budget_usd,
                max_token_budget=self.max_token_budget,
            )
            owned_client = True

        guarded_client = (
            raw_client
            if isinstance(raw_client, TokenBudgetGuard)
            else TokenBudgetGuard(raw_client, max_tokens=self.max_token_budget)
        )

        active_explorer = self.explorer
        active_prober = self.prober
        if dry_run:
            if active_explorer is None:
                active_explorer = _DryRunExplorer(base_url=app_url)
            if active_prober is None:
                active_prober = _DryRunProber(run_id=effective_run_id, traces_root=self.traces_root)

        active_analyst = self.analyst or RequirementsAnalystAgent(llm_client=guarded_client, model=self.model)
        active_generator = self.generator or TestGenerator(llm_client=guarded_client)
        active_critic = self.critic or TestCritic(llm_client=guarded_client)
        active_verifier = self.verifier or VerificationAgent(run_id=effective_run_id, prober=active_prober)

        try:
            with sqlite_checkpointer_session(self.checkpoints_db_path) as checkpointer:
                state = run_parent_graph(
                    requirements_path=req_path,
                    app_url=app_url,
                    run_id=effective_run_id,
                    analyst=active_analyst,
                    explorer=active_explorer,
                    generator=active_generator,
                    prober=active_prober,
                    critic=active_critic,
                    verifier=active_verifier,
                    checkpointer=checkpointer,
                    llm_client=guarded_client,
                    output_dir=self.output_dir,
                    runs_dir=self.runs_dir,
                    model=self.model,
                    effort=self.effort,
                    mutant_id=self.mutant_id,
                    traces_root=self.traces_root,
                    on_condition_done=on_condition_done,
                )
        finally:
            if owned_client:
                close_fn = getattr(raw_client, "close", None)
                if callable(close_fn):
                    close_fn()

        return state


def inspect_run(
    run_id: str,
    *,
    output_dir: Union[str, Path] = "reports",
    runs_dir: Union[str, Path] = "runs",
    checkpoints_db: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """Load persisted manifest, summary report, and optional checkpoint threads for run_id."""
    manifest_path = Path(runs_dir) / run_id / "manifest.json"
    results_path = Path(output_dir) / run_id / "results.json"
    html_path = Path(output_dir) / run_id / "report.html"

    if not manifest_path.exists() and not results_path.exists():
        raise FileNotFoundError(
            f"No manifest or report found for run_id={run_id!r} under {runs_dir} or {output_dir}."
        )

    manifest = load_manifest(manifest_path) if manifest_path.exists() else None
    summary = load_json_report(results_path) if results_path.exists() else None

    threads: List[str] = []
    if checkpoints_db is not None and Path(checkpoints_db).exists():
        with sqlite_checkpointer_session(checkpoints_db) as saver:
            prefix = f"{run_id}:"
            threads = [tid for tid in list_thread_ids(saver) if tid.startswith(prefix)]

    return {
        "run_id": run_id,
        "manifest": manifest.model_dump(mode="json") if manifest is not None else None,
        "summary": summary.model_dump(mode="json") if summary is not None else None,
        "status_counts": dict(summary.status_counts) if summary is not None else {},
        "total_conditions": summary.total_conditions if summary is not None else 0,
        "checkpoint_threads": threads,
        "report_paths": {
            "manifest_json": str(manifest_path) if manifest_path.exists() else None,
            "results_json": str(results_path) if results_path.exists() else None,
            "report_html": str(html_path) if html_path.exists() else None,
        },
    }
