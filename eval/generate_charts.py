"""Publication-ready matplotlib/seaborn figure and summary table generator (Phase 09, Step 9.6)."""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Union

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402
import seaborn as sns  # noqa: E402
from sklearn.metrics import roc_curve  # noqa: E402

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from eval.run_eval import EvaluationRunner  # noqa: E402

OUR_COLOR = "#E76F51"      # Coral accent highlighting ReqVerify
CRITIC_OFF_COLOR = "#2A9D8F"
BASELINE_COLOR = "#6C757D"


def _apply_publication_style() -> None:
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
            "lines.linewidth": 1.8,
            "lines.markersize": 5,
        }
    )


def _save_dual_format(fig: plt.Figure, out_dir: Path, stem: str, produced: Dict[str, Path]) -> None:
    for ext in ("png", "pdf"):
        fname = f"{stem}.{ext}"
        fpath = out_dir / fname
        fig.savefig(fpath, dpi=300)
        produced[fname] = fpath
    plt.close(fig)


def _extract_arm_scores(dataset: Mapping[str, Any], arm: str) -> tuple[np.ndarray, np.ndarray]:
    confs: List[float] = []
    corrs: List[int] = []
    for run in dataset.get("runs", []):
        if run.get("arm") != arm:
            continue
        for rec in run.get("records", []):
            if rec.get("expected_status") == "UNTESTED":
                continue
            confs.append(float(rec["confidence"]))
            corrs.append(int(rec["correct"]))
    return np.asarray(confs, dtype=float), np.asarray(corrs, dtype=int)


def _plot_reliability_diagram(dataset: Mapping[str, Any], out_dir: Path, produced: Dict[str, Path]) -> None:
    rq2 = dataset["metrics"]["rq2"]
    fig, (ax_cal, ax_hist) = plt.subplots(
        2,
        1,
        figsize=(4.6, 4.4),
        gridspec_kw={"height_ratios": [3, 1]},
        sharex=True,
    )

    ax_cal.plot([0, 1], [0, 1], linestyle="--", color="#9E9E9E", linewidth=1.2, label="Perfect calibration")

    arm_styles = [
        ("reqverify", "ReqVerify", OUR_COLOR, "o"),
        ("zero_shot", "Zero-Shot", BASELINE_COLOR, "s"),
    ]
    edges = np.linspace(0.0, 1.0, 11)
    centers = 0.5 * (edges[:-1] + edges[1:])

    for arm_key, label, color, marker in arm_styles:
        if arm_key not in rq2:
            continue
        info = rq2[arm_key]
        xs = [c for c, acc in zip(info["bin_confidences"], info["bin_accuracies"]) if acc is not None]
        ys = [acc for acc in info["bin_accuracies"] if acc is not None]
        lbl = f"{label} (ECE={info['ece']:.3f}, BS={info['brier']:.3f})"
        ax_cal.plot(xs, ys, marker=marker, color=color, label=lbl)

        offset = -0.018 if arm_key == "reqverify" else 0.018
        ax_hist.bar(
            centers + offset,
            info["bin_counts"],
            width=0.036,
            color=color,
            alpha=0.82,
            label=label,
        )

    ax_cal.set_ylabel("Empirical Accuracy")
    ax_cal.set_ylim(0.0, 1.05)
    ax_cal.set_title("Reliability Diagram & Bin Sample Counts (RQ2)")
    ax_cal.legend(loc="upper left")

    ax_hist.set_xlabel("Predicted Confidence")
    ax_hist.set_ylabel("Count")
    ax_hist.set_xlim(0.0, 1.0)

    _save_dual_format(fig, out_dir, "fig1_reliability_diagram", produced)


def _plot_roc_curves(dataset: Mapping[str, Any], out_dir: Path, produced: Dict[str, Path]) -> None:
    rq2 = dataset["metrics"]["rq2"]
    fig, ax = plt.subplots(figsize=(4.2, 3.6))
    ax.plot([0, 1], [0, 1], linestyle="--", color="#9E9E9E", linewidth=1.1, label="Random (0.500)")

    for arm_key, label, color in [
        ("reqverify", "ReqVerify", OUR_COLOR),
        ("critic_off", "Critic-OFF", CRITIC_OFF_COLOR),
        ("zero_shot", "Zero-Shot", BASELINE_COLOR),
    ]:
        if arm_key not in rq2:
            continue
        confs, corrs = _extract_arm_scores(dataset, arm_key)
        if len(np.unique(corrs)) < 2:
            continue
        fpr, tpr, _ = roc_curve(corrs, confs)
        auroc_val = rq2[arm_key].get("auroc")
        auroc_txt = f"{auroc_val:.3f}" if auroc_val is not None else "N/A"
        ax.plot(fpr, tpr, color=color, label=f"{label} (AUROC={auroc_txt})")

    ax.set_xlabel("False Positive Rate")
    ax.set_ylabel("True Positive Rate")
    ax.set_title("Verdict Confidence ROC Comparison (RQ2)")
    ax.legend(loc="lower right")
    _save_dual_format(fig, out_dir, "fig2_roc_curves", produced)


def _plot_fault_detection_matrix(dataset: Mapping[str, Any], out_dir: Path, produced: Dict[str, Path]) -> None:
    rq4 = dataset["metrics"]["rq4"]
    ordered_arms = [(k, lbl) for k, lbl in [("reqverify", "ReqVerify"), ("critic_off", "Critic-OFF"), ("zero_shot", "Zero-Shot")] if k in rq4]
    mutants = sorted({m for k, _ in ordered_arms for m in rq4[k].get("per_mutant_detection_rate", {}).keys()})

    if not mutants:
        mutants = [f"M{i:02d}" for i in range(1, 11)]

    matrix = np.zeros((len(ordered_arms), len(mutants)), dtype=float)
    for r_idx, (arm_key, _) in enumerate(ordered_arms):
        rate_map = rq4[arm_key].get("per_mutant_detection_rate", {})
        for c_idx, m_id in enumerate(mutants):
            matrix[r_idx, c_idx] = 100.0 * float(rate_map.get(m_id, 0.0))

    fig, ax = plt.subplots(figsize=(6.8, 2.7))
    sns.heatmap(
        matrix,
        annot=True,
        fmt=".0f",
        cmap="YlOrRd",
        vmin=0.0,
        vmax=100.0,
        xticklabels=mutants,
        yticklabels=[lbl for _, lbl in ordered_arms],
        cbar_kws={"label": "Detection Rate (%)"},
        linewidths=0.6,
        linecolor="white",
        ax=ax,
    )
    ax.set_title("Mutant Fault Detection Matrix M01–M10 (RQ4)")
    ax.set_xlabel("Seeded TechStore Mutant")
    _save_dual_format(fig, out_dir, "fig3_fault_detection_matrix", produced)


def _plot_critic_ablation(dataset: Mapping[str, Any], out_dir: Path, produced: Dict[str, Path]) -> None:
    rq3 = dataset["metrics"]["rq3_ablation"]
    rq4 = dataset["metrics"]["rq4"]

    labels: List[str] = []
    values: List[float] = []
    colors: List[str] = []
    yerr_low: List[float] = []
    yerr_high: List[float] = []

    if "critic_on_first_pass_accuracy" in rq3:
        labels.append("Critic-ON\n(1st Pass)")
        values.append(100.0 * rq3["critic_on_first_pass_accuracy"])
        colors.append("#F4A261")
        yerr_low.append(0.0)
        yerr_high.append(0.0)

    if "reqverify" in rq4:
        ci = rq4["reqverify"]["clustered_ci"]
        est = 100.0 * rq4["reqverify"]["accuracy"]
        labels.append("ReqVerify\n(Critic-ON Final)")
        values.append(est)
        colors.append(OUR_COLOR)
        yerr_low.append(max(0.0, est - 100.0 * ci["ci_low"]))
        yerr_high.append(max(0.0, 100.0 * ci["ci_high"] - est))

    if "critic_off" in rq4:
        ci = rq4["critic_off"]["clustered_ci"]
        est = 100.0 * rq4["critic_off"]["accuracy"]
        labels.append("Critic-OFF\n(Single-Pass)")
        values.append(est)
        colors.append(CRITIC_OFF_COLOR)
        yerr_low.append(max(0.0, est - 100.0 * ci["ci_low"]))
        yerr_high.append(max(0.0, 100.0 * ci["ci_high"] - est))

    if "zero_shot" in rq4:
        ci = rq4["zero_shot"]["clustered_ci"]
        est = 100.0 * rq4["zero_shot"]["accuracy"]
        labels.append("Zero-Shot\nBaseline")
        values.append(est)
        colors.append(BASELINE_COLOR)
        yerr_low.append(max(0.0, est - 100.0 * ci["ci_low"]))
        yerr_high.append(max(0.0, 100.0 * ci["ci_high"] - est))

    fig, ax = plt.subplots(figsize=(5.2, 3.2))
    x = np.arange(len(labels))
    bars = ax.bar(
        x,
        values,
        width=0.58,
        color=colors,
        yerr=[yerr_low, yerr_high],
        capsize=4,
        edgecolor="white",
        linewidth=0.6,
    )
    for bar, val in zip(bars, values):
        ax.text(
            bar.get_x() + bar.get_width() / 2.0,
            bar.get_height() + 2.0,
            f"{val:.1f}%",
            ha="center",
            va="bottom",
            fontsize=8.5,
        )

    p_val = rq3.get("wilcoxon", {}).get("p_value")
    subtitle = f"Wilcoxon Critic-ON vs OFF: p = {p_val:.4g}" if p_val is not None else "RQ3 Ablation"
    ax.set_xticks(x)
    ax.set_xticklabels(labels)
    ax.set_ylim(0.0, 112.0)
    ax.set_ylabel("Verdict Accuracy (%)")
    ax.set_title(f"Critic Ablation & Baseline Comparison ({subtitle})")
    _save_dual_format(fig, out_dir, "fig4_critic_ablation", produced)


def _write_summary_table(dataset: Mapping[str, Any], out_dir: Path, produced: Dict[str, Path]) -> None:
    metrics = dataset["metrics"]
    rq1 = metrics["rq1"]
    rq2 = metrics["rq2"]
    rq3 = metrics["rq3_ablation"]
    rq4 = metrics["rq4"]

    lines = [
        "# ReqVerify Empirical Summary Table (RQ1–RQ4)",
        "",
        f"- **Eval ID:** `{dataset.get('eval_id')}` | **Protocol:** `{dataset.get('protocol', 'P-B')}` | "
        f"**Model:** `{dataset.get('model')}` | **Dry-Run:** `{dataset.get('dry_run')}`",
        "",
        "## RQ1 — Requirements Extraction",
        f"- Precision: `{rq1.get('precision', 0.0):.4f}` ± `{rq1.get('precision_sd', 0.0):.4f}`",
        f"- Recall: `{rq1.get('recall', 0.0):.4f}` ± `{rq1.get('recall_sd', 0.0):.4f}`",
        f"- F1: `{rq1.get('f1', 0.0):.4f}` ± `{rq1.get('f1_sd', 0.0):.4f}`",
        "",
        "## RQ2 & RQ4 — Arm Comparison (Mean ± SD & Clustered 95% CI)",
        "",
        "| Arm | Accuracy | 95% Clustered CI | Fault-Detection Recall | Clean False-Alarm Rate | UNTESTED Precision | ECE (10-bin) | Brier | AUROC |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]

    display_names = {"reqverify": "ReqVerify (Critic-ON)", "critic_off": "Critic-OFF Ablation", "zero_shot": "Zero-Shot Baseline"}
    for arm_key in ("reqverify", "critic_off", "zero_shot"):
        if arm_key not in rq4:
            continue
        a4 = rq4[arm_key]
        a2 = rq2[arm_key]
        ci = a4["clustered_ci"]
        auroc_str = f"{a2['auroc']:.4f}" if a2.get("auroc") is not None else "N/A"
        lines.append(
            f"| {display_names[arm_key]} | {a4['accuracy']:.4f} ± {a4['accuracy_sd']:.4f} | "
            f"[{ci['ci_low']:.4f}, {ci['ci_high']:.4f}] | "
            f"{a4['fault_detection_recall']:.4f} ± {a4['fault_detection_recall_sd']:.4f} | "
            f"{a4['false_alarm_rate']:.4f} ± {a4['false_alarm_rate_sd']:.4f} | "
            f"{a4['untested_precision']:.4f} | {a2['ece']:.4f} | {a2['brier']:.4f} | {auroc_str} |"
        )

    wil = rq3.get("wilcoxon", {})
    lines.extend(
        [
            "",
            "## RQ3 — Paired Wilcoxon Signed-Rank Test (Critic-ON vs Critic-OFF)",
            f"- Critic-ON 1st-Pass Accuracy: `{rq3.get('critic_on_first_pass_accuracy', 0.0):.4f}`",
            f"- Critic-ON Final Accuracy: `{rq3.get('critic_on_final_accuracy', 0.0):.4f}`",
            f"- Critic-OFF Accuracy: `{rq3.get('critic_off_accuracy', 0.0):.4f}`",
            f"- Delta: `{rq3.get('delta_accuracy', 0.0):+.4f}` | Wilcoxon `W = {wil.get('statistic', 0.0):.4f}`, "
            f"`p = {wil.get('p_value', 1.0):.6g}`, significant (`alpha=0.05`): `{wil.get('significant', False)}`",
            "",
        ]
    )

    table_path = out_dir / "summary_table.md"
    table_path.write_text("\n".join(lines), encoding="utf-8")
    produced["summary_table.md"] = table_path


def generate_all_artifacts(
    *,
    input_path: Optional[Union[str, Path]] = None,
    output_dir: Union[str, Path] = REPO_ROOT / "eval" / "results" / "figures",
    use_sample_data: bool = False,
) -> Dict[str, Path]:
    """Generate Figures 1-4 (PNG/PDF) and summary_table.md from eval_dataset.json or sample data."""
    _apply_publication_style()
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    if use_sample_data or input_path is None:
        with tempfile.TemporaryDirectory() as tmp_dir:
            runner = EvaluationRunner(output_dir=tmp_dir, dry_run=True, replicates=5)
            dataset = runner.run(eval_id="sample-dry-run")
    else:
        dataset = json.loads(Path(input_path).read_text(encoding="utf-8"))

    produced: Dict[str, Path] = {}
    _plot_reliability_diagram(dataset, out_dir, produced)
    _plot_roc_curves(dataset, out_dir, produced)
    _plot_fault_detection_matrix(dataset, out_dir, produced)
    _plot_critic_ablation(dataset, out_dir, produced)
    _write_summary_table(dataset, out_dir, produced)
    return produced


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Generate ReqVerify publication charts and summary table.")
    parser.add_argument("--input", type=Path, default=REPO_ROOT / "eval" / "results" / "eval_dataset.json")
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "eval" / "results" / "figures")
    parser.add_argument("--dry-run", action="store_true", help="Generate figures from synthetic sample dataset.")
    parser.add_argument("--sample-data", action="store_true", help="Alias for --dry-run sample dataset generation.")
    args = parser.parse_args(argv)

    use_sample = args.dry_run or args.sample_data or not args.input.exists()
    produced = generate_all_artifacts(
        input_path=None if use_sample else args.input,
        output_dir=args.output_dir,
        use_sample_data=use_sample,
    )
    print(f"Generated {len(produced)} chart/table artifacts in {args.output_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
