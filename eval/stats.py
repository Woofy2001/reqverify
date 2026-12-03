"""Statistical inference engine: condition-clustered bootstrap CIs and Wilcoxon paired tests (Phase 09, Step 9.3)."""

from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Sequence, Tuple, Union

import numpy as np
from scipy.stats import wilcoxon


@dataclass(frozen=True)
class BootstrapResult:
    """Clustered bootstrap estimate and confidence interval."""

    estimate: float
    ci_low: float
    ci_high: float
    confidence_level: float
    n_resamples: int
    n_clusters: int
    seed: int


@dataclass(frozen=True)
class WilcoxonResult:
    """Two-sided paired Wilcoxon signed-rank test and bootstrap mean difference CI."""

    statistic: float
    p_value: float
    mean_diff: float
    median_diff: float
    n_pairs: int
    n_nonzero: int
    significant: bool
    alpha: float
    ci_diff_low: float
    ci_diff_high: float


def _group_by_cluster(
    data: Union[
        Mapping[str, Sequence[float]],
        Sequence[Tuple[str, float]],
        Sequence[Mapping[str, Any]],
    ],
) -> Dict[str, np.ndarray]:
    if isinstance(data, Mapping):
        grouped = {
            str(k): np.asarray(list(v), dtype=float)
            for k, v in data.items()
            if len(v) > 0
        }
        if not grouped:
            raise ValueError("Clustered bootstrap requires at least one non-empty cluster.")
        return grouped

    buckets: Dict[str, List[float]] = defaultdict(list)
    for row in data:
        if isinstance(row, Mapping):
            cid = str(row["condition_id"])
            val = float(row["value"])
        else:
            cid, val = str(row[0]), float(row[1])
        buckets[cid].append(val)

    if not buckets:
        raise ValueError("Clustered bootstrap requires at least one observation.")
    return {cid: np.asarray(vals, dtype=float) for cid, vals in buckets.items()}


def clustered_bootstrap_ci(
    data: Union[
        Mapping[str, Sequence[float]],
        Sequence[Tuple[str, float]],
        Sequence[Mapping[str, Any]],
    ],
    *,
    stat_fn: Callable[[np.ndarray], float] = np.mean,
    n_resamples: int = 2000,
    confidence_level: float = 0.95,
    seed: int = 42,
) -> BootstrapResult:
    """Compute percentile bootstrap CI resampling unique condition clusters with replacement."""
    if n_resamples <= 0:
        raise ValueError("n_resamples must be positive.")
    if not (0.0 < confidence_level < 1.0):
        raise ValueError("confidence_level must lie strictly between 0 and 1.")

    clusters = _group_by_cluster(data)
    keys = sorted(clusters.keys())
    n_clusters = len(keys)
    cluster_arrays = [clusters[k] for k in keys]

    pooled = np.concatenate(cluster_arrays)
    point_estimate = float(stat_fn(pooled))

    rng = np.random.default_rng(seed)
    boot_stats = np.empty(n_resamples, dtype=float)
    sample_indices = rng.integers(0, n_clusters, size=(n_resamples, n_clusters))

    for r in range(n_resamples):
        drawn = np.concatenate([cluster_arrays[idx] for idx in sample_indices[r]])
        boot_stats[r] = float(stat_fn(drawn))

    alpha = 1.0 - confidence_level
    low_q = 100.0 * (alpha / 2.0)
    high_q = 100.0 * (1.0 - alpha / 2.0)
    ci_low, ci_high = np.percentile(boot_stats, [low_q, high_q])

    return BootstrapResult(
        estimate=point_estimate,
        ci_low=float(ci_low),
        ci_high=float(ci_high),
        confidence_level=confidence_level,
        n_resamples=n_resamples,
        n_clusters=n_clusters,
        seed=seed,
    )


def _align_paired_scores(
    scores_a: Union[Mapping[str, float], Sequence[float]],
    scores_b: Union[Mapping[str, float], Sequence[float]],
) -> Tuple[List[str], np.ndarray, np.ndarray]:
    if isinstance(scores_a, Mapping) and isinstance(scores_b, Mapping):
        if set(scores_a.keys()) != set(scores_b.keys()):
            raise ValueError("Paired mappings must contain identical condition keys.")
        keys = sorted(scores_a.keys())
        arr_a = np.asarray([float(scores_a[k]) for k in keys], dtype=float)
        arr_b = np.asarray([float(scores_b[k]) for k in keys], dtype=float)
        return keys, arr_a, arr_b

    if isinstance(scores_a, Mapping) or isinstance(scores_b, Mapping):
        raise ValueError("Both inputs must be mappings or both must be sequences.")

    arr_a = np.asarray(scores_a, dtype=float)
    arr_b = np.asarray(scores_b, dtype=float)
    if len(arr_a) != len(arr_b):
        raise ValueError(f"Paired length mismatch: {len(arr_a)} != {len(arr_b)}.")
    keys = [f"item-{i}" for i in range(len(arr_a))]
    return keys, arr_a, arr_b


def wilcoxon_paired_test(
    scores_a: Union[Mapping[str, float], Sequence[float]],
    scores_b: Union[Mapping[str, float], Sequence[float]],
    *,
    alpha: float = 0.05,
    n_bootstrap: int = 2000,
    seed: int = 42,
) -> WilcoxonResult:
    """Two-sided paired Wilcoxon signed-rank test on condition-level metrics (RQ3)."""
    keys, arr_a, arr_b = _align_paired_scores(scores_a, scores_b)
    if len(arr_a) == 0:
        raise ValueError("Wilcoxon test requires at least one paired observation.")

    diff = arr_a - arr_b
    n_nonzero = int(np.sum(~np.isclose(diff, 0.0)))

    if n_nonzero == 0:
        stat = 0.0
        p_value = 1.0
    else:
        res = wilcoxon(arr_a, arr_b, alternative="two-sided", zero_method="wilcox")
        stat = float(res.statistic)
        p_value = float(res.pvalue)

    diff_clusters = {k: [float(d)] for k, d in zip(keys, diff)}
    diff_ci = clustered_bootstrap_ci(
        diff_clusters,
        n_resamples=n_bootstrap,
        confidence_level=1.0 - alpha,
        seed=seed,
    )

    return WilcoxonResult(
        statistic=stat,
        p_value=p_value,
        mean_diff=float(np.mean(diff)),
        median_diff=float(np.median(diff)),
        n_pairs=len(arr_a),
        n_nonzero=n_nonzero,
        significant=bool(p_value < alpha),
        alpha=alpha,
        ci_diff_low=diff_ci.ci_low,
        ci_diff_high=diff_ci.ci_high,
    )


def mean_sd(values: Sequence[float]) -> Tuple[float, float]:
    """Compute sample mean and sample standard deviation (ddof=1 when n > 1)."""
    arr = np.asarray(list(values), dtype=float)
    if len(arr) == 0:
        raise ValueError("mean_sd requires at least one value.")
    sd = float(np.std(arr, ddof=1)) if len(arr) > 1 else 0.0
    return float(np.mean(arr)), sd
