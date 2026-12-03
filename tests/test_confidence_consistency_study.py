"""Unit tests for cross-replicate verdict entropy vs confidence study (Phase 10, Step 10.3)."""

from __future__ import annotations

import json
import math
from pathlib import Path

import pytest

from eval.experiments.confidence_consistency_study import (
    analyze_confidence_vs_consistency,
    compute_binary_verdict_entropy,
    run_confidence_consistency_study,
)


def test_binary_verdict_entropy_bounds() -> None:
    """Verifies exact Shannon binary entropy H(C) across unanimous, balanced, and mixed splits."""
    assert compute_binary_verdict_entropy(["PASS"] * 10) == pytest.approx(0.0, abs=1e-9)
    assert compute_binary_verdict_entropy(["FAIL"] * 10) == pytest.approx(0.0, abs=1e-9)
    assert compute_binary_verdict_entropy(["PASS"] * 5 + ["FAIL"] * 5) == pytest.approx(1.0, abs=1e-9)

    expected_8_2 = -(0.8 * math.log2(0.8) + 0.2 * math.log2(0.2))
    assert compute_binary_verdict_entropy(["PASS"] * 8 + ["FAIL"] * 2) == pytest.approx(
        expected_8_2, abs=1e-9
    )

    # Non-PASS/FAIL (e.g., all UNTESTED) yields 0.0 safely
    assert compute_binary_verdict_entropy(["UNTESTED"] * 5) == pytest.approx(0.0, abs=1e-9)


def test_confidence_predictability_correlation() -> None:
    """High-confidence unanimous conditions yield positive Spearman/Pearson correlation with (1 - H)."""
    records = []
    for i in range(1, 21):
        cid = f"C-{i:02d}"
        if i <= 10:
            # High confidence, unanimous PASS across 10 replicates -> predictability = 1.0
            conf = 0.88 + i * 0.01
            statuses = ["PASS"] * 10
        else:
            # Lower confidence, noisy split -> predictability closer to 0.0..0.3
            conf = 0.45 + (i - 10) * 0.015
            statuses = ["PASS"] * 5 + ["FAIL"] * 5 if i % 2 == 0 else ["PASS"] * 6 + ["FAIL"] * 4
        for rep, st in enumerate(statuses, start=1):
            records.append(
                {
                    "condition_id": cid,
                    "replicate": rep,
                    "predicted_status": st,
                    "confidence": conf,
                }
            )

    analysis = analyze_confidence_vs_consistency(records)
    assert analysis["n_conditions"] == 20
    assert analysis["spearman_rho"] is not None and analysis["spearman_rho"] > 0.7
    assert analysis["spearman_p"] is not None and analysis["spearman_p"] < 0.05
    assert analysis["pearson_r"] is not None and analysis["pearson_r"] > 0.7

    # Constant-input edge case must return None cleanly instead of NaN/crash
    constant_records = [
        {"condition_id": f"K-{k}", "replicate": r, "predicted_status": "PASS", "confidence": 0.95}
        for k in range(5)
        for r in range(4)
    ]
    const_analysis = analyze_confidence_vs_consistency(constant_records)
    assert const_analysis["spearman_rho"] is None
    assert const_analysis["pearson_r"] is None


def test_confidence_consistency_study_dry_run_creates_plot(tmp_path: Path) -> None:
    """Dry-run executes 10-replicate entropy analysis and exports scatter plot + JSON summary."""
    payload = run_confidence_consistency_study(dry_run=True, replicates=10, output_dir=tmp_path)

    png_path = tmp_path / "confidence_vs_entropy.png"
    pdf_path = tmp_path / "confidence_vs_entropy.pdf"
    json_path = tmp_path / "confidence_consistency.json"
    assert png_path.exists() and png_path.stat().st_size > 0
    assert pdf_path.exists() and pdf_path.stat().st_size > 0
    assert json_path.exists()

    loaded = json.loads(json_path.read_text(encoding="utf-8"))
    assert loaded["dry_run"] is True
    assert loaded["replicates"] == 10
    assert loaded["n_conditions"] == 26
    assert payload["spearman_rho"] is not None
