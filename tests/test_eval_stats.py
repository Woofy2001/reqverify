"""Unit tests for clustered condition bootstrap CIs and Wilcoxon tests (Phase 09, Step 9.3)."""

from __future__ import annotations

import numpy as np
import pytest

from eval.stats import (
    BootstrapResult,
    WilcoxonResult,
    clustered_bootstrap_ci,
    mean_sd,
    wilcoxon_paired_test,
)


def test_bootstrap_clustered_over_conditions() -> None:
    """Repeating identical condition rows across replicates must NOT artificially shrink CI width."""
    rng = np.random.default_rng(7)
    condition_values = {f"C-{i:02d}": float(rng.uniform(0.1, 0.95)) for i in range(1, 25)}

    single_rep_rows = [(cid, val) for cid, val in condition_values.items()]
    ten_rep_rows = [(cid, val) for _ in range(10) for cid, val in condition_values.items()]

    ci_single = clustered_bootstrap_ci(single_rep_rows, n_resamples=2000, seed=42)
    ci_ten = clustered_bootstrap_ci(ten_rep_rows, n_resamples=2000, seed=42)

    assert isinstance(ci_single, BootstrapResult)
    assert ci_single.n_clusters == 24
    assert ci_ten.n_clusters == 24
    assert ci_single.estimate == pytest.approx(ci_ten.estimate, abs=1e-9)
    assert ci_single.ci_low == pytest.approx(ci_ten.ci_low, abs=1e-9)
    assert ci_single.ci_high == pytest.approx(ci_ten.ci_high, abs=1e-9)
    assert ci_single.ci_low <= ci_single.estimate <= ci_single.ci_high

    # Also verify Mapping[str, Sequence[float]] input form matches
    mapping_input = {cid: [val] * 10 for cid, val in condition_values.items()}
    ci_map = clustered_bootstrap_ci(mapping_input, n_resamples=2000, seed=42)
    assert ci_map.ci_low == pytest.approx(ci_single.ci_low, abs=1e-9)


def test_wilcoxon_paired_test() -> None:
    """Evaluates paired Critic-ON vs Critic-OFF condition pass rates and zero-diff edge cases."""
    critic_on = {f"C-{i:02d}": 0.95 for i in range(1, 25)}
    critic_off = {f"C-{i:02d}": 0.60 if i % 2 == 0 else 0.70 for i in range(1, 25)}

    res = wilcoxon_paired_test(critic_on, critic_off, alpha=0.05, n_bootstrap=2000, seed=42)
    assert isinstance(res, WilcoxonResult)
    assert res.n_pairs == 24
    assert res.mean_diff > 0.25
    assert res.p_value < 0.05
    assert res.significant is True
    assert res.ci_diff_low <= res.mean_diff <= res.ci_diff_high

    # Identical paired vectors -> zero-difference safe handling (no scipy ValueError)
    zero_res = wilcoxon_paired_test(critic_on, dict(critic_on), alpha=0.05)
    assert zero_res.statistic == 0.0
    assert zero_res.p_value == 1.0
    assert zero_res.n_nonzero == 0
    assert zero_res.significant is False

    # Mismatched keys must fail loudly
    with pytest.raises(ValueError):
        wilcoxon_paired_test({"C-01": 1.0}, {"C-02": 0.5})


def test_replicate_mean_sd() -> None:
    """Computes sample mean and Bessel-corrected sample standard deviation."""
    m, sd = mean_sd([0.80, 0.90, 1.00])
    assert m == pytest.approx(0.90)
    assert sd == pytest.approx(0.10)

    m_single, sd_single = mean_sd([0.75])
    assert m_single == pytest.approx(0.75)
    assert sd_single == pytest.approx(0.0)
