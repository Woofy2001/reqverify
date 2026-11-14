"""ReqVerify Click CLI entrypoints (`run`, `inspect`, `version`) (Step 8.4)."""

from __future__ import annotations

import json
import os
import sys
from importlib.metadata import PackageNotFoundError, version as pkg_version
from pathlib import Path
from typing import Optional

import click

from reqverify.llm.client import DEFAULT_MODEL, BudgetExceededError
from reqverify.orchestrator.pipeline import (
    DEFAULT_MAX_TOKEN_BUDGET,
    ReqVerifyPipeline,
    inspect_run,
)
from reqverify.schemas.contracts import RequirementVerificationResult


def _safe_version(pkg: str, fallback: str = "unknown") -> str:
    try:
        return pkg_version(pkg)
    except PackageNotFoundError:
        return fallback


def _default_token_budget() -> int:
    raw = os.getenv("MAX_TOKEN_BUDGET")
    if raw is not None:
        try:
            parsed = int(raw)
            if parsed > 0:
                return parsed
        except ValueError:
            pass
    return DEFAULT_MAX_TOKEN_BUDGET


@click.group()
def cli() -> None:
    """ReqVerify: A Multi-Agent Explainable Requirements-Verification Framework for Web Applications."""


@cli.command("run")
@click.option(
    "--requirements",
    "-r",
    "requirements_path",
    required=True,
    type=click.Path(exists=True, dir_okay=False, path_type=Path),
    help="Path to the target Markdown requirements specification.",
)
@click.option(
    "--app-url",
    "-u",
    default=lambda: os.getenv("TECHSTORE_URL", "http://localhost:3000"),
    show_default="http://localhost:3000",
    help="Base URL of the target System Under Test.",
)
@click.option("--run-id", default=None, help="Explicit run identifier (defaults to UUID4).")
@click.option(
    "--model",
    default=lambda: os.getenv("REQVERIFY_MODEL", DEFAULT_MODEL),
    show_default=DEFAULT_MODEL,
    help="Anthropic Claude model identifier.",
)
@click.option(
    "--effort",
    default=lambda: os.getenv("REQVERIFY_EFFORT", "medium"),
    type=click.Choice(["low", "medium", "high"], case_sensitive=False),
    show_default="medium",
    help="Extended thinking effort setting.",
)
@click.option(
    "--max-tokens",
    "--max-token-budget",
    "max_tokens",
    default=_default_token_budget,
    type=click.IntRange(min=1),
    show_default=str(DEFAULT_MAX_TOKEN_BUDGET),
    help="Cumulative token budget cap before aborting remaining LLM calls.",
)
@click.option(
    "--max-budget-usd",
    default=10.0,
    type=click.FloatRange(min=0.01),
    show_default=True,
    help="Cumulative USD spend cap before aborting remaining LLM calls.",
)
@click.option(
    "--output-dir",
    "-o",
    default=Path("reports"),
    type=click.Path(file_okay=False, path_type=Path),
    show_default=True,
    help="Directory where verification JSON/HTML reports are written.",
)
@click.option(
    "--runs-dir",
    default=Path("runs"),
    type=click.Path(file_okay=False, path_type=Path),
    show_default=True,
    help="Directory where provenance manifest.json files are written.",
)
@click.option(
    "--checkpoints-db",
    default=Path("checkpoints.db"),
    type=click.Path(dir_okay=False, path_type=Path),
    show_default=True,
    help="SQLite file for LangGraph per-condition Agent 3 checkpoints.",
)
@click.option(
    "--cache-db",
    default=Path("cache/llm_cache.sqlite"),
    type=click.Path(dir_okay=False, path_type=Path),
    show_default=True,
    help="SQLite file for cached structured LLM responses.",
)
@click.option(
    "--traces-root",
    default=Path("traces"),
    type=click.Path(file_okay=False, path_type=Path),
    show_default=True,
    help="Directory root for Playwright trace artifacts.",
)
@click.option("--mutant-id", default="clean", show_default=True, help="SUT variant tag for manifest.")
@click.option("--no-cache", is_flag=True, default=False, help="Disable LLM SQLite response cache.")
@click.option(
    "--dry-run",
    is_flag=True,
    default=False,
    help="Execute full graph offline with synthetic fixtures (no API key or browser required).",
)
def run_command(
    requirements_path: Path,
    app_url: str,
    run_id: Optional[str],
    model: str,
    effort: str,
    max_tokens: int,
    max_budget_usd: float,
    output_dir: Path,
    runs_dir: Path,
    checkpoints_db: Path,
    cache_db: Path,
    traces_root: Path,
    mutant_id: str,
    no_cache: bool,
    dry_run: bool,
) -> None:
    """Run the end-to-end ReqVerify verification pipeline."""
    pipeline = ReqVerifyPipeline(
        model=model,
        effort=effort.lower(),
        max_token_budget=max_tokens,
        max_budget_usd=max_budget_usd,
        cache_db_path=cache_db,
        checkpoints_db_path=checkpoints_db,
        use_cache=not no_cache,
        output_dir=output_dir,
        runs_dir=runs_dir,
        traces_root=traces_root,
        mutant_id=mutant_id,
    )

    def _log_progress(res: RequirementVerificationResult) -> None:
        click.echo(f"  [{res.execution_status:8s}] {res.condition_id}")

    mode_label = "dry-run (offline)" if dry_run else "live"
    click.echo(f"Starting ReqVerify [{mode_label}] against {app_url}")

    try:
        state = pipeline.run(
            requirements_path=requirements_path,
            app_url=app_url,
            run_id=run_id,
            dry_run=dry_run,
            on_condition_done=_log_progress,
        )
    except BudgetExceededError as exc:
        raise click.ClickException(f"Budget guard triggered: {exc}") from exc
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc

    summary = state.get("summary", {})
    counts = summary.get("status_counts", {})
    paths = state.get("report_paths", {})
    effective_run_id = state.get("run_id", run_id or "unknown")

    click.echo(f"Run completed: {effective_run_id}")
    click.echo(
        "Status counts: "
        f"PASS={counts.get('PASS', 0)} "
        f"FAIL={counts.get('FAIL', 0)} "
        f"ERROR={counts.get('ERROR', 0)} "
        f"UNTESTED={counts.get('UNTESTED', 0)}"
    )
    click.echo(f"Results JSON : {paths.get('results_json')}")
    click.echo(f"Report HTML  : {paths.get('report_html')}")
    click.echo(f"Manifest JSON: {paths.get('manifest_json')}")


@cli.command("inspect")
@click.argument("run_id_arg", required=False)
@click.option("--run-id", "run_id_opt", default=None, help="Run ID to inspect.")
@click.option(
    "--output-dir",
    "-o",
    default=Path("reports"),
    type=click.Path(file_okay=False, path_type=Path),
    show_default=True,
)
@click.option(
    "--runs-dir",
    default=Path("runs"),
    type=click.Path(file_okay=False, path_type=Path),
    show_default=True,
)
@click.option(
    "--checkpoints-db",
    default=Path("checkpoints.db"),
    type=click.Path(dir_okay=False, path_type=Path),
    show_default=True,
)
@click.option("--json", "as_json", is_flag=True, default=False, help="Print raw JSON output.")
def inspect_command(
    run_id_arg: Optional[str],
    run_id_opt: Optional[str],
    output_dir: Path,
    runs_dir: Path,
    checkpoints_db: Path,
    as_json: bool,
) -> None:
    """Inspect manifests, verification verdicts, and checkpoints for a completed run."""
    target_run_id = run_id_opt or run_id_arg
    if not target_run_id:
        raise click.UsageError("Missing required RUN_ID (pass positional RUN_ID or --run-id).")

    try:
        info = inspect_run(
            target_run_id,
            output_dir=output_dir,
            runs_dir=runs_dir,
            checkpoints_db=checkpoints_db,
        )
    except FileNotFoundError as exc:
        raise click.ClickException(str(exc)) from exc

    if as_json:
        click.echo(json.dumps(info, indent=2))
        return

    manifest = info.get("manifest") or {}
    counts = info.get("status_counts") or {}
    click.echo(f"Run ID            : {info['run_id']}")
    if manifest:
        click.echo(f"Model / Effort    : {manifest.get('model')} ({manifest.get('effort')})")
        click.echo(f"Target URL        : {manifest.get('app_url')}")
        click.echo(
            f"Tokens / Cost     : {manifest.get('total_tokens', 0)} tokens "
            f"(${manifest.get('cost_estimate_usd', 0.0):.4f})"
        )
        click.echo(f"Duration          : {manifest.get('total_duration_s', 0.0):.2f}s")
    click.echo(
        "Conditions        : "
        f"{info.get('total_conditions', 0)} "
        f"(PASS={counts.get('PASS', 0)}, FAIL={counts.get('FAIL', 0)}, "
        f"ERROR={counts.get('ERROR', 0)}, UNTESTED={counts.get('UNTESTED', 0)})"
    )
    click.echo(f"Checkpoint threads: {len(info.get('checkpoint_threads', []))}")


@cli.command("version")
def version_command() -> None:
    """Print ReqVerify and runtime dependency versions."""
    py_ver = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
    click.echo(
        f"reqverify {_safe_version('reqverify', '0.1.0')} "
        f"(python {py_ver}, langgraph {_safe_version('langgraph')}, "
        f"click {_safe_version('click')}, anthropic {_safe_version('anthropic')})"
    )


if __name__ == "__main__":
    cli()
