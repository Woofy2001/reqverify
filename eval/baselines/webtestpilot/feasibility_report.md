# WebTestPilot Baseline Feasibility & License Audit (Decision D10b)

- **Audit Date:** 2026-12-03
- **Audited Artifact:** `code-philia/WebTestPilot` (Teoh et al., *"WebTestPilot: Agentic End-to-End Web Testing against Natural Language Specification by Inferring Oracles with Symbolized GUI Elements"*, *Proc. ACM Softw. Eng.* 3(FSE), article FSE087, 2026; arXiv:2602.11724; DOI: `10.1145/3797115`)
- **Formal Determination:** **DEFERRED (Hardware & Stack Incompatibility on Local Windows Workstation)**; retain Zero-Shot `claude-sonnet-5-5` ([zero_shot.py](file:///d:/IIT/4th%20Year/Final%20Year%20Project/Implementation/reqverify/eval/baselines/zero_shot.py), Decision D10a) as the controlled primary comparative baseline.

---

## 1. Repository & Licensing Audit

| Dimension | Verified Finding | Implications for ReqVerify |
|---|---|---|
| **Upstream Repository** | `https://github.com/code-philia/WebTestPilot` | Publicly available research implementation accompanying Teoh et al. (FSE 2026). |
| **License** | **CC-BY-4.0** (Creative Commons Attribution 4.0 International) | Permits sharing and adaptation with explicit attribution. However, CC-BY-4.0 is a **content/documentation license rather than an OSI software license** (lacks an explicit software patent grant clause, and adaptation carries Share-alike/attribution hygiene considerations alongside ReqVerify's MIT `pyproject.toml` metadata). |
| **Maintenance & Build Packaging** | Research monorepo using `uv`, `just` command runner recipes (`just setup`, `just install-webtestpilot`, `just generate-baml`), Git submodules, and Docker/Docker Compose. | Cannot be imported as a clean PyPI wheel into `reqverify`'s `.venv` without external code-generation build steps (`just` + BAML). |

---

## 2. Dependency, Runtime & Hardware Compatibility Audit

1. **BAML Code-Generation Toolchain:** WebTestPilot serializes structured prompts through **Boundary ML (`BAML`)** compiler recipes rather than pure Anthropic `client.messages.parse()` Pydantic v2 schemas, introducing an external schema compiler toolchain dependency.
2. **Local GPU / `vLLM` Visual Grounding Stack (SoM Mode):** The published paper evaluation's Set-of-Mark (SoM) GUI symbolization relies on a local vision-grounding model server (`inclusionAI/UI-Venus-Ground-7B` or equivalent) hosted via **`vllm==0.19.0`**, PyTorch, `transformers`, and `accelerate`. `vLLM` requires **Linux + NVIDIA CUDA GPU VRAM (>= 16–24 GB)** and is unsupported on our local **Windows CPU-only development workstation**.
3. **API & Schema Alignment Mismatch (Metric / Confounder Risk):**
   - WebTestPilot executes dynamic `browser-use` / action-step loops producing step-level inferred pre/post-condition oracles, rather than decomposing a Markdown specification into deterministic hashed atomic `ExtractedCondition` records (`REQ-XX.k-<sha8>`).
   - It produces no calibrated per-condition `overall_confidence` score (RQ2), lacks ReqVerify's strict `FAIL` vs `ERROR` vs `UNTESTED` (`not_ui_observable`, `no_selector_found`, `critic_not_converged`) taxonomy (Invariant D3), and does not separate Locator/Playwright crashes from application defects.
   - Comparing WebTestPilot running non-equivalent multimodal/SoM grounding models against ReqVerify running text-only `claude-sonnet-5-5` introduces severe model/modality confounders that invalidate controlled RQ comparisons.

---

## 3. Decision & Future Linux+GPU Reproduction Path

- **Primary Comparative Control (Retained):** Zero-Shot `claude-sonnet-5-5` ([zero_shot.py](file:///d:/IIT/4th%20Year/Final%20Year%20Project/Implementation/reqverify/eval/baselines/zero_shot.py)) holds model, prompt tokens, effort, and condition corpus constant, isolating the marginal value of ReqVerify's multi-agent ARIA exploration + bounded execution-grounded Critic loop cleanly.
- **Dissertation Positioning (Guide §1 item 8):** Frame ReqVerify against WebTestPilot conceptually on **explicit architecture & evaluation contributions**: (i) requirement-to-condition SHA traceability, (ii) strict 4-class `FAIL`/`ERROR`/`UNTESTED` separation, (iii) deterministic structural confidence calibration (RQ2), and (iv) paired execution-grounded Critic ablation (RQ3).
- **Future External-Validity Reproduction Steps (Linux + CUDA GPU Host):**
  1. Provision Linux host with `uv`, `just`, Docker, and NVIDIA GPU (`>= 24 GB` VRAM for `vllm==0.19.0`).
  2. Clone `code-philia/WebTestPilot` with `--recurse-submodules`, run `just setup` and `just generate-baml`.
  3. Serve clean `techstore:clean` and `techstore:m01`..`techstore:m10` via Docker (`Protocol P-B`) and feed `eval/ground_truth/requirements.md` condition clauses sequentially, mapping step-level failures post-hoc into ReqVerify's verdict table with explicit `CC-BY-4.0` attribution.
