"""Unit tests for RQ1-RQ4 mathematical evaluation metrics (Phase 09, Step 9.2)."""

from __future__ import annotations

from pathlib import Path

import pytest

from eval.metrics import (
    ECEBreakdown,
    classification_prf,
    compute_auroc,
    compute_brier_score,
    compute_ece,
    compute_false_alarm_rate,
    compute_fault_detection_recall,
    compute_rq4_summary,
    compute_untested_precision,
    load_ground_truth_conditions,
    load_mutants_expected,
    match_extracted_to_ground_truth,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
GROUND_TRUTH_CONDITIONS = REPO_ROOT / "eval" / "ground_truth" / "conditions.csv"
MUTANTS_EXPECTED = REPO_ROOT / "eval" / "ground_truth" / "mutants_expected.csv"


def test_ece_perfect_calibration() -> None:
    """Confidences matching empirical accuracy in each bin yield ECE = 0.0."""
    # Bin [0.2, 0.3): conf=0.25, 1/4 correct = 0.25 -> |0.25 - 0.25| = 0
    # Bin [0.7, 0.8): conf=0.75, 3/4 correct = 0.75 -> |0.75 - 0.75| = 0
    confidences = [0.25, 0.25, 0.25, 0.25, 0.75, 0.75, 0.75, 0.75]
    correct = [1, 0, 0, 0, 1, 1, 1, 0]

    res = compute_ece(confidences, correct, n_bins=10, strategy="uniform")
    assert isinstance(res, ECEBreakdown)
    assert res.ece == pytest.approx(0.0, abs=1e-9)
    assert res.total_samples == 8
    assert sum(res.bin_counts) == 8
    assert len(res.bin_counts) == 10


def test_ece_complete_miscalibration() -> None:
    """Maximum confidence on all-incorrect predictions yields ECE = 1.0."""
    confidences = [1.0] * 10
    correct = [0] * 10

    res = compute_ece(confidences, correct, n_bins=10)
    assert res.ece == pytest.approx(1.0, abs=1e-9)
    assert res.bin_counts[-1] == 10


def test_ece_quantile_and_edge_cases() -> None:
    """Quantile binning, 0/1 bounds, and invalid inputs behave deterministically."""
    res = compute_ece([0.0, 0.1, 0.9, 1.0], [0, 0, 1, 1], n_bins=2, strategy="quantile")
    assert sum(res.bin_counts) == 4
    assert 0.0 <= res.ece <= 1.0

    with pytest.raises(ValueError):
        compute_ece([], [])

    with pytest.raises(ValueError):
        compute_ece([0.5, 0.5], [1])


def test_brier_score() -> None:
    """Brier score matches analytical mean squared error."""
    # (0.8 - 1)^2 = 0.04, (0.2 - 0)^2 = 0.04 => mean = 0.04
    bs = compute_brier_score([0.8, 0.2], [1, 0])
    assert bs == pytest.approx(0.04, abs=1e-9)


def test_auroc_metric() -> None:
    """AUROC scores 1.0 for perfect separation, 0.0 for inverted, and None on single-class."""
    assert compute_auroc([0.9, 0.8, 0.2, 0.1], [1, 1, 0, 0]) == pytest.approx(1.0)
    assert compute_auroc([0.1, 0.2, 0.8, 0.9], [1, 1, 0, 0]) == pytest.approx(0.0)
    assert compute_auroc([0.9, 0.7], [1, 1]) is None


def test_fault_detection_recall() -> None:
    """Only FAIL (not ERROR or PASS) on an expected-FAIL condition counts as detecting a mutant."""
    expected = load_mutants_expected(MUTANTS_EXPECTED)
    verdicts_by_mutant = {}
    mutants = [f"M{i:02d}" for i in range(1, 11)]

    for m_id in mutants:
        verdicts = {cid: expected_row[m_id] for cid, expected_row in expected.items()}
        verdicts_by_mutant[m_id] = verdicts

    # M02 gets PASS instead of FAIL -> missed
    for cid, exp in expected.items():
        if exp["M02"] == "FAIL":
            verdicts_by_mutant["M02"][cid] = "PASS"

    # M05 gets ERROR instead of FAIL -> ERROR is NOT mutant detection
    for cid, exp in expected.items():
        if exp["M05"] == "FAIL":
            verdicts_by_mutant["M05"][cid] = "ERROR"

    recall_info = compute_fault_detection_recall(verdicts_by_mutant, expected)
    assert recall_info["total_mutants"] == 10
    assert recall_info["detected_count"] == 8
    assert recall_info["recall"] == pytest.approx(0.8)
    assert set(recall_info["missed_mutants"]) == {"M02", "M05"}


def test_extraction_prf_and_span_matching() -> None:
    """Matches extracted spans within identical req_id against conditions.csv."""
    gt = load_ground_truth_conditions(GROUND_TRUTH_CONDITIONS)
    assert len(gt) == 27

    # Simulate 26 exact matches (dropping C-16.1) + 1 spurious FP in REQ-01
    extracted = [
        {"source_requirement_id": row["req_id"], "source_span": row["source_span"]}
        for row in gt[:-1]
    ]
    extracted.append(
        {
            "source_requirement_id": "REQ-01",
            "source_span": "Unrelated fabricated footer link requirement.",
        }
    )

    matched = match_extracted_to_ground_truth(extracted, gt)
    assert matched["tp"] == 26
    assert matched["fp"] == 1
    assert matched["fn"] == 1
    assert matched["precision"] == pytest.approx(26 / 27)
    assert matched["recall"] == pytest.approx(26 / 27)
    assert matched["f1"] == pytest.approx(26 / 27)

    prf = classification_prf(26, 1, 1)
    assert prf["f1"] == pytest.approx(26 / 27)


def test_false_alarm_rate_and_untested_precision() -> None:
    """Computes clean false-alarm rate, UNTESTED precision, and full RQ4 summary."""
    expected = load_mutants_expected(MUTANTS_EXPECTED)
    clean_expected = {cid: row["clean"] for cid, row in expected.items()}
    clean_verdicts = dict(clean_expected)
    # 1 false FAIL on UI-observable C-01.1 (26 testable clean conditions -> 1/26)
    clean_verdicts["C-01.1"] = "FAIL"
    # 1 false UNTESTED on C-02.1 alongside true UNTESTED on C-09.1 -> precision 1/2 = 0.5
    clean_verdicts["C-02.1"] = "UNTESTED"

    far = compute_false_alarm_rate(clean_verdicts, clean_expected)
    assert far == pytest.approx(1 / 26)

    pairs = [(clean_verdicts[cid], clean_expected[cid]) for cid in clean_expected]
    assert compute_untested_precision(pairs) == pytest.approx(0.5)

    verdicts_by_variant = {"clean": clean_verdicts}
    for m in range(1, 11):
        m_id = f"M{m:02d}"
        verdicts_by_variant[m_id] = {cid: row[m_id] for cid, row in expected.items()}

    rq4 = compute_rq4_summary(verdicts_by_variant, expected)
    assert rq4["fault_detection"]["recall"] == pytest.approx(1.0)
    assert rq4["false_alarm_rate"] == pytest.approx(1 / 26)
    assert rq4["untested_precision"] == pytest.approx(11 / 12)
    assert 0.9 < rq4["accuracy"] < 1.0
