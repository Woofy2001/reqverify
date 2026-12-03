# Failure Modes, Boundary Conditions & Stretch Extensions (Dissertation Notes — Chapters 5 & 6)

> **Provenance Notice:** These architectural notes synthesize verified code behavior, licensing audits, and offline boundary tests implemented in Phase 10. Quantitative live API metrics must be populated solely from `eval/results/eval_dataset.json` after executing the live `Protocol P-B` runs; synthetic `--dry-run` fixtures validate software correctness only and must **not** be reported as empirical findings.

---

## 1. Comparative Baseline Positioning: Zero-Shot vs. WebTestPilot (Decision D10)

### 1.1 Controlled Baseline Selection (Zero-Shot `claude-sonnet-5-5`)
To isolate the causal contribution of multi-agent ARIA exploration (`Agent 2`) and bounded execution-grounded Critic repair (`Agent 3`), our primary baseline ([zero_shot.py](file:///d:/IIT/4th%20Year/Final%20Year%20Project/Implementation/reqverify/eval/baselines/zero_shot.py)) evaluates each ground-truth condition against the captured ARIA/DOM snapshot using the exact same pinned model (`claude-sonnet-5-5`, medium adaptive reasoning effort, omitted `temperature`/`top_p`/`top_k`). Holding the underlying LLM fixed eliminates cross-model confounders across RQ2 and RQ4.

### 1.2 WebTestPilot Feasibility Audit Summary (Decision D10b)
As documented in [feasibility_report.md](file:///d:/IIT/4th%20Year/Final%20Year%20Project/Implementation/reqverify/eval/baselines/webtestpilot/feasibility_report.md), live head-to-head execution of `code-philia/WebTestPilot` (Teoh et al., FSE 2026 / arXiv:2602.11724, DOI `10.1145/3797115`) is **deferred** on the local Windows evaluation workstation due to:
1. **License Differences:** Distributed under `CC-BY-4.0` (requiring explicit attribution; content license rather than standard OSI software license).
2. **GPU/Build Stack Requirements:** Paper Set-of-Mark (SoM) localization requires a Linux+CUDA server running local vision-grounding weights (`UI-Venus-Ground-7B`) via `vllm==0.19.0`, `PyTorch`, `just`, and generated `BAML` clients.
3. **Granularity Mismatch:** WebTestPilot infers step-level GUI action oracles without ReqVerify's hashed requirement traceability (`REQ-XX.k-<sha8>`), deterministic structural confidence tiers, or `FAIL` vs. `ERROR` vs. `UNTESTED` failure classification.

---

## 2. Accessibility Degradation & Failure Mode Taxonomy (Poor-ARIA Study)

### 2.1 Why ARIA Quality Is a Controlled Assumption (Guide §8.1, NFR-02)
Agent 2 (`AppExplorerAgent`) discovers interactive elements by parsing Playwright's `page.aria_snapshot()` tree (`parse_aria_snapshot`) and synthesizing strict-mode role locators (`page.get_by_role(role, name=..., exact=True)`). Clean TechStore adheres to semantic HTML (`<button>`, `<input>`, `<select>`, `<nav>`, `<label>`), representing modern WCAG AA web practice.

### 2.2 Empirical Behavior Under Degraded Accessibility (`techstore/variants/poor_aria/`)
In [checkout_page.tsx](file:///d:/IIT/4th%20Year/Final%20Year%20Project/Implementation/reqverify/techstore/variants/poor_aria/checkout_page.tsx), all semantic tags and ARIA attributes are stripped in favor of clickable `<div>`/`<span>` handlers and `contentEditable` blocks — a pattern still observed on legacy enterprise UIs. Running [poor_aria_study.py](file:///d:/IIT/4th%20Year/Final%20Year%20Project/Implementation/reqverify/eval/experiments/poor_aria_study.py) demonstrates ReqVerify's **fail-safe boundary behavior**:
- **Selector Starvation:** Playwright's `aria_snapshot()` collapses unlabelled `<div>` trees into `- generic:` and `- text:` nodes (`0` interactive selectors extracted vs. `>= 7` interactive controls on clean Checkout).
- **Graceful Degradation Instead of Hallucination or Crash:** Rather than synthesizing brittle XPath/CSS hacks or crashing with Playwright `TimeoutError` (`ERROR`), Agent 2 / Agent 4 deterministically short-circuit the affected conditions to **`UNTESTED`** with `untested_reason = "no_selector_found"`, `overall_confidence = 0.0`, and `0` runtime errors (`crashes = 0`).
- **Practical Trade-Off & Future Mitigation:** Strict semantic reliance intentionally trades **recall on inaccessible DOMs** for **zero brittle selector maintenance and high verdict precision**. Integrating optional multimodal/SoM fallback locators (comparable to WebTestPilot's visual grounding) constrained to `locator_tier = "visual_fallback"` (`c_locator < 0.70`) represents the clearest future extension to recover legacy non-ARIA coverage while preserving calibration honesty.

---

## 3. Beyond Single-Run Accuracy: Confidence vs. Cross-Replicate Consistency

### 3.1 Theoretical Motivation
Because Claude Sonnet 5.5 disallows `temperature = 0` (Correction 2 / Invariant D1), repeated pipeline replicates over identical `(condition, SUT)` inputs can exhibit stochastic variation, especially on multi-step repair loops or ambiguous `.nth(...)` selectors.

### 3.2 Entropy-Predictability Metric (`eval/experiments/confidence_consistency_study.py`)
For each UI-observable condition $C$ executed across $R = 10$ independent replicates (`run_id` isolated per Invariant D5), we filter binary `PASS`/`FAIL` verdicts and compute Shannon verdict entropy:
$$H(C) = -\sum_{s \in \{\text{PASS}, \text{FAIL}\}} p(s)\log_2 p(s) \in [0, 1]$$
and empirical predictability $P(C) = 1 - H(C)$, where $P(C) = 1.0$ denotes unanimous agreement across replicates and $P(C) = 0.0$ denotes a maximally unstable 50/50 split.

Correlating mean structural `overall_confidence` with $1 - H(C)$ via **Spearman rank correlation ($\rho$)** tests whether ReqVerify's frozen confidence formula (`c_extraction * c_locator * c_critic`) serves as an early warning signal for fragile verification targets (RQ2 extension) in addition to single-run calibration (ECE, Brier, AUROC).
