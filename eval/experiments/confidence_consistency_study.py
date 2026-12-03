"""Verbalized Confidence vs Cross-Replicate Verdict Entropy Study (Phase 10, Step 10.3)."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Union

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
from scipy.stats import pearsonr, spearmanr  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eval.metrics import load_ground_truth_conditions  # noqa: E402

GROUND_TRUTH_CONDITIONS = REPO_ROOT / "eval" / "ground_truth" / "conditions.csv"
OUR_COLOR = "#E76F51"


def compute_binary_verdict_entropy(verdicts: Sequence[str]) -> float:
    """Compute Shannon binary entropy H(C) in bits over PASS/FAIL verdicts."""
    filtered = [str(v).upper() for v in verdicts if str(v).upper() in ("PASS", "FAIL")]
    n = len(filtered)
    if n == 0:
        return 0.0

    pass_count = sum(1 for v in filtered if v == "PASS")
    fail_count = n - pass_count
    entropy = 0.0
    for count in (pass_count, fail_count):
        if count > 0:
            p = count / n
            entropy -= p * math.log2(p)
    return float(max(0.0, min(1.0, entropy)))


def _safe_correlation(xs: np.ndarray, ys: np.ndarray) -> tuple[Optional[float], Optional[float], Optional[float], Optional[float]]:
    if len(xs) < 3 or np.isclose(np.std(xs), 0.0) or np.isclose(np.std(ys), 0.0):
        return None, None, None, None
    rho, sp_p = spearmanr(xs, ys)
    r, pe_p = pearsonr(xs, ys)
    return (
        None if math.isnan(float(rho)) else float(rho),
        None if math.isnan(float(sp_p)) else float(sp_p),
        None if math.isnan(float(r)) else float(r),
        None if math.isnan(float(pe_p)) else float(pe_p),
    )


def analyze_confidence_vs_consistency(
    condition_records: Sequence[Mapping[str, Any]],
) -> Dict[str, Any]:
    """Compute per-condition cross-replicate entropy, predictability (1 - H), and correlations."""
    grouped: Dict[str, List[Mapping[str, Any]]] = defaultdict(list)
    for rec in condition_records:
        grouped[str(rec["condition_id"])].append(rec)

    per_condition: List[Dict[str, Any]] = []
    confs: List[float] = []
    preds: List[float] = []

    for cid in sorted(grouped.keys()):
        rows = grouped[cid]
        statuses = [str(r["predicted_status"]).upper() for r in rows]
        binary = [s for s in statuses if s in ("PASS", "FAIL")]
        if not binary:
            continue

        mean_conf = float(np.mean([float(r["confidence"]) for r in rows]))
        entropy = compute_binary_verdict_entropy(binary)
        predictability = 1.0 - entropy
        pass_rate = sum(1 for s in binary if s == "PASS") / len(binary)

        per_condition.append(
            {
                "condition_id": cid,
                "n_replicates": len(binary),
                "mean_confidence": round(mean_conf, 4),
                "entropy_bits": round(entropy, 4),
                "predictability": round(predictability, 4),
                "pass_rate": round(pass_rate, 4),
            }
        )
        confs.append(mean_conf)
        preds.append(predictability)

    xs = np.asarray(confs, dtype=float)
    ys = np.asarray(preds, dtype=float)
    rho, sp_p, r, pe_p = _safe_correlation(xs, ys)

    return {
        "n_conditions": len(per_condition),
        "mean_confidence": round(float(np.mean(xs)), 4) if len(xs) else 0.0,
        "mean_predictability": round(float(np.mean(ys)), 4) if len(ys) else 0.0,
        "spearman_rho": None if rho is None else round(rho, 4),
        "spearman_p": None if sp_p is None else float(sp_p),
        "pearson_r": None if r is None else round(r, 4),
        "pearson_p": None if pe_p is None else float(pe_p),
        "conditions": per_condition,
    }


def plot_confidence_vs_predictability(
    analysis: Mapping[str, Any],
    output_dir: Union[str, Path],
) -> Dict[str, Path]:
    """Generate publication-style scatter plot of mean confidence vs predictability (1 - H)."""
    plt.rcParams.update(
        {
            "font.family": "serif",
            "font.serif": ["Times New Roman", "DejaVu Serif"],
            "font.size": 10,
            "axes.titlesize": 11,
            "axes.titleweight": "bold",
            "axes.labelsize": 10,
            "legend.fontsize": 8.5,
            "legend.frameon": False,
            "figure.dpi": 300,
            "savefig.dpi": 300,
            "savefig.bbox": "tight",
            "axes.spines.top": False,
            "axes.spines.right": False,
            "axes.grid": True,
            "grid.alpha": 0.15,
            "grid.linestyle": "-",
        }
    )

    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    rows = analysis.get("conditions", [])
    xs = np.asarray([r["mean_confidence"] for r in rows], dtype=float)
    ys = np.asarray([r["predictability"] for r in rows], dtype=float)

    fig, ax = plt.subplots(figsize=(4.6, 3.6))
    if len(xs) > 0:
        ax.scatter(
            xs,
            ys,
            color=OUR_COLOR,
            edgecolors="white",
            linewidths=0.6,
            s=48,
            alpha=0.9,
            label="Ground-truth conditions",
            zorder=3,
        )
        if len(xs) >= 2 and not np.isclose(np.std(xs), 0.0):
            slope, intercept = np.polyfit(xs, ys, 1)
            line_x = np.linspace(max(0.0, float(xs.min()) - 0.03), min(1.0, float(xs.max()) + 0.03), 50)
            ax.plot(line_x, np.clip(slope * line_x + intercept, 0.0, 1.05), linestyle="--", color="#264653", linewidth=1.5, label="Linear trend")

    rho = analysis.get("spearman_rho")
    sp_p = analysis.get("spearman_p")
    if rho is not None and sp_p is not None:
        stat_label = f"Spearman ρ = {rho:.3f} (p = {sp_p:.3g})"
    else:
        stat_label = "Insufficient variance for correlation"

    ax.set_xlabel("Mean Overall Confidence")
    ax.set_ylabel("Cross-Replicate Predictability  1 − H(C)")
    ax.set_xlim(0.35, 1.02)
    ax.set_ylim(-0.05, 1.08)
    ax.set_title(f"Confidence vs. Replicate Consistency\n({stat_label})")
    ax.legend(loc="lower right")

    produced: Dict[str, Path] = {}
    for ext in ("png", "pdf"):
        fpath = out_dir / f"confidence_vs_entropy.{ext}"
        fig.savefig(fpath, dpi=300)
        produced[f"confidence_vs_entropy.{ext}"] = fpath
    plt.close(fig)
    return produced


def _synthesize_dry_run_replicates(replicates: int = 10, seed: int = 42) -> List[Dict[str, Any]]:
    """Synthesize realistic multi-replicate confidence/verdict records across UI conditions."""
    rng = np.random.default_rng(seed)
    gt_rows = [r for r in load_ground_truth_conditions(GROUND_TRUTH_CONDITIONS) if r["ui_observable"]]
    records: List[Dict[str, Any]] = []

    for idx, row in enumerate(gt_rows):
        cid = str(row["condition_id"])
        # Mix deterministic exact-locator conditions (high conf) with ambiguous/nth conditions
        if idx % 5 == 4:
            base_conf = float(rng.uniform(0.55, 0.70))
            pass_prob = 0.65
        elif idx % 3 == 2:
            base_conf = float(rng.uniform(0.75, 0.85))
            pass_prob = 0.88
        else:
            base_conf = 0.95
            pass_prob = 0.98

        for rep in range(1, replicates + 1):
            status = "PASS" if rng.random() < pass_prob else "FAIL"
            conf = round(min(1.0, max(0.0, base_conf + float(rng.normal(0.0, 0.02)))), 4)
            records.append(
                {
                    "condition_id": cid,
                    "replicate": rep,
                    "predicted_status": status,
                    "confidence": conf,
                }
            )
    return records


def _load_records_from_eval_dataset(input_path: Path, arm: str = "reqverify") -> List[Dict[str, Any]]:
    dataset = json.loads(input_path.read_text(encoding="utf-8"))
    records: List[Dict[str, Any]] = []
    for run in dataset.get("runs", []):
        if run.get("arm") != arm or str(run.get("variant")) != "clean":
            continue
        rep = int(run.get("replicate", 1))
        for rec in run.get("records", []):
            records.append(
                {
                    "condition_id": rec["condition_id"],
                    "replicate": rep,
                    "predicted_status": rec["predicted_status"],
                    "confidence": float(rec["confidence"]),
                }
            )
    return records


def run_confidence_consistency_study(
    *,
    input_path: Optional[Union[str, Path]] = None,
    dry_run: bool = True,
    replicates: int = 10,
    output_dir: Union[str, Path] = REPO_ROOT / "eval" / "charts",
    seed: int = 42,
) -> Dict[str, Any]:
    """Run confidence-vs-consistency analysis and emit figures + JSON summary."""
    use_dry = dry_run or input_path is None or not Path(input_path).exists()
    records = (
        _synthesize_dry_run_replicates(replicates=replicates, seed=seed)
        if use_dry
        else _load_records_from_eval_dataset(Path(input_path))
    )

    analysis = analyze_confidence_vs_consistency(records)
    plot_confidence_vs_predictability(analysis, output_dir)

    out_dir = Path(output_dir)
    payload = {
        "study": "confidence_vs_replicate_consistency",
        "dry_run": use_dry,
        "replicates": replicates,
        **analysis,
    }
    json_path = out_dir / "confidence_consistency.json"
    json_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Confidence vs. Replicate Verdict Entropy Study")
    parser.add_argument("--dry-run", action="store_true", help="Run analysis on deterministic synthetic 10-replicate data.")
    parser.add_argument("--input", type=Path, default=REPO_ROOT / "eval" / "results" / "eval_dataset.json")
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "eval" / "charts")
    parser.add_argument("--replicates", type=int, default=10)
    args = parser.parse_args(argv)

    payload = run_confidence_consistency_study(
        input_path=None if args.dry_run else args.input,
        dry_run=args.dry_run,
        replicates=args.replicates,
        output_dir=args.output_dir,
    )
    print(
        f"Confidence Consistency Study: n={payload['n_conditions']}, "
        f"spearman_rho={payload['spearman_rho']}, p={payload['spearman_p']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
