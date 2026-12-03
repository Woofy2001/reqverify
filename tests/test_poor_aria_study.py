"""Unit tests for the Poor-ARIA Accessibility Degradation Study (Phase 10, Step 10.2)."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from eval.experiments.poor_aria_study import (
    CLEAN_CHECKOUT_ARIA_SNAPSHOT,
    POOR_ARIA_CHECKOUT_ARIA_SNAPSHOT,
    evaluate_aria_snapshot_controls,
    evaluate_poor_aria_checkout,
    run_poor_aria_study,
)
from reqverify.agents.locator_builder import (
    NoSelectorFoundError,
    build_selectors_from_nodes,
    resolve_selector,
)
from reqverify.agents.snapshot_parser import parse_aria_snapshot

REPO_ROOT = Path(__file__).resolve().parent.parent
POOR_ARIA_PAGE = REPO_ROOT / "techstore" / "variants" / "poor_aria" / "checkout_page.tsx"


def test_poor_aria_produces_no_selector_found() -> None:
    """Unlabelled clickable divs yield zero interactive ARIA selectors and raise NoSelectorFoundError."""
    clean_diag = evaluate_aria_snapshot_controls(CLEAN_CHECKOUT_ARIA_SNAPSHOT, page_route="/checkout")
    assert clean_diag["interactive_selector_count"] >= 7
    assert clean_diag["resolved_count"] == clean_diag["total_required"]

    poor_nodes = parse_aria_snapshot(POOR_ARIA_CHECKOUT_ARIA_SNAPSHOT)
    poor_selectors = build_selectors_from_nodes(poor_nodes, page_route="/checkout")
    interactive = [s for s in poor_selectors if s.is_interactive]
    assert interactive == []

    with pytest.raises(NoSelectorFoundError, match="no_selector_found"):
        resolve_selector(poor_selectors, role="button", name="Continue to Payment", page_route="/checkout")


def test_untested_status_assigned() -> None:
    """Degraded poor-ARIA checkout classifies checkout conditions cleanly as UNTESTED: no_selector_found."""
    report = evaluate_poor_aria_checkout()

    assert report["clean_passed"] == report["total_conditions"] > 0
    assert report["poor_aria_untested"] == report["total_conditions"]
    assert report["poor_aria_errors"] == 0
    assert report["coverage_drop_pct"] == pytest.approx(100.0)

    for res in report["poor_aria_results"]:
        assert res["execution_status"] == "UNTESTED"
        assert res["untested_reason"] == "no_selector_found"
        assert res["overall_confidence"] == 0.0
        assert res["needs_human_review"] is False


def test_poor_aria_variant_file_strips_semantic_tags() -> None:
    """Verify the degraded checkout variant TSX file strips semantic controls and ARIA labels."""
    assert POOR_ARIA_PAGE.exists(), f"Missing {POOR_ARIA_PAGE}"
    src = POOR_ARIA_PAGE.read_text(encoding="utf-8")

    forbidden_patterns = [
        r"<button\b",
        r"<input\b",
        r"<select\b",
        r"<nav\b",
        r"<label\b",
        r"\baria-label=",
        r'role="alert"',
        r'role="status"',
    ]
    for pattern in forbidden_patterns:
        assert re.search(pattern, src) is None, f"Semantic pattern {pattern!r} leaked into poor-ARIA variant"


def test_poor_aria_study_dry_run_end_to_end(tmp_path: Path) -> None:
    """Offline dry-run produces poor_aria_results.json showing graceful 100% UNTESTED fallback."""
    payload = run_poor_aria_study(dry_run=True, output_dir=tmp_path)
    out_file = tmp_path / "poor_aria_results.json"
    assert out_file.exists()

    loaded = json.loads(out_file.read_text(encoding="utf-8"))
    assert loaded["dry_run"] is True
    assert loaded["clean_interactive_count"] >= 7
    assert loaded["poor_aria_interactive_count"] == 0
    assert loaded["coverage_drop_pct"] == pytest.approx(100.0)
    assert loaded["crashes"] == 0
    assert payload["poor_aria_untested"] == payload["total_conditions"]
