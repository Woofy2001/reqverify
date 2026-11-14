"""CLI tests for reqverify entrypoint (`run`, `inspect`, `version`) (Step 8.4)."""

from __future__ import annotations

import json
import warnings
from pathlib import Path

from click.testing import CliRunner

from reqverify.cli.main import cli


def _write_cli_requirements(tmp_path: Path) -> Path:
    req_file = tmp_path / "requirements.md"
    req_file.write_text(
        "# TechStore CLI Spec\n\n"
        "### REQ-01: Catalog Visibility\n"
        "The application shall display the Product Catalog heading after sign-in.\n\n"
        "### REQ-09: Internal Connection Pool\n"
        "The backend service pool shall stay below 20 connections without UI visibility.\n",
        encoding="utf-8",
    )
    return req_file


def test_cli_help() -> None:
    """`reqverify --help` and `reqverify run --help` list expected commands and options."""
    runner = CliRunner()
    root_res = runner.invoke(cli, ["--help"])
    assert root_res.exit_code == 0
    assert "run" in root_res.output
    assert "inspect" in root_res.output
    assert "version" in root_res.output

    run_res = runner.invoke(cli, ["run", "--help"])
    assert run_res.exit_code == 0
    for flag in ("--requirements", "--app-url", "--dry-run", "--max-tokens"):
        assert flag in run_res.output


def test_cli_missing_args(tmp_path: Path) -> None:
    """Missing required options or unknown run IDs return clean non-zero exits."""
    runner = CliRunner()

    missing_req = runner.invoke(cli, ["run"])
    assert missing_req.exit_code != 0
    assert "--requirements" in missing_req.output

    missing_inspect = runner.invoke(cli, ["inspect"])
    assert missing_inspect.exit_code != 0

    unknown_inspect = runner.invoke(
        cli,
        [
            "inspect",
            "does-not-exist",
            "--output-dir",
            str(tmp_path / "reports"),
            "--runs-dir",
            str(tmp_path / "runs"),
        ],
    )
    assert unknown_inspect.exit_code != 0


def test_cli_dry_run_offline(tmp_path: Path, monkeypatch) -> None:
    """`reqverify run --dry-run` runs the full pipeline offline and writes all artifacts."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    req_file = _write_cli_requirements(tmp_path)
    out_dir = tmp_path / "reports"
    runs_dir = tmp_path / "runs"
    checkpoints_db = tmp_path / "checkpoints.db"
    traces_dir = tmp_path / "traces"

    runner = CliRunner()
    res = runner.invoke(
        cli,
        [
            "run",
            "--requirements",
            str(req_file),
            "--app-url",
            "http://localhost:3000",
            "--run-id",
            "cli-dry-001",
            "--output-dir",
            str(out_dir),
            "--runs-dir",
            str(runs_dir),
            "--checkpoints-db",
            str(checkpoints_db),
            "--traces-root",
            str(traces_dir),
            "--dry-run",
        ],
    )
    assert res.exit_code == 0, res.output
    assert "cli-dry-001" in res.output

    results_json = out_dir / "cli-dry-001" / "results.json"
    report_html = out_dir / "cli-dry-001" / "report.html"
    manifest_json = runs_dir / "cli-dry-001" / "manifest.json"
    assert results_json.exists()
    assert report_html.exists()
    assert manifest_json.exists()
    assert checkpoints_db.exists()

    payload = json.loads(results_json.read_text(encoding="utf-8"))
    assert payload["total_conditions"] == 2
    assert payload["status_counts"]["PASS"] == 1
    assert payload["status_counts"]["UNTESTED"] == 1


def test_cli_inspect_and_version(tmp_path: Path, monkeypatch) -> None:
    """`reqverify inspect` prints persisted run artifacts and `version` emits clean metadata."""
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    req_file = _write_cli_requirements(tmp_path)
    out_dir = tmp_path / "reports"
    runs_dir = tmp_path / "runs"
    checkpoints_db = tmp_path / "checkpoints.db"

    runner = CliRunner()
    run_res = runner.invoke(
        cli,
        [
            "run",
            "--requirements",
            str(req_file),
            "--run-id",
            "cli-inspect-001",
            "--output-dir",
            str(out_dir),
            "--runs-dir",
            str(runs_dir),
            "--checkpoints-db",
            str(checkpoints_db),
            "--dry-run",
        ],
    )
    assert run_res.exit_code == 0, run_res.output

    inspect_res = runner.invoke(
        cli,
        [
            "inspect",
            "cli-inspect-001",
            "--output-dir",
            str(out_dir),
            "--runs-dir",
            str(runs_dir),
            "--checkpoints-db",
            str(checkpoints_db),
            "--json",
        ],
    )
    assert inspect_res.exit_code == 0, inspect_res.output
    inspected = json.loads(inspect_res.output)
    assert inspected["run_id"] == "cli-inspect-001"
    assert inspected["total_conditions"] == 2
    assert inspected["status_counts"]["PASS"] == 1
    assert len(inspected["checkpoint_threads"]) == 1

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always")
        ver_res = runner.invoke(cli, ["version"])
    assert ver_res.exit_code == 0
    assert "reqverify" in ver_res.output.lower()
    click_dep_warnings = [w for w in caught if issubclass(w.category, DeprecationWarning)]
    assert not click_dep_warnings
