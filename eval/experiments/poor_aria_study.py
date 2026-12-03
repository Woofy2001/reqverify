"""Poor-ARIA Accessibility Degradation & Failure Mode Study (Phase 10, Step 10.2)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from reqverify.agents.locator_builder import (  # noqa: E402
    NoSelectorFoundError,
    build_selectors_from_nodes,
    resolve_selector,
)
from reqverify.agents.snapshot_parser import parse_aria_snapshot  # noqa: E402
from reqverify.agents.verifier import VerificationAgent  # noqa: E402
from reqverify.schemas.contracts import (  # noqa: E402
    CriticVerdict,
    ExtractedCondition,
    ProbeResult,
)

CLEAN_CHECKOUT_ARIA_SNAPSHOT = """\
- heading "Checkout" [level=1]
- navigation "Checkout steps":
  - text: "1 Shipping Address"
  - text: "2 Payment Method"
  - text: "3 Review & Place Order"
- heading "Shipping Address" [level=2]
- textbox "Full name": Jane Doe
- textbox "Street address": 123 Research Way
- textbox "City": Tech City
- combobox "State / Province": California
- textbox "Postal code": "94016"
- checkbox "Billing address matches shipping address" [checked]
- button "Continue to Payment"
- button "Place Order"
- heading "Order Summary" [level=2]
- text: "Total:"
"""

POOR_ARIA_CHECKOUT_ARIA_SNAPSHOT = """\
- generic:
  - generic: Checkout
  - generic: Complete shipping and payment details to finalize your research equipment purchase
  - generic:
    - generic: "1"
    - text: Shipping Address
    - generic: "2"
    - text: Payment Method
    - generic: "3"
    - text: Review & Place Order
  - generic:
    - generic: Shipping Address
    - generic:
      - text: Full name
      - generic: Jane Doe
    - generic:
      - text: Street address
      - generic: 123 Research Way
    - generic:
      - text: City
      - generic: Tech City
    - generic:
      - text: State / Province
      - generic: California
    - generic:
      - text: Postal code
      - generic: "94016"
    - generic: Billing address matches shipping address
    - generic: Continue to Payment
    - generic: Place Order
  - generic:
    - generic: Order Summary
    - text: "Total: $10.00"
"""

CHECKOUT_CONDITION_SPECS: List[Dict[str, Any]] = [
    {
        "req_id": "REQ-12",
        "condition_id": "C-12.1",
        "predicate": "In step 1 of the multi-step checkout wizard, the user must provide a non-empty shipping address and city.",
        "required_control": ("textbox", "Street address"),
    },
    {
        "req_id": "REQ-12",
        "condition_id": "C-12.2",
        "predicate": "Attempting to proceed to step 2 with an empty shipping address shall be blocked with an explicit validation error.",
        "required_control": ("button", "Continue to Payment"),
    },
    {
        "req_id": "REQ-13",
        "condition_id": "C-13.1",
        "predicate": "The checkout order summary shall calculate the final grand total as subtotal minus discounts plus shipping fee.",
        "required_control": ("textbox", "City"),
    },
    {
        "req_id": "REQ-13",
        "condition_id": "C-13.2",
        "predicate": "The displayed grand total must include shipping charges whenever shipping fee is applicable.",
        "required_control": ("textbox", "Postal code"),
    },
    {
        "req_id": "REQ-14",
        "condition_id": "C-14.1",
        "predicate": "Upon successful placement of an order, the system shall navigate to the confirmation view and completely clear all items from the shopping cart.",
        "required_control": ("button", "Place Order"),
    },
]


def evaluate_aria_snapshot_controls(
    raw_aria_tree: str,
    *,
    page_route: str = "/checkout",
    condition_specs: Sequence[Dict[str, Any]] = CHECKOUT_CONDITION_SPECS,
) -> Dict[str, Any]:
    """Parse ARIA snapshot, extract selectors, and resolve required checkout controls."""
    nodes = parse_aria_snapshot(raw_aria_tree)
    selectors = build_selectors_from_nodes(nodes, page_route=page_route)
    interactive = [s for s in selectors if s.is_interactive]

    resolved_map: Dict[str, Optional[str]] = {}
    missing_controls: List[Tuple[str, str]] = []
    for spec in condition_specs:
        cid = str(spec["condition_id"])
        role, name = spec["required_control"]
        try:
            sel = resolve_selector(selectors, role=role, name=name, page_route=page_route)
            resolved_map[cid] = sel.locator_recipe
        except NoSelectorFoundError:
            resolved_map[cid] = None
            missing_controls.append((role, name))

    return {
        "page_route": page_route,
        "parsed_node_count": len(nodes),
        "total_selector_count": len(selectors),
        "interactive_selector_count": len(interactive),
        "total_required": len(condition_specs),
        "resolved_count": sum(1 for v in resolved_map.values() if v is not None),
        "resolved_map": resolved_map,
        "missing_controls": missing_controls,
    }


def _to_extracted_condition(spec: Dict[str, Any]) -> ExtractedCondition:
    return ExtractedCondition(
        condition_id=str(spec["condition_id"]),
        document_hash="poor-aria-checkout-eval",
        source_requirement_id=str(spec["req_id"]),
        source_span=str(spec["predicate"]),
        predicate_text=str(spec["predicate"]),
        is_testable=True,
        untestable_reason=None,
        extraction_confidence=0.95,
        rationale=f"Atomic observable checkout condition {spec['condition_id']}.",
    )


def evaluate_poor_aria_checkout(
    clean_snapshot: str = CLEAN_CHECKOUT_ARIA_SNAPSHOT,
    degraded_snapshot: str = POOR_ARIA_CHECKOUT_ARIA_SNAPSHOT,
    condition_specs: Sequence[Dict[str, Any]] = CHECKOUT_CONDITION_SPECS,
) -> Dict[str, Any]:
    """Compare clean vs poor-ARIA checkout resolution and Agent 4 UNTESTED handling."""
    clean_diag = evaluate_aria_snapshot_controls(clean_snapshot, condition_specs=condition_specs)
    poor_diag = evaluate_aria_snapshot_controls(degraded_snapshot, condition_specs=condition_specs)

    verifier = VerificationAgent(run_id="poor-aria-study")
    pass_probe = ProbeResult(exit_code=0, outcome="passed", duration_s=0.35)
    approve_critic = CriticVerdict(
        verdict="APPROVE",
        assertion_validity_score=0.95,
        critique_notes="Clean semantic ARIA selectors verified observable checkout behavior.",
    )

    clean_results: List[Dict[str, Any]] = []
    poor_results: List[Dict[str, Any]] = []

    for spec in condition_specs:
        cid = str(spec["condition_id"])
        cond = _to_extracted_condition(spec)

        clean_has_sel = clean_diag["resolved_map"][cid] is not None
        clean_res = verifier.verify_condition(
            cond,
            agent3_result={
                "final": "approved",
                "iterations": 1,
                "script": 'expect(page.get_by_role("button", name="Place Order", exact=True)).to_be_visible()',
                "probe": pass_probe.model_dump(),
                "critic": approve_critic.model_dump(),
            }
            if clean_has_sel
            else None,
            no_selector_found=not clean_has_sel,
        )
        clean_results.append(clean_res.model_dump(mode="json"))

        poor_has_sel = poor_diag["resolved_map"][cid] is not None
        poor_res = verifier.verify_condition(
            cond,
            agent3_result={
                "final": "approved",
                "iterations": 1,
                "script": "",
                "probe": pass_probe.model_dump(),
                "critic": approve_critic.model_dump(),
            }
            if poor_has_sel
            else None,
            no_selector_found=not poor_has_sel,
        )
        poor_results.append(poor_res.model_dump(mode="json"))

    total = len(condition_specs)
    clean_passed = sum(1 for r in clean_results if r["execution_status"] == "PASS")
    poor_passed = sum(1 for r in poor_results if r["execution_status"] == "PASS")
    poor_untested = sum(
        1
        for r in poor_results
        if r["execution_status"] == "UNTESTED" and r["untested_reason"] == "no_selector_found"
    )
    poor_errors = sum(1 for r in poor_results if r["execution_status"] == "ERROR")
    coverage_drop_pct = ((clean_passed - poor_passed) / clean_passed * 100.0) if clean_passed > 0 else 0.0

    return {
        "total_conditions": total,
        "clean_interactive_count": clean_diag["interactive_selector_count"],
        "poor_aria_interactive_count": poor_diag["interactive_selector_count"],
        "clean_passed": clean_passed,
        "poor_aria_passed": poor_passed,
        "poor_aria_untested": poor_untested,
        "poor_aria_errors": poor_errors,
        "crashes": poor_errors,
        "coverage_drop_pct": round(coverage_drop_pct, 2),
        "clean_results": clean_results,
        "poor_aria_results": poor_results,
    }


def _capture_live_checkout_aria_snapshot(app_url: str) -> str:
    """Capture live ARIA snapshot from `{app_url}/checkout` via Playwright."""
    from playwright.sync_api import sync_playwright

    target_url = f"{app_url.rstrip('/')}/checkout"
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_page()
            page.goto(target_url, wait_until="domcontentloaded", timeout=30_000)
            return page.aria_snapshot()
        finally:
            browser.close()


def run_poor_aria_study(
    *,
    dry_run: bool = True,
    app_url: str = "http://localhost:3000",
    output_dir: Union[str, Path] = REPO_ROOT / "eval" / "results",
) -> Dict[str, Any]:
    """Run the poor-ARIA robustness comparison and write `poor_aria_results.json`."""
    degraded_snapshot = (
        POOR_ARIA_CHECKOUT_ARIA_SNAPSHOT
        if dry_run
        else _capture_live_checkout_aria_snapshot(app_url)
    )
    report = evaluate_poor_aria_checkout(
        clean_snapshot=CLEAN_CHECKOUT_ARIA_SNAPSHOT,
        degraded_snapshot=degraded_snapshot,
    )
    payload = {
        "study": "poor_aria_checkout_degradation",
        "dry_run": dry_run,
        "app_url": app_url,
        **report,
    }
    out_dir = Path(output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "poor_aria_results.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="ReqVerify Poor-ARIA Degradation Study")
    parser.add_argument("--dry-run", action="store_true", help="Use captured poor-ARIA checkout snapshot offline.")
    parser.add_argument("--url", default="http://localhost:3000", help="Running TechStore base URL for live check.")
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "eval" / "results")
    args = parser.parse_args(argv)

    payload = run_poor_aria_study(dry_run=args.dry_run, app_url=args.url, output_dir=args.output_dir)
    print(
        f"Poor-ARIA Study: clean_passed={payload['clean_passed']}/{payload['total_conditions']}, "
        f"poor_aria_untested={payload['poor_aria_untested']}/{payload['total_conditions']}, "
        f"crashes={payload['crashes']}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
