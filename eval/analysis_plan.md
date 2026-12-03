# ReqVerify Frozen Empirical Evaluation & Statistical Analysis Plan (Pre-Registered)

- **Version:** 1.0.0 (Frozen Pre-Registration — Invariant D12)
- **Date Frozen:** 2026-12-03
- **Candidate:** Induwara Yasas Jayakody (w2052261 / 20230744)
- **Scope:** Empirical evaluation protocol, hypotheses, endpoints, statistical formulations, matching rules, and validity controls frozen **prior** to executing any live benchmark runs.

---

## 1. Frozen System Configuration & Provenance Invariants

1. **Pinned Model (Invariant D1):** `claude-sonnet-5-5` across all agents (Agent 1, Agent 3 Generator & Critic) and the Zero-Shot baseline. `temperature`, `top_p`, and `top_k` are omitted (unsupported / HTTP 400 on Claude 5.5). Adaptive thinking effort is frozen at `medium`.
2. **Cache Isolation & Replicates (Invariant D5):** SQLite LLM response cache keys incorporate `(model, system, user, schema, run_id)`. Each evaluation replicate uses a distinct `run_id = "{eval_id}-{arm}-{variant}-r{replicate}"` so no replicate silently replays another replicate's cached LLM response.
3. **Black-Box Isolation (Invariant D6):** Production pipeline source code under `src/reqverify/` never reads `techstore/mutants/registry.yaml`, mutant environment flags, or `eval/ground_truth/` answer keys.
4. **Assertion Immutability (Invariant D7):** Generator repair iterations may modify Playwright locators, waits, or navigation steps, while the asserted `expect(...)` expectation signature remains immutable and AST-verified (`assertions_preserved`).
5. **Bounded Cyclic Execution (Invariant D8 / NFR-03):** Agent 3 executes per condition with a strict cap of `MAX_CRITIC_ITERS = 3` (`recursion_limit = 25` safety ceiling). Non-converging conditions emit `UNTESTED` (`untested_reason = "critic_not_converged"`, `needs_human_review = True`).
6. **Budget Guard (Invariant D9 / NFR-03):** Per-run `TokenBudgetGuard` caps each pipeline run at `MAX_TOKEN_BUDGET = 100,000` tokens (hard abort before dispatch on breach).

---

## 2. Ground Truth Corpus & SUT Variants

- **Requirements Specification:** `eval/ground_truth/requirements.md` containing **16 requirements** (`REQ-01` through `REQ-16`).
- **Condition Answer Key:** `eval/ground_truth/conditions.csv` containing **27 ground-truth conditions** (`C-01.1` through `C-16.1`):
  - **26 UI-observable conditions** (`ui_observable = True`, `expected_clean = PASS`).
  - **1 backend-only negative control condition** (`REQ-09` / `C-09.1`, `ui_observable = False`, `expected_clean = UNTESTED`).
- **Mutant Matrix:** `eval/ground_truth/mutants_expected.csv` across **11 immutable Docker variants** (`techstore:clean` plus seeded mutants `techstore:m01`..`techstore:m10`), defining **27 × 11 = 297** condition-variant ground-truth cells per replicate (**286** UI-observable cells + **11** non-UI-observable `C-09.1` cells).

---

## 3. Experimental Design & Protocols

### 3.1 Study Arms
1. **ReqVerify (Full System, Critic-ON):** Full 4-agent LangGraph pipeline (`ingest -> explore -> verify_conditions -> report`) with 3-iteration execution-grounded Critic loop.
2. **Critic-OFF Ablation:** Identical Agent 1, Agent 2, Agent 3 Generator + Playwright Prober, and Agent 4 pipeline with the Critic repair loop disabled (`PassThroughAblationCritic`: single generation pass + probe execution mapped directly to `PASS` / `FAIL` / `ERROR`, `critic_iterations = 1`).
3. **Zero-Shot Baseline (Decision D10a):** Single-prompt `claude-sonnet-5-5` structured evaluation (`eval/baselines/zero_shot.py`) conditioned on the condition predicate and clean DOM/ARIA snapshot without browser execution or iterative repair.

### 3.2 Execution Protocols (Decision D11)
- **Primary Protocol (P-B — End-to-End Black-Box):** For each SUT variant $v \in \{\text{clean}, \text{M01}, \dots, \text{M10}\}$, spin up an isolated Docker container `techstore:<variant>`, wait for `/api/health`, run all experimental replicates end-to-end with unique `run_id`s, and unconditionally `docker stop` + `docker rm -f` after each variant completes.
- **Secondary Protocol (P-A — Script Replay, Optional Budget Relief):** Generate scripts once on `techstore:clean` and replay them against mutant containers (secondary diagnostic comparison only; never replaces P-B claims).
- **Replicate Count:** $R = 5$ independent replicates per `(arm, variant)` by default (expandable up to $R = 10$ if API budget permits).

---

## 4. Condition Matching Protocol (RQ1)

Because Agent 1 generates deterministic condition IDs (`REQ-XX.k-<sha8>`) rather than ground-truth labels (`C-XX.k`), extracted conditions are matched to `eval/ground_truth/conditions.csv` as follows:
1. Normalize strings via whitespace collapsing and lowercasing (`normalize(s) = " ".join(s.lower().split())`).
2. Candidate pairs must share the exact `source_requirement_id` (`req_id`).
3. Two conditions match if either normalized `source_span` exhibits substring containment (`span_a in span_b` or `span_b in span_a`) **or** token Jaccard similarity $\ge 0.50$.
4. Perform greedy 1-to-1 matching ordered by descending similarity score so each ground-truth condition matches at most one extracted condition.
5. Secondary manual review: spot-check agreement will be recorded as raw agreement + Cohen's $\kappa$ on a stratified sample of extractions.

---

## 5. Research Questions, Hypotheses & Exact Metric Formulations

### RQ1: Requirements Extraction Quality
- **Threshold Criterion:** Recall $\ge 0.80$ on ground-truth conditions (non-strict inequality `>=` consistently applied).
- **Formulas:**
  $$\text{Precision} = \frac{\text{TP}}{\text{TP} + \text{FP}}, \quad \text{Recall} = \frac{\text{TP}}{\text{TP} + \text{FN}}, \quad F_1 = \frac{2 \cdot \text{Precision} \cdot \text{Recall}}{\text{Precision} + \text{Recall}}$$

### RQ2: Confidence Calibration
- **Binary Correctness Label ($y_i \in \{0, 1\}$):** $y_i = 1$ iff predicted `execution_status` equals ground-truth status in `mutants_expected.csv` for `(condition, variant)`; $y_i = 0$ otherwise.
- **Frozen Confidence Formula (`src/reqverify/reports/confidence.py`, Invariant D12):**
  $$\text{overall\_confidence} = \begin{cases} 0.0 & \text{if status} = \text{UNTESTED} \\ \min\left(1.0, \max(0.0, c_{\text{extraction}} \cdot c_{\text{locator}} \cdot c_{\text{critic}})\right) & \text{otherwise} \end{cases}$$
  where $c_{\text{extraction}} \in \{0.95, 0.70\}$, $c_{\text{locator}} \in \{1.00, 0.85, 0.70\}$, and $c_{\text{critic}} \in \{1.00, 0.85, 0.70\}$.
- **Primary Endpoints:**
  - **Expected Calibration Error (ECE):** $B = 10$ uniform bins over $[0, 1]$, reporting bin counts $|B_b|$ alongside:
    $$\text{ECE} = \sum_{b=1}^{B} \frac{|B_b|}{N} \left|\text{acc}(B_b) - \text{conf}(B_b)\right|$$
  - **Brier Score:** $\text{BS} = \frac{1}{N}\sum_{i=1}^{N} (p_i - y_i)^2$.
  - **AUROC:** `sklearn.metrics.roc_auc_score(y, p)` (reported when both classes occur).
  - **Calibration Plot:** 10-bin reliability diagram with sample-count histogram.

### RQ3: Execution-Grounded Critic Ablation
- **Hypotheses:**
  - $H_{0,\text{RQ3}}$: There is no difference in per-condition pass/accuracy rate between Critic-ON (`ReqVerify`) and Critic-OFF across identical conditions and variants.
  - $H_{1,\text{RQ3}}$: Execution-grounded Critic repair changes the per-condition pass rate / verdict accuracy ($\alpha = 0.05$, two-sided).
- **Endpoints:** First-pass pass rate (iteration 1), final pass rate (after up to 3 iterations), verdict mapping accuracy, absolute delta $\Delta$, paired 95% bootstrap CI, and **two-sided Wilcoxon signed-rank test** (`scipy.stats.wilcoxon(..., alternative="two-sided", zero_method="wilcox")`) paired over unique conditions (zero-difference edge case returns $W=0.0, p=1.0$).

### RQ4: End-to-End Fault Detection & Verdict Accuracy
- **Endpoints:**
  - **4-Class Verdict Accuracy & Per-Class P/R:** Across `PASS`, `FAIL`, `ERROR`, `UNTESTED`.
  - **Fault-Detection Recall:** Proportion of the 10 seeded mutants $\text{M01}$–$\text{M10}$ detected:
    $$\text{Fault-Detection Recall} = \frac{|\{m \in \{M01 \dots M10\} : \exists c \in V(m),\; \hat{y}_{c,m} = \text{FAIL}\}|}{10}$$
    where $V(m)$ is the set of conditions expected to `FAIL` on mutant $m$. Note: an `ERROR` verdict (locator timeout / script crash) does **not** count as mutant detection.
  - **Clean False-Alarm Rate:** $\frac{|\{c \in \text{UI-observable} : \hat{y}_{c,\text{clean}} = \text{FAIL}\}|}{26}$.
  - **`UNTESTED` Precision:** $\frac{\text{TP}_{\text{UNTESTED}}}{\text{TP}_{\text{UNTESTED}} + \text{FP}_{\text{UNTESTED}}}$.

---

## 6. Resampling, Random Seed & Stopping Rules

- **Clustered Bootstrap (Correction 11 / Guide §11.2):** Because the same 27 conditions recur across replicates, pooling rows across replicates would under-estimate variance. All 95% confidence intervals resample **unique condition clusters** with replacement ($B = 2{,}000$ minimum; $10{,}000$ permitted in final reporting) using `np.random.default_rng(seed=42)`, taking empirical 2.5th and 97.5th percentiles.
- **Significance Level:** $\alpha = 0.05$ throughout.
- **Deterministic Random Seeds:** Default PRNG seed `42` across bootstrap resampling, dry-run fixtures, and tie-breaking.
- **Stopping Rules:**
  1. Abort active run immediately if `TokenBudgetExceededError` or `BudgetExceededError` fires (`MAX_TOKEN_BUDGET = 100,000` / run cap).
  2. Never retry Agent 3 beyond `MAX_CRITIC_ITERS = 3`.
  3. Unconditionally tear down Docker SUT container on normal completion or exception (`finally: docker stop && docker rm -f`).

---

## 7. Stated Threats to Validity (Guide §11.4)

1. **Single Self-Authored SUT & Requirements:** TechStore and `requirements.md` were co-authored under controlled assumptions; mitigated partially via dev/eval split (Invariant D13) and independent review, while limiting external generalizability (Baltes & Ralph, 2022; Runeson & Höst, 2009).
2. **ARIA Accessibility Assumption:** Agent 2 assumes semantic ARIA roles and accessible names on clean TechStore controls.
3. **Seeded Mutant Construct Validity:** M01–M10 represent realistic web defects across validation, filtering, cart arithmetic, checkout state, and admin persistence, but do not exhaust wild production failure modes.
4. **LLM Model Retirement & Non-Determinism:** Anthropic model `claude-sonnet-5-5` omits `temperature`; replicability relies on SQLite LLM caches and `RunManifest` archives (§6.4).
