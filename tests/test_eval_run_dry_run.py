"""Unit & dry-run integration tests for the Protocol P-B EvaluationRunner (Phase 09, Step 9.5)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from eval.run_eval import DockerSUTManager, EvaluationRunner, PassThroughAblationCritic
from reqverify.reports.status_mapper import derive_status
from reqverify.schemas.contracts import ProbeResult


def test_eval_runner_handles_replicates(tmp_path: Path) -> None:
    """Executes dry-run replicates across clean + 2 mutants and validates eval_dataset.json."""
    out_dir = tmp_path / "results"
    runner = EvaluationRunner(
        output_dir=out_dir,
        variants=["clean", "M01", "M02"],
        replicates=2,
        arms=["reqverify", "critic_off", "zero_shot"],
        dry_run=True,
    )
    dataset = runner.run()

    dataset_path = out_dir / "eval_dataset.json"
    assert dataset_path.exists()
    persisted = json.loads(dataset_path.read_text(encoding="utf-8"))

    # 3 variants * 2 replicates * 3 arms = 18 run entries with distinct run_ids (Invariant D5)
    assert len(persisted["runs"]) == 18
    run_ids = [r["run_id"] for r in persisted["runs"]]
    assert len(set(run_ids)) == 18

    # Verify RQ1-RQ4 statistical outputs
    metrics = dataset["metrics"]
    assert "rq1" in metrics and metrics["rq1"]["recall"] >= 0.80
    assert "rq2" in metrics
    for arm in ("reqverify", "zero_shot"):
        assert "ece" in metrics["rq2"][arm]
        assert "brier" in metrics["rq2"][arm]
        assert "auroc" in metrics["rq2"][arm]
        assert len(metrics["rq2"][arm]["bin_counts"]) == 10

    assert "rq3_ablation" in metrics
    assert "p_value" in metrics["rq3_ablation"]["wilcoxon"]
    assert "rq4" in metrics
    assert "fault_detection_recall" in metrics["rq4"]["reqverify"]
    assert "clustered_ci" in metrics["rq4"]["reqverify"]


def test_docker_sut_manager_starts_healthchecks_and_cleans_up_on_error() -> None:
    """DockerSUTManager runs container, polls health check, and stops/removes even on failure."""
    commands: list[list[str]] = []

    def fake_cmd_runner(cmd: list[str]) -> str:
        commands.append(cmd)
        return "container-123\n"

    health_calls: list[str] = []

    def fake_health(url: str) -> bool:
        health_calls.append(url)
        return True

    manager = DockerSUTManager(
        host_port=3010,
        cmd_runner=fake_cmd_runner,
        health_probe=fake_health,
    )

    with pytest.raises(RuntimeError, match="boom"):
        with manager.managed_container("M01") as url:
            assert url == "http://localhost:3010"
            raise RuntimeError("boom")

    assert any(cmd[:3] == ["docker", "run", "-d"] and "techstore:m01" in cmd for cmd in commands)
    assert health_calls == ["http://localhost:3010/api/health"]
    assert any(cmd[:2] == ["docker", "stop"] for cmd in commands)
    assert any(cmd[:3] == ["docker", "rm", "-f"] for cmd in commands)


def test_critic_off_ablation_uses_single_pass_without_repair() -> None:
    """PassThroughAblationCritic approves iteration 1 cleanly without LLM calls."""
    critic = PassThroughAblationCritic()
    cond = {
        "source_requirement_id": "REQ-02",
        "condition_id": "C-02.1",
        "predicate_text": "Email validation rejects addresses without a TLD.",
        "is_testable": True,
    }

    pass_probe = ProbeResult(exit_code=0, outcome="passed", duration_s=0.1)
    fail_probe = ProbeResult(exit_code=1, outcome="assertion_failed", exception_type="AssertionError", duration_s=0.1)
    err_probe = ProbeResult(exit_code=1, outcome="runtime_error", exception_type="TimeoutError", duration_s=30.0)

    d1 = critic.review(cond, "script", pass_probe.model_dump(), "")
    assert d1.verdict == "APPROVE"
    assert derive_status(cond, pass_probe, d1).execution_status == "PASS"

    d2 = critic.review(cond, "script", fail_probe.model_dump(), "")
    assert d2.verdict == "APPROVE"
    assert derive_status(cond, fail_probe, d2).execution_status == "FAIL"

    d3 = critic.review(cond, "script", err_probe.model_dump(), "")
    assert d3.verdict == "APPROVE"
    assert derive_status(cond, err_probe, d3).execution_status == "ERROR"

    d4 = critic.reject_without_review("Safety violation")
    assert d4.verdict == "APPROVE"
    assert d4.assertion_validity_score == 0.0


def test_generate_charts_sample_data(tmp_path: Path) -> None:
    """Publication chart generator produces all 4 PDF/PNG figures and summary_table.md."""
    from eval.generate_charts import generate_all_artifacts

    charts_dir = tmp_path / "figures"
    produced = generate_all_artifacts(output_dir=charts_dir, use_sample_data=True)

    expected_files = [
        "fig1_reliability_diagram.png",
        "fig1_reliability_diagram.pdf",
        "fig2_roc_curves.png",
        "fig2_roc_curves.pdf",
        "fig3_fault_detection_matrix.png",
        "fig3_fault_detection_matrix.pdf",
        "fig4_critic_ablation.png",
        "fig4_critic_ablation.pdf",
        "summary_table.md",
    ]
    for fname in expected_files:
        fpath = charts_dir / fname
        assert fpath.exists(), f"Missing generated artifact {fpath}"
        assert fpath.stat().st_size > 0
        assert fname in produced

    table_text = (charts_dir / "summary_table.md").read_text(encoding="utf-8")
    assert "ReqVerify" in table_text
    assert "Zero-Shot" in table_text
    assert "Wilcoxon" in table_text
