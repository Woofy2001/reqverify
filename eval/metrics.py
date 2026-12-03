"""Mathematical evaluation metrics for RQ1-RQ4 (Phase 09, Step 9.2)."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, List, Literal, Mapping, Optional, Sequence, Tuple, Union

import numpy as np
from sklearn.metrics import brier_score_loss, roc_auc_score

from reqverify.schemas.contracts import normalize

STATUS_CLASSES = ("PASS", "FAIL", "ERROR", "UNTESTED")


@dataclass(frozen=True)
class ECEBreakdown:
    """Expected Calibration Error summary with bin-level diagnostics."""

    ece: float
    bin_edges: List[float]
    bin_counts: List[int]
    bin_accuracies: List[Optional[float]]
    bin_confidences: List[Optional[float]]
    total_samples: int
    strategy: str


def _validate_binary_pair(
    confidences: Sequence[float],
    correct: Sequence[Union[int, bool, float]],
) -> Tuple[np.ndarray, np.ndarray]:
    conf_arr = np.asarray(confidences, dtype=float)
    corr_arr = np.asarray(correct, dtype=float)
    if conf_arr.ndim != 1 or corr_arr.ndim != 1:
        raise ValueError("confidences and correct must be 1D sequences.")
    if len(conf_arr) == 0:
        raise ValueError("confidences and correct must be non-empty.")
    if len(conf_arr) != len(corr_arr):
        raise ValueError(
            f"Length mismatch: confidences ({len(conf_arr)}) != correct ({len(corr_arr)})."
        )
    if np.any((conf_arr < 0.0) | (conf_arr > 1.0)):
        raise ValueError("All confidences must lie within [0.0, 1.0].")
    return conf_arr, corr_arr


def compute_ece(
    confidences: Sequence[float],
    correct: Sequence[Union[int, bool, float]],
    *,
    n_bins: int = 10,
    strategy: Literal["uniform", "quantile"] = "uniform",
) -> ECEBreakdown:
    """Compute Expected Calibration Error across uniform or quantile confidence bins."""
    if n_bins <= 0:
        raise ValueError("n_bins must be positive.")

    conf_arr, corr_arr = _validate_binary_pair(confidences, correct)
    n = len(conf_arr)

    if strategy == "uniform":
        edges = np.linspace(0.0, 1.0, n_bins + 1)
    elif strategy == "quantile":
        edges = np.quantile(conf_arr, np.linspace(0.0, 1.0, n_bins + 1))
        edges[0] = min(float(edges[0]), 0.0)
        edges[-1] = max(float(edges[-1]), 1.0)
    else:
        raise ValueError(f"Unsupported binning strategy: {strategy!r}")

    bin_idx = np.clip(np.digitize(conf_arr, edges[1:-1], right=True), 0, n_bins - 1)

    ece_val = 0.0
    bin_counts: List[int] = []
    bin_accs: List[Optional[float]] = []
    bin_confs: List[Optional[float]] = []

    for b in range(n_bins):
        mask = bin_idx == b
        count = int(mask.sum())
        bin_counts.append(count)
        if count > 0:
            acc = float(corr_arr[mask].mean())
            avg_conf = float(conf_arr[mask].mean())
            bin_accs.append(acc)
            bin_confs.append(avg_conf)
            ece_val += (count / n) * abs(acc - avg_conf)
        else:
            bin_accs.append(None)
            bin_confs.append(None)

    return ECEBreakdown(
        ece=float(ece_val),
        bin_edges=[float(e) for e in edges],
        bin_counts=bin_counts,
        bin_accuracies=bin_accs,
        bin_confidences=bin_confs,
        total_samples=n,
        strategy=strategy,
    )


def compute_brier_score(
    confidences: Sequence[float],
    correct: Sequence[Union[int, bool, float]],
) -> float:
    """Compute Brier score (mean squared error of confidence vs correctness)."""
    conf_arr, corr_arr = _validate_binary_pair(confidences, correct)
    return float(brier_score_loss(corr_arr.astype(int), conf_arr))


def compute_auroc(
    confidences: Sequence[float],
    correct: Sequence[Union[int, bool, float]],
) -> Optional[float]:
    """Compute AUROC of confidence scores against correctness labels, or None if single-class."""
    conf_arr, corr_arr = _validate_binary_pair(confidences, correct)
    corr_int = corr_arr.astype(int)
    if len(np.unique(corr_int)) < 2:
        return None
    return float(roc_auc_score(corr_int, conf_arr))


def classification_prf(tp: int, fp: int, fn: int) -> Dict[str, float]:
    """Compute precision, recall, and F1 with zero-safe division."""
    precision = tp / (tp + fp) if (tp + fp) > 0 else 0.0
    recall = tp / (tp + fn) if (tp + fn) > 0 else 0.0
    f1 = (2.0 * precision * recall / (precision + recall)) if (precision + recall) > 0 else 0.0
    return {"precision": float(precision), "recall": float(recall), "f1": float(f1)}


def load_ground_truth_conditions(csv_path: Union[str, Path]) -> List[Dict[str, Any]]:
    """Load canonical conditions answer key CSV (`eval/ground_truth/conditions.csv`)."""
    rows: List[Dict[str, Any]] = []
    with Path(csv_path).open("r", encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            rows.append(
                {
                    "req_id": row["req_id"].strip(),
                    "condition_id": row["condition_id"].strip(),
                    "predicate": row["predicate"].strip(),
                    "ui_observable": row["ui_observable"].strip().lower() in ("true", "1", "yes"),
                    "expected_clean": row["expected_clean"].strip().upper(),
                    "source_span": row["source_span"].strip(),
                }
            )
    return rows


def load_mutants_expected(csv_path: Union[str, Path]) -> Dict[str, Dict[str, str]]:
    """Load expected verdict matrix (`condition_id -> {variant: STATUS}`)."""
    matrix: Dict[str, Dict[str, str]] = {}
    with Path(csv_path).open("r", encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        if not reader.fieldnames or "condition_id" not in reader.fieldnames:
            raise ValueError(f"Invalid mutants_expected CSV at {csv_path}")
        variant_cols = [col for col in reader.fieldnames if col != "condition_id"]
        for row in reader:
            cid = row["condition_id"].strip()
            matrix[cid] = {col: row[col].strip().upper() for col in variant_cols}
    return matrix


def _span_similarity(span_a: str, span_b: str) -> Tuple[bool, float]:
    norm_a = normalize(span_a)
    norm_b = normalize(span_b)
    if not norm_a or not norm_b:
        return False, 0.0
    if norm_a == norm_b:
        return True, 1.0
    if norm_a in norm_b or norm_b in norm_a:
        shorter = min(len(norm_a), len(norm_b))
        longer = max(len(norm_a), len(norm_b))
        return True, shorter / longer if longer > 0 else 0.0
    tokens_a = set(norm_a.split())
    tokens_b = set(norm_b.split())
    union = tokens_a | tokens_b
    jaccard = len(tokens_a & tokens_b) / len(union) if union else 0.0
    return False, jaccard


def match_extracted_to_ground_truth(
    extracted: Sequence[Mapping[str, Any]],
    ground_truth: Sequence[Mapping[str, Any]],
    *,
    jaccard_threshold: float = 0.50,
) -> Dict[str, Any]:
    """Greedy 1-to-1 condition span matching within identical req_id (Analysis Plan §4)."""
    candidates: List[Tuple[float, int, int]] = []
    for ext_idx, ext in enumerate(extracted):
        ext_req = str(ext.get("source_requirement_id") or ext.get("req_id") or "").strip()
        ext_span = str(ext.get("source_span") or ext.get("predicate_text") or "").strip()
        for gt_idx, gt in enumerate(ground_truth):
            gt_req = str(gt["req_id"]).strip()
            if ext_req != gt_req:
                continue
            gt_span = str(gt.get("source_span") or gt.get("predicate") or "").strip()
            contained, sim = _span_similarity(ext_span, gt_span)
            if contained or sim >= jaccard_threshold:
                score = 1.0 + sim if contained else sim
                candidates.append((score, ext_idx, gt_idx))

    candidates.sort(key=lambda item: item[0], reverse=True)
    used_ext: set[int] = set()
    used_gt: set[int] = set()
    matched_pairs: List[Tuple[int, str, float]] = []

    for score, ext_idx, gt_idx in candidates:
        if ext_idx in used_ext or gt_idx in used_gt:
            continue
        used_ext.add(ext_idx)
        used_gt.add(gt_idx)
        matched_pairs.append((ext_idx, str(ground_truth[gt_idx]["condition_id"]), float(score)))

    tp = len(matched_pairs)
    fp = len(extracted) - tp
    fn = len(ground_truth) - tp
    prf = classification_prf(tp, fp, fn)
    return {
        **prf,
        "tp": tp,
        "fp": fp,
        "fn": fn,
        "matched_pairs": matched_pairs,
    }


def compute_fault_detection_recall(
    verdicts_by_mutant: Mapping[str, Mapping[str, str]],
    mutants_expected: Mapping[str, Mapping[str, str]],
    *,
    mutant_ids: Optional[Sequence[str]] = None,
) -> Dict[str, Any]:
    """Compute mutant detection recall: a mutant is detected iff an expected-FAIL cell gets FAIL."""
    all_variants: set[str] = set()
    for row in mutants_expected.values():
        all_variants.update(row.keys())
    targets = list(mutant_ids) if mutant_ids is not None else sorted(
        v for v in all_variants if v.upper() != "CLEAN"
    )

    detected: List[str] = []
    missed: List[str] = []
    per_mutant: Dict[str, bool] = {}

    for m_id in targets:
        violated = [cid for cid, row in mutants_expected.items() if row.get(m_id) == "FAIL"]
        pred_map = verdicts_by_mutant.get(m_id, {})
        is_detected = any(pred_map.get(cid) == "FAIL" for cid in violated)
        per_mutant[m_id] = is_detected
        if is_detected:
            detected.append(m_id)
        else:
            missed.append(m_id)

    total = len(targets)
    recall = len(detected) / total if total > 0 else 0.0
    return {
        "total_mutants": total,
        "detected_count": len(detected),
        "recall": float(recall),
        "detected_mutants": detected,
        "missed_mutants": missed,
        "per_mutant": per_mutant,
    }


def compute_false_alarm_rate(
    clean_verdicts: Mapping[str, str],
    clean_expected: Mapping[str, str],
) -> float:
    """Compute false FAIL rate across clean UI-observable conditions (expected == PASS)."""
    testable_ids = [cid for cid, exp in clean_expected.items() if exp == "PASS"]
    if not testable_ids:
        return 0.0
    false_fails = sum(1 for cid in testable_ids if clean_verdicts.get(cid) == "FAIL")
    return float(false_fails / len(testable_ids))


def compute_untested_precision(predicted_and_expected: Iterable[Tuple[str, str]]) -> float:
    """Compute precision of UNTESTED predictions over `(predicted, expected)` pairs."""
    pairs = list(predicted_and_expected)
    tp = sum(1 for pred, exp in pairs if pred == "UNTESTED" and exp == "UNTESTED")
    pred_pos = sum(1 for pred, _ in pairs if pred == "UNTESTED")
    return float(tp / pred_pos) if pred_pos > 0 else 0.0


def compute_rq4_summary(
    verdicts_by_variant: Mapping[str, Mapping[str, str]],
    mutants_expected: Mapping[str, Mapping[str, str]],
) -> Dict[str, Any]:
    """Compute full RQ4 summary across clean and mutant variants."""
    pairs: List[Tuple[str, str]] = []
    for variant, pred_map in verdicts_by_variant.items():
        for cid, exp_row in mutants_expected.items():
            if variant in exp_row and cid in pred_map:
                pairs.append((pred_map[cid], exp_row[variant]))

    total_cells = len(pairs)
    correct_cells = sum(1 for pred, exp in pairs if pred == exp)
    accuracy = float(correct_cells / total_cells) if total_cells > 0 else 0.0

    per_class: Dict[str, Dict[str, float]] = {}
    for cls in STATUS_CLASSES:
        tp = sum(1 for pred, exp in pairs if pred == cls and exp == cls)
        fp = sum(1 for pred, exp in pairs if pred == cls and exp != cls)
        fn = sum(1 for pred, exp in pairs if pred != cls and exp == cls)
        per_class[cls] = classification_prf(tp, fp, fn)

    mutant_ids = [v for v in verdicts_by_variant if v.upper() != "CLEAN"]
    fault_detection = compute_fault_detection_recall(
        verdicts_by_variant,
        mutants_expected,
        mutant_ids=mutant_ids if mutant_ids else None,
    )

    clean_expected = {cid: row["clean"] for cid, row in mutants_expected.items() if "clean" in row}
    clean_verdicts = verdicts_by_variant.get("clean", {})
    false_alarm_rate = compute_false_alarm_rate(clean_verdicts, clean_expected) if clean_verdicts else 0.0
    untested_precision = compute_untested_precision(pairs)

    return {
        "total_cells": total_cells,
        "accuracy": accuracy,
        "per_class": per_class,
        "fault_detection": fault_detection,
        "false_alarm_rate": false_alarm_rate,
        "untested_precision": untested_precision,
    }
