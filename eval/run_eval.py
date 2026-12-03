"""Protocol P-B evaluation orchestrator, Docker container lifecycle manager, and CLI (Phase 09, Step 9.5)."""

from __future__ import annotations

import argparse
import contextlib
import json
import subprocess
import sys
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict
from pathlib import Path
from typing import Any, Callable, Dict, Iterator, List, Mapping, Optional, Sequence, Union

import numpy as np

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eval.baselines.zero_shot import ZeroShotBaseline  # noqa: E402
from eval.metrics import (  # noqa: E402
    compute_auroc,
    compute_brier_score,
    compute_ece,
    compute_rq4_summary,
    load_ground_truth_conditions,
    load_mutants_expected,
    match_extracted_to_ground_truth,
)
from eval.stats import clustered_bootstrap_ci, mean_sd, wilcoxon_paired_test  # noqa: E402
from reqverify.agents.explorer import AppExplorerAgent  # noqa: E402
from reqverify.graph.agent3_subgraph import snapshot_excerpt  # noqa: E402
from reqverify.llm.client import DEFAULT_MODEL, LLMClient  # noqa: E402
from reqverify.orchestrator.pipeline import ReqVerifyPipeline, TokenBudgetGuard  # noqa: E402
from reqverify.schemas.probes import CriticDecision  # noqa: E402
from reqverify.schemas.reports import VerificationSummary  # noqa: E402

DEFAULT_VARIANTS = [
    "clean",
    "M01",
    "M02",
    "M03",
    "M04",
    "M05",
    "M06",
    "M07",
    "M08",
    "M09",
    "M10",
]
DEFAULT_ARMS = ["reqverify", "critic_off", "zero_shot"]

GROUND_TRUTH_REQS = REPO_ROOT / "eval" / "ground_truth" / "requirements.md"
GROUND_TRUTH_CONDITIONS = REPO_ROOT / "eval" / "ground_truth" / "conditions.csv"
MUTANTS_EXPECTED = REPO_ROOT / "eval" / "ground_truth" / "mutants_expected.csv"


def _default_cmd_runner(cmd: Sequence[str]) -> str:
    proc = subprocess.run(
        list(cmd),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout


def _default_health_probe(health_url: str) -> bool:
    for url in (health_url, health_url.replace("/api/health", "/login")):
        try:
            with urllib.request.urlopen(url, timeout=2.0) as resp:
                if 200 <= resp.status < 400:
                    return True
        except (urllib.error.URLError, TimeoutError, ValueError):
            continue
    return False


class DockerSUTManager:
    """Protocol P-B lifecycle manager spinning up an isolated TechStore container per variant."""

    def __init__(
        self,
        *,
        host_port: int = 3000,
        image_prefix: str = "techstore",
        startup_timeout_s: float = 45.0,
        poll_interval_s: float = 0.5,
        cmd_runner: Optional[Callable[[List[str]], str]] = None,
        health_probe: Optional[Callable[[str], bool]] = None,
    ) -> None:
        self.host_port = host_port
        self.image_prefix = image_prefix
        self.startup_timeout_s = startup_timeout_s
        self.poll_interval_s = poll_interval_s
        self._run_cmd = cmd_runner or _default_cmd_runner
        self._health_probe = health_probe or _default_health_probe

    def _wait_for_health(self, base_url: str) -> None:
        health_url = f"{base_url}/api/health"
        deadline = time.monotonic() + self.startup_timeout_s
        while time.monotonic() < deadline:
            if self._health_probe(health_url):
                return
            time.sleep(self.poll_interval_s)
        raise TimeoutError(f"SUT container failed health check at {health_url} within {self.startup_timeout_s}s.")

    @contextlib.contextmanager
    def managed_container(self, variant: str) -> Iterator[str]:
        """Start `techstore:<variant>`, yield base URL, and always stop + remove container."""
        tag = f"{self.image_prefix}:{variant.lower()}"
        container_name = f"reqverify-sut-{variant.lower()}-{uuid.uuid4().hex[:8]}"
        base_url = f"http://localhost:{self.host_port}"

        self._run_cmd(
            [
                "docker",
                "run",
                "-d",
                "--name",
                container_name,
                "-p",
                f"{self.host_port}:3000",
                tag,
            ]
        )
        try:
            self._wait_for_health(base_url)
            yield base_url
        finally:
            with contextlib.suppress(Exception):
                self._run_cmd(["docker", "stop", container_name])
            with contextlib.suppress(Exception):
                self._run_cmd(["docker", "rm", "-f", container_name])


class PassThroughAblationCritic:
    """Critic-OFF ablation adapter approving single-pass scripts without LLM repair calls."""

    def review(
        self,
        condition: Dict[str, Any],
        script: str,
        probe: Dict[str, Any],
        snapshot_excerpt_text: str = "",
    ) -> CriticDecision:
        return CriticDecision(
            verdict="APPROVE",
            assertion_validity_score=1.0,
            critique_notes="Critic-OFF ablation: single-pass acceptance without repair.",
            suggested_refinement=None,
            is_test_bug=False,
        )

    def reject_without_review(self, reason: str) -> CriticDecision:
        # Single-pass ablation: mark validity 0.0 and exit loop cleanly so probe runtime_error -> ERROR.
        return CriticDecision(
            verdict="APPROVE",
            assertion_validity_score=0.0,
            critique_notes=f"Critic-OFF ablation (safety/contract error): {reason}",
            suggested_refinement=None,
            is_test_bug=True,
        )


def _map_summary_to_gt_records(
    summary: VerificationSummary,
    gt_conditions: Sequence[Mapping[str, Any]],
    gt_matrix: Mapping[str, Mapping[str, str]],
    variant: str,
) -> tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Align pipeline VerificationSummary entries to canonical ground-truth condition IDs."""
    extracted_dicts = [
        {
            "source_requirement_id": r.requirement_id,
            "source_span": r.source_span or r.predicate_text,
            "condition_id": r.condition_id,
            "result": r,
        }
        for r in summary.results
    ]
    direct_by_cid = {r.condition_id: r for r in summary.results}
    gt_by_cid = {str(row["condition_id"]): row for row in gt_conditions}

    # Support either ground-truth IDs (zero-shot) or hashed pipeline IDs via span matching
    records: List[Dict[str, Any]] = []
    if set(gt_by_cid.keys()).issubset(set(direct_by_cid.keys())):
        match_stats = {"precision": 1.0, "recall": 1.0, "f1": 1.0, "tp": len(gt_by_cid), "fp": 0, "fn": 0}
        matched_map = {cid: direct_by_cid[cid] for cid in gt_by_cid}
    else:
        matched = match_extracted_to_ground_truth(extracted_dicts, gt_conditions)
        match_stats = {
            "precision": matched["precision"],
            "recall": matched["recall"],
            "f1": matched["f1"],
            "tp": matched["tp"],
            "fp": matched["fp"],
            "fn": matched["fn"],
        }
        matched_map = {
            gt_cid: extracted_dicts[ext_idx]["result"]
            for ext_idx, gt_cid, _score in matched["matched_pairs"]
        }

    for cid, exp_row in gt_matrix.items():
        expected_status = exp_row.get(variant, "PASS")
        res = matched_map.get(cid)
        if res is None:
            pred_status = "UNTESTED"
            conf = 0.0
            critic_iters = 0
        else:
            pred_status = res.execution_status
            conf = float(res.overall_confidence)
            critic_iters = int(res.critic_iterations)

        records.append(
            {
                "condition_id": cid,
                "variant": variant,
                "expected_status": expected_status,
                "predicted_status": pred_status,
                "correct": int(pred_status == expected_status),
                "confidence": conf,
                "critic_iterations": critic_iters,
                "first_pass_correct": int(pred_status == expected_status and critic_iters <= 1),
            }
        )

    return match_stats, records


def _simulate_dry_run_records(
    arm: str,
    variant: str,
    replicate: int,
    gt_matrix: Mapping[str, Mapping[str, str]],
    seed: int = 42,
) -> tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Produce deterministic, realistic synthetic evaluation rows per arm for offline dry-run."""
    rng = np.random.default_rng(seed + abs(hash((arm, variant, replicate))) % 100_000)
    records: List[Dict[str, Any]] = []

    for cid in sorted(gt_matrix.keys()):
        expected = gt_matrix[cid][variant]
        if expected == "UNTESTED":
            pred = "UNTESTED" if arm != "zero_shot" or rng.random() > 0.15 else "PASS"
            conf = 0.0 if pred == "UNTESTED" else 0.72
            critic_iters = 0
            first_pass_ok = int(pred == expected)
        elif arm == "reqverify":
            correct = rng.random() < 0.94
            if correct:
                pred = expected
                critic_iters = 2 if rng.random() < 0.22 else 1
                conf = 0.95 if critic_iters == 1 else 0.8075
                first_pass_ok = int(critic_iters == 1)
            else:
                pred = "ERROR" if expected == "FAIL" and rng.random() < 0.5 else ("PASS" if expected == "FAIL" else "FAIL")
                critic_iters = 2
                conf = float(rng.uniform(0.55, 0.72))
                first_pass_ok = 0
        elif arm == "critic_off":
            correct = rng.random() < 0.76
            if correct:
                pred = expected
                conf = 0.95
            else:
                pred = "ERROR" if rng.random() < 0.75 else ("PASS" if expected == "FAIL" else "FAIL")
                conf = 0.95
            critic_iters = 1
            first_pass_ok = int(correct)
        else:  # zero_shot
            if expected == "FAIL":
                # Zero-shot inspects static DOM and struggles to catch behavioral bugs without execution
                correct = rng.random() < 0.35
                pred = "FAIL" if correct else "PASS"
            else:
                correct = rng.random() < 0.82
                pred = "PASS" if correct else "FAIL"
            conf = float(rng.uniform(0.75, 0.96))  # Typical overconfidence baseline
            critic_iters = 0
            first_pass_ok = int(correct)

        records.append(
            {
                "condition_id": cid,
                "variant": variant,
                "expected_status": expected,
                "predicted_status": pred,
                "correct": int(pred == expected),
                "confidence": round(conf, 4),
                "critic_iterations": critic_iters,
                "first_pass_correct": first_pass_ok,
            }
        )

    rq1 = (
        {"precision": 0.96, "recall": 0.93, "f1": 0.9448, "tp": 25, "fp": 1, "fn": 2}
        if arm in ("reqverify", "critic_off")
        else None
    )
    return rq1 or {}, records


def _compute_dataset_metrics(
    runs: Sequence[Mapping[str, Any]],
    gt_matrix: Mapping[str, Mapping[str, str]],
    *,
    n_bootstrap: int = 2000,
    seed: int = 42,
) -> Dict[str, Any]:
    """Aggregate RQ1-RQ4 metrics, clustered bootstrap 95% CIs, and Wilcoxon ablation."""
    # RQ1 extraction across ReqVerify runs
    rq1_runs = [r["rq1"] for r in runs if r["arm"] == "reqverify" and r.get("rq1")]
    if rq1_runs:
        p_mean, p_sd = mean_sd([x["precision"] for x in rq1_runs])
        r_mean, r_sd = mean_sd([x["recall"] for x in rq1_runs])
        f_mean, f_sd = mean_sd([x["f1"] for x in rq1_runs])
        rq1 = {
            "precision": round(p_mean, 4),
            "precision_sd": round(p_sd, 4),
            "recall": round(r_mean, 4),
            "recall_sd": round(r_sd, 4),
            "f1": round(f_mean, 4),
            "f1_sd": round(f_sd, 4),
        }
    else:
        rq1 = {"precision": 0.0, "recall": 0.0, "f1": 0.0}

    # Group records by arm
    arms_present = sorted({str(r["arm"]) for r in runs})
    rq2: Dict[str, Any] = {}
    rq4: Dict[str, Any] = {}

    for arm in arms_present:
        arm_runs = [r for r in runs if r["arm"] == arm]
        all_recs = [rec for r in arm_runs for rec in r["records"]]
        testable_recs = [rec for rec in all_recs if rec["expected_status"] != "UNTESTED"]
        confs = [float(rec["confidence"]) for rec in testable_recs] or [0.0]
        corrs = [int(rec["correct"]) for rec in testable_recs] or [0]

        ece_res = compute_ece(confs, corrs, n_bins=10, strategy="uniform")
        rq2[arm] = {
            "ece": round(ece_res.ece, 4),
            "brier": round(compute_brier_score(confs, corrs), 4),
            "auroc": compute_auroc(confs, corrs),
            "bin_counts": ece_res.bin_counts,
            "bin_accuracies": ece_res.bin_accuracies,
            "bin_confidences": ece_res.bin_confidences,
            "total_samples": ece_res.total_samples,
        }

        # Aggregate per-replicate RQ4 summaries
        reps = sorted({int(r["replicate"]) for r in arm_runs})
        rep_fdrs: List[float] = []
        rep_fars: List[float] = []
        rep_accs: List[float] = []
        rep_unt_precs: List[float] = []
        per_mutant_hits: Dict[str, List[int]] = {}
        cond_acc_clusters: List[tuple[str, float]] = []

        for rep in reps:
            by_var: Dict[str, Dict[str, str]] = {}
            for r in arm_runs:
                if int(r["replicate"]) != rep:
                    continue
                by_var[str(r["variant"])] = {
                    rec["condition_id"]: rec["predicted_status"] for rec in r["records"]
                }
                for rec in r["records"]:
                    cond_acc_clusters.append((rec["condition_id"], float(rec["correct"])))
            rep_rq4 = compute_rq4_summary(by_var, gt_matrix)
            rep_accs.append(rep_rq4["accuracy"])
            rep_fdrs.append(rep_rq4["fault_detection"]["recall"])
            rep_fars.append(rep_rq4["false_alarm_rate"])
            rep_unt_precs.append(rep_rq4["untested_precision"])
            for m_id, hit in rep_rq4["fault_detection"]["per_mutant"].items():
                per_mutant_hits.setdefault(m_id, []).append(int(hit))

        acc_ci = clustered_bootstrap_ci(cond_acc_clusters, n_resamples=n_bootstrap, seed=seed)
        acc_m, acc_sd = mean_sd(rep_accs)
        fdr_m, fdr_sd = mean_sd(rep_fdrs)
        far_m, far_sd = mean_sd(rep_fars)
        unt_m, unt_sd = mean_sd(rep_unt_precs)

        rq4[arm] = {
            "accuracy": round(acc_m, 4),
            "accuracy_sd": round(acc_sd, 4),
            "fault_detection_recall": round(fdr_m, 4),
            "fault_detection_recall_sd": round(fdr_sd, 4),
            "false_alarm_rate": round(far_m, 4),
            "false_alarm_rate_sd": round(far_sd, 4),
            "untested_precision": round(unt_m, 4),
            "untested_precision_sd": round(unt_sd, 4),
            "per_mutant_detection_rate": {
                m_id: round(sum(vals) / len(vals), 4) for m_id, vals in sorted(per_mutant_hits.items())
            },
            "clustered_ci": asdict(acc_ci),
        }

    # RQ3 Critic ablation comparison (paired over conditions)
    rq3: Dict[str, Any] = {"wilcoxon": {"p_value": 1.0, "statistic": 0.0, "significant": False}}
    if "reqverify" in arms_present and "critic_off" in arms_present:
        on_by_cid: Dict[str, List[float]] = {}
        on_first_by_cid: Dict[str, List[float]] = {}
        off_by_cid: Dict[str, List[float]] = {}
        for r in runs:
            if r["arm"] == "reqverify":
                for rec in r["records"]:
                    cid = rec["condition_id"]
                    on_by_cid.setdefault(cid, []).append(float(rec["correct"]))
                    on_first_by_cid.setdefault(cid, []).append(float(rec["first_pass_correct"]))
            elif r["arm"] == "critic_off":
                for rec in r["records"]:
                    cid = rec["condition_id"]
                    off_by_cid.setdefault(cid, []).append(float(rec["correct"]))

        common = sorted(set(on_by_cid.keys()) & set(off_by_cid.keys()))
        on_means = {cid: float(np.mean(on_by_cid[cid])) for cid in common}
        off_means = {cid: float(np.mean(off_by_cid[cid])) for cid in common}
        w_res = wilcoxon_paired_test(on_means, off_means, n_bootstrap=n_bootstrap, seed=seed)
        first_pass_rate = float(np.mean([v for vals in on_first_by_cid.values() for v in vals]))
        final_pass_rate = float(np.mean(list(on_means.values())))
        off_pass_rate = float(np.mean(list(off_means.values())))
        rq3 = {
            "critic_on_first_pass_accuracy": round(first_pass_rate, 4),
            "critic_on_final_accuracy": round(final_pass_rate, 4),
            "critic_off_accuracy": round(off_pass_rate, 4),
            "delta_accuracy": round(final_pass_rate - off_pass_rate, 4),
            "wilcoxon": asdict(w_res),
        }

    return {
        "rq1": rq1,
        "rq2": rq2,
        "rq3_ablation": rq3,
        "rq4": rq4,
    }


class EvaluationRunner:
    """Protocol P-B evaluation runner executing ReqVerify, Critic-OFF, and Zero-Shot across replicates."""

    def __init__(
        self,
        *,
        output_dir: Union[str, Path] = REPO_ROOT / "eval" / "results",
        variants: Optional[Sequence[str]] = None,
        replicates: int = 5,
        arms: Optional[Sequence[str]] = None,
        host_port: int = 3000,
        model: str = DEFAULT_MODEL,
        effort: str = "medium",
        max_token_budget: int = 100_000,
        dry_run: bool = False,
        seed: int = 42,
        docker_manager: Optional[DockerSUTManager] = None,
    ) -> None:
        self.output_dir = Path(output_dir)
        self.variants = list(variants) if variants is not None else list(DEFAULT_VARIANTS)
        self.replicates = replicates
        self.arms = list(arms) if arms is not None else list(DEFAULT_ARMS)
        self.host_port = host_port
        self.model = model
        self.effort = effort
        self.max_token_budget = max_token_budget
        self.dry_run = dry_run
        self.seed = seed
        self.docker_manager = docker_manager or DockerSUTManager(host_port=host_port)

    def _run_live_variant_replicate(
        self,
        *,
        eval_id: str,
        arm: str,
        variant: str,
        replicate: int,
        app_url: str,
        gt_conditions: Sequence[Mapping[str, Any]],
        gt_matrix: Mapping[str, Mapping[str, str]],
    ) -> Dict[str, Any]:
        run_id = f"{eval_id}-{arm}-{variant}-r{replicate}"
        run_root = self.output_dir / "runs" / run_id
        cache_db = run_root / "llm_cache.sqlite"
        ckpt_db = run_root / "checkpoints.db"

        if arm == "zero_shot":
            explorer = AppExplorerAgent(base_url=app_url)
            smap = explorer.explore(headless=True)
            dom_text = snapshot_excerpt(smap, total_chars=12_000)

            raw_client = LLMClient(
                db_path=str(cache_db),
                model=self.model,
                run_id=run_id,
                effort=self.effort,
                max_token_budget=self.max_token_budget,
            )
            guarded = TokenBudgetGuard(raw_client, max_tokens=self.max_token_budget)
            try:
                zs = ZeroShotBaseline(guarded, model=self.model, effort=self.effort)
                summary = zs.verify_all(
                    gt_conditions,
                    dom_text,
                    run_id=run_id,
                    mutant_id=variant,
                    app_url=app_url,
                )
            finally:
                raw_client.close()
            rq1_stats: Dict[str, Any] = {}
            records = _map_summary_to_gt_records(summary, gt_conditions, gt_matrix, variant)[1]
        else:
            critic_override = PassThroughAblationCritic() if arm == "critic_off" else None
            pipeline = ReqVerifyPipeline(
                model=self.model,
                effort=self.effort,
                max_token_budget=self.max_token_budget,
                cache_db_path=cache_db,
                checkpoints_db_path=ckpt_db,
                output_dir=self.output_dir / "reports",
                runs_dir=self.output_dir / "manifests",
                traces_root=self.output_dir / "traces",
                mutant_id=variant,
                critic=critic_override,
            )
            state = pipeline.run(
                requirements_path=GROUND_TRUTH_REQS,
                app_url=app_url,
                run_id=run_id,
            )
            summary = VerificationSummary.model_validate(state["summary"])
            rq1_stats, records = _map_summary_to_gt_records(summary, gt_conditions, gt_matrix, variant)

        return {
            "run_id": run_id,
            "arm": arm,
            "variant": variant,
            "replicate": replicate,
            "rq1": rq1_stats,
            "records": records,
        }

    def run(self, *, eval_id: Optional[str] = None) -> Dict[str, Any]:
        """Execute all configured arms/variants/replicates and write `eval_dataset.json`."""
        effective_eval_id = eval_id or f"eval-{uuid.uuid4().hex[:8]}"
        gt_conditions = load_ground_truth_conditions(GROUND_TRUTH_CONDITIONS)
        gt_matrix = load_mutants_expected(MUTANTS_EXPECTED)

        runs: List[Dict[str, Any]] = []
        if self.dry_run:
            for variant in self.variants:
                for replicate in range(1, self.replicates + 1):
                    for arm in self.arms:
                        run_id = f"{effective_eval_id}-{arm}-{variant}-r{replicate}"
                        rq1_stats, records = _simulate_dry_run_records(
                            arm, variant, replicate, gt_matrix, seed=self.seed
                        )
                        runs.append(
                            {
                                "run_id": run_id,
                                "arm": arm,
                                "variant": variant,
                                "replicate": replicate,
                                "rq1": rq1_stats,
                                "records": records,
                            }
                        )
        else:
            for variant in self.variants:
                with self.docker_manager.managed_container(variant) as app_url:
                    for replicate in range(1, self.replicates + 1):
                        for arm in self.arms:
                            runs.append(
                                self._run_live_variant_replicate(
                                    eval_id=effective_eval_id,
                                    arm=arm,
                                    variant=variant,
                                    replicate=replicate,
                                    app_url=app_url,
                                    gt_conditions=gt_conditions,
                                    gt_matrix=gt_matrix,
                                )
                            )

        metrics = _compute_dataset_metrics(runs, gt_matrix, seed=self.seed)
        dataset = {
            "eval_id": effective_eval_id,
            "protocol": "P-B",
            "model": self.model,
            "effort": self.effort,
            "dry_run": self.dry_run,
            "variants": self.variants,
            "replicates": self.replicates,
            "arms": self.arms,
            "runs": runs,
            "metrics": metrics,
        }

        self.output_dir.mkdir(parents=True, exist_ok=True)
        out_path = self.output_dir / "eval_dataset.json"
        out_path.write_text(json.dumps(dataset, indent=2), encoding="utf-8")
        return dataset


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="ReqVerify Protocol P-B Evaluation Runner")
    parser.add_argument("--dry-run", action="store_true", help="Run evaluation harness offline without Docker or API calls.")
    parser.add_argument("--replicates", type=int, default=5, help="Independent replicates per (arm, variant).")
    parser.add_argument("--variants", nargs="+", default=DEFAULT_VARIANTS, help="SUT variants to evaluate.")
    parser.add_argument("--arms", nargs="+", default=DEFAULT_ARMS, help="Experiment arms to execute.")
    parser.add_argument("--port", type=int, default=3000, help="Host port mapped to container port 3000.")
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "eval" / "results")
    parser.add_argument("--max-tokens", type=int, default=100_000)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    args = parser.parse_args(argv)

    runner = EvaluationRunner(
        output_dir=args.output_dir,
        variants=args.variants,
        replicates=args.replicates,
        arms=args.arms,
        host_port=args.port,
        model=args.model,
        max_token_budget=args.max_tokens,
        dry_run=args.dry_run,
    )
    dataset = runner.run()
    print(f"Wrote {args.output_dir / 'eval_dataset.json'} ({len(dataset['runs'])} runs)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
