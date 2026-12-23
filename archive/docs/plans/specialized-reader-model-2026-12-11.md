# Specialized Reader & KG-Annotator Model Plan (2026-12-11)

Status: **design / ready to gate on existing benchmarks** (no training or paid distillation run yet).
Tracks backlog item: `docs/backlog.md` (2026-11-09, *A specialised reader*).

## 1. Goal: One Small Open Model, Two Narrow Roles

Can we train/distill a compact open model (`4B–8B` parameters, e.g., Qwen3-4B/8B or Llama-3.1-8B-Instruct with QLoRA/LoRA) that handles **both**:

1. **Pipeline Reader (Mode A — claim-conditioned verification):** replaces or pre-filters `verify_claim/v24` on `(claim, card_context, paper_abstract_or_excerpt)` → structured `EvidenceRecord` (`stance`, `relation_to_claim`, `quote`, `quote_role`, `design`, `n_total`, `effect_reported`, `qualifiers_match`, `outcome_match`, `flags`).
2. **KG First-Pass Extractor (Mode B — paper-only extraction):** parses `corpus/<pmid>.md` (or `corpus_full/<pmid>.md` section/table chunks) → `longevity-kg` observation JSONL rows (`intervention`, `organism`, `outcome`, `result`, `by_metric`, `design`, verbatim `quote`) verified by `validate.py`.

**Verdict: Yes, realistically feasible and high-leverage — provided we keep it strictly narrow and code-verified.**
- Both tasks are **extractive + constrained classification** (structured JSON + verbatim quote copying + context matching), NOT open-ended scientific reasoning or hypothesis generation.
- Small 4B–8B models fine-tuned on high-signal structured extraction routinely match or beat frontier general-purpose API models on schema compliance, calibration, and extraction precision — while eliminating three chronic pain points of the current pipeline:
  1. **Run-to-run reader noise:** frozen local weights at `temperature=0` remove API drift and model-version silently changing (currently two runs of the same API reader correlate at `rho ~ 0.81`).
  2. **Marginal cost at scale:** `\$0` per paper after training enables reading 20–50 abstracts/claim, full-text excerpts, cross-link checks, and processing thousands of `longevity-kg` papers without API bills.
  3. **Strict cutoff & anti-hallucination behavior:** fine-tuning directly enforces "never infer missing fields from background knowledge; output `null` and verbatim quotes only" (combined with existing deterministic code guards).

## 2. Why Two Modes in One Model Works (and Where the Boundary Is)

| Dimension | Mode A: Pipeline Reader (`verify_claim`) | Mode B: KG Annotator (`longevity-kg`) |
|---|---|---|
| Input | Claim + PICO qualifiers + 1 paper (title + abstract / excerpt) | 1 paper (`corpus/<pmid>.md` or full-text section) |
| Output | Single-claim `EvidenceRecord` JSON (`stance`, `relation_to_claim`, `qualifiers_match`, `outcome_match`, verbatim `quote`) | All structured observations in the paper (per sex/dose/strain/metric) + verbatim `quote` |
| Shared skills | Verbatim span extraction, study design / sample size / endpoint / direction / significance parsing, separating `finding` vs `background` vs `speculation`, recognizing null/subgroup results | Same core biomedical parsing skills |
| Distinct skill | Judging `intervention_match` (`exact/class/category/other`), `outcome_match` (`same/narrower/other`), and `actual_contrast` relative to a target claim | Exhaustive multi-arm / multi-stratum decomposition (`by_metric`, signed `effect_size`) |
| Risk | Over-generalizing or missing subtle cross-class interventions | Splitting/merging table rows on long full texts |

**Design choice:** Train a **single multi-task LoRA** with an explicit task prefix (`[TASK:VERIFY_CLAIM]` vs `[TASK:EXTRACT_KG]`) — or two lightweight task adapters on the same base weights so one task's schema never bleeds into the other.

## 3. Training Data & Strict Anti-Leakage Split

Every training and evaluation dataset must stay cleanly separated:

### Allowed Training Sources (Private `longevity-kg` + Public Biomedical Datasets)
1. **Verified `longevity-kg/extracted/*.jsonl`** (validated with `validate.py`, `0` errors; currently ~6.2k+ abstract observations and growing full-text rows via the Hydrogen/Sol pipeline in `docs/plans/kg-fulltext-annotation-plan-2026-12-10.md`).
2. **Existing `hyp-arena` / `longevity-kg` verified reader traces** (`verify_claim/v21–v24` outputs that passed verbatim quote checks + code consistency checks, **strictly excluding** any PMID or trial unit appearing in holdout benchmarks).
3. **Hard negative / mutation synthesis (free, deterministic):** following `specs/reading/known-facts-test-2026-11-09.yaml` and `verify_claim/v24` rules, generate mutated `(claim, abstract)` pairs from real validated observations:
   - flipped direction (`increase` ↔ `decrease`),
   - wrong species / strain / sex / dose / population,
   - neighboring outcome construct (strength vs muscle mass, biomarker vs clinical event),
   - `within_group` change masquerading as `between_groups` contrast,
   - `background` / `speculation` sentence vs `finding`.
4. **Public biomedical claim-verification transfer data:** `SciFact` (`SUPPORTS`/`CONTRADICTS`/`NEI` + rationale sentences) and `EvidenceInference` (ICO prompt → `significantly increased/decreased/no significant difference` + evidence span), mapped into the `[TASK:VERIFY_CLAIM]` format.
5. **CT.gov structured results (`longevity-kg` frozen corpus):** primary outcome tables paired with structured labels (positive/null/negative, n, arms, design) for pre-training/auxiliary supervision.

### Strictly Frozen Holdouts (NEVER in Training or Prompt Examples)
- **`longevity-kg/gold/`** — strictly forbidden for training, tuning, or inspection (`longevity-kg/AGENTS.md` Rule 8). Reserved solely for Mode B blind scoring.
- **`hyp-arena` reading holdouts:**
  - `holdout_200` (existing `verify_claim/v24` evaluation set: positive exact, mutation catch, forbidden errors),
  - **Argon Pack 16** (20 links, 400 link-paper pairs, 94 gold findings) and **Argon Pack 25** (20 fresh outcome links, 111 gold findings) — zero PMID overlap with training!
- **Time/entity hygiene:** deduplicate by `pmid` and `nct_id` across train vs holdout before training.

## 4. Phased Roadmap & Go/No-Go Gates

### Phase 0 — Zero-Training Baselines & Dataset Export (Free, Local)
1. Export clean train/val JSONL from `longevity-kg/extracted/` + deduplicated historical traces (asserting `0` overlap with `gold/`, `holdout_200`, Pack 16, Pack 25).
2. Measure an **off-the-shelf baseline** (e.g., existing `SciFact` / DeBERTa NLI or zero-shot `Qwen3-4B/8B` quantized) on Pack 16 / Pack 25 / `holdout_200` to establish the floor.

### Phase 1 — Mode A Pilot: Specialized Pipeline Reader (`4B–8B` QLoRA)
- Train single-paper `[TASK:VERIFY_CLAIM]` adapter (input: claim + 1 paper, not 10-paper batches — smaller context = higher accuracy and trivial parallelism).
- Post-process with **all existing deterministic code checks** in `hyparena/reading/verifier.py` (`_norm(quote) in _norm(text)`, `enforce_relation_to_claim`, `_context_match`, `verify_risk_domains`).
- **Go/No-Go gate (must beat or match current `verify_claim/v24` & `v21`):**
  - On `holdout_200`: `positive_exact >= 93%`, `mutation_catch >= 93%`, `forbidden_error <= 5%`, `quote_verbatim = 100%`.
  - On Argon Pack 16 & Pack 25 (zero-overlap): `recall >= 0.60`, `precision >= 0.85`, `side >= 0.94` (matching `v21` at `\$0` marginal cost and `0` run-to-run variance).
  - **Fallback hybrid option if recall/edge cases lag:** use the local 4B–8B model as **Stage-1 filter + structured extractor** (dropping 70–85% obvious non-matches at `\$0`), and route only ambiguous/high-stakes papers (`15–30%`) to the frontier API reader.

### Phase 2 — Mode B Pilot: KG First-Pass Annotator
- Once the full-text KG gold/audit set from `docs/plans/kg-fulltext-annotation-plan-2026-12-10.md` reaches 500–1,000 clean full-text + abstract papers, train the `[TASK:EXTRACT_KG]` adapter.
- Use it in a **Generate → `validate.py` → Frontier-Audit** loop:
  - Local model generates candidate JSONL rows at `\$0`;
  - `validate.py` checks schema, signed effects, and verbatim quotes deterministically;
  - Only rows failing `validate.py` or a 10% random audit sample go to a frontier model (Sol/Claude/Gemini) for correction → active-learning flywheel.
- **Go/No-Go gate:** `validate.py` first-pass pass rate `>= 90%`, critical error rate `0%` and total field error rate `<= 5%` on a blind 100-row audit (same bar as `docs/plans/kg-fulltext-annotation-plan-2026-12-10.md`).

## 5. Compute & Deployment Footprint

- **Training:** `Qwen3-4B` or `Qwen3-8B` QLoRA (rank 16–32, 3 epochs on ~15k–40k examples) runs in **1–3 hours on a single 24 GB GPU** (RTX 3090/4090 or rented A10G/L4 for `~\$2–\$5`).
- **Inference:** 4-bit GGUF / AWQ or vLLM locally or on a cheap GPU instance: ~50–100 papers/sec batched (10× faster than external API calls, deterministic, offline-capable).
- **Risk & Limitations:**
  - Must NOT be used as a standalone hypothesis generator or novelty judge (those require broad world/domain reasoning).
  - Requires periodic re-checking whenever `verify_claim` schema changes (e.g., adding a new `relation_to_claim` or RoB domain requires regenerating synthetic/distilled targets for that field).

## 6. Empirical Benchmark Log (2026-12-12 – 2026-12-13)

### Experiment A — Search Reranker Tournament on Argon Pack 18 (COMPLETED & ADOPTED)
- **Setup:** Frozen Pack 18 full candidate pool (`30` trials, `22,679` raw link-paper pairs → `12,532` unique papers after cross-link dedup of `44.7%`, `149` gold, `50` holdout). Evaluated on Kaggle `2×T4` (`0` OOM, `0` errors) and local CPU ONNX (`SigmaHealth/MedCPT-Cross-Encoder-onnx`).
- **Results (at reading budget `top-45/trial`, matching paid `DeepSeek 0–3` median `45`):**
  - Paid `DeepSeek 0–3` baseline (`fill=10, cap=20`): recall `0.483`, holdout `0.520`, `27/30` trials.
  - **`Ens MedCPT-CE + BM25 RRF` (`w=1.0:0.5, k=30`, unified pool):**
    - `top-45`: recall **`0.490`**, holdout `0.500`, **`28/30`** trials (`0 USD`, `3.2 s/trial` T4, `~10–16 s/trial` CPU ONNX).
    - `top-80`: recall **`0.537`**, holdout **`0.560`**, **`29/30`** trials.
  - Rejected alternatives (all degraded recall at `top-45` vs `MedCPT + BM25`):
    - `Ens MedCPT + BGE-v2-m3`: `0.416` (`28/30`)
    - `Ens MedCPT-Uni + PerLink`: `0.389` (`28/30`)
    - `Ens MedCPT + Qwen3-Reranker-0.6B`: `0.383` (`27/30`)
    - `Ens MedCPT + Qwen3-Reranker-4B`: `0.329` (`25/30`; solo `Qwen3-4B` `0.188`, `87 min` on T4)
- **Decision (adopted 2026-12-13):** Wire unified `MedCPT-Cross-Encoder + BM25 RRF` into `hyparena/search/medcpt.py`, `retrieve_unified_medcpt`, `verifier.py`, and `configs/runs/v5-flash.yaml` (`search: unified_medcpt`, `medcpt_top_k: 45`, graceful fallback to `filtered`). No GPU reranker needed for search.

### Experiment B — Zero-Shot Local Open Reader Benchmark on Frozen `holdout_200` (COMPLETED)
- **Baseline (`gemini-3.5-flash v24`, `1.85 USD`):** `positive_exact 95.8% (69/72)`, `null_catch 75.0% (21/28)`, `mutation_catch 96.0% (96/100)`, `forbidden_error 4.0% (8/200)`, `quote_grounding 100.0%`.
- **v1 diagnostic run (Colab `Tesla T4` `15.6 GB`, `llama-server b13171 CUDA`, 2026-12-13):**
  - Confirmed `CUDA0` execution (`MedGemma-2-E4B` `5.13 GB` and `Qwen3-8B` `5.03 GB` fit easily in 15 GB; `MedGemma-2-26B-MoE` `17.01 GB` requires `>=20 GB` VRAM such as `2×T4` or `L4`).
  - Revealed two harness pitfalls that must always be avoided when running local open readers: (1) omitting `--jinja --reasoning-budget 0` left Gemma 4 thinking enabled and exhausted `max_tokens`; (2) passing the 42-field `v24.j2` prompt into a `-c 6144 -np 2` (`3,072` tokens/slot) server left only ~260–365 output tokens after the ~2.7k-token prompt, truncating `50/50` (`MedGemma-2-E4B`) and `45/50` (`Qwen3-8B`) full-schema responses.
- **v2 controlled run (Colab `Tesla T4` `15.6 GB`, `llama-server b13171 --jinja --reasoning-budget 0`, `response_format: json_object`, `v24_lean` = exact Steps 1–3 rules with 10 core verdict fields on all `200/200` cases of frozen `holdout_200`, 2026-12-13):**

| Model (Zero-Shot, `holdout_200`, n=200) | Positive exact | Null catch | Mutation catch | Species / Sex / Endpoint / Dir flip | Forbidden err | Quote ground | JSON ok / Trunc | Speed (T4, `-np 2`) | Avg out tok | Cost |
|---|---:|---:|---:|---|---:|---:|---:|---:|---:|---:|
| `gemini-3.5-flash v24` *(API baseline)* | `95.8%` (69/72) | `75.0%` (21/28) | `96.0%` (96/100) | — | `4.0%` (8/200) | `100.0%` | `100%` / `0` | API | — | `1.85 USD` |
| **`MedGemma-2-E4B`** (`UD-Q4_K_XL`, 5.13 GB) | **`94.4%` (68/72)** | **`64.3%` (18/28)** | `89.0%` (89/100) | `100%` (39/39) / `83.3%` (5/6) / `80.6%` (25/31) / `83.3%` (20/24) | `5.5%` (11/200) | **`100.0%`** | **`100%` / `0`** | **`3.48 s/case`** | `177.6` | **`0 USD`** |
| `Qwen3-8B` (`Q4_K_M`, 5.03 GB) | `86.1%` (62/72) | `46.4%` (13/28) | **`90.0%` (90/100)** | `92.3%` (36/39) / `100%` (6/6) / `93.5%` (29/31) / `79.2%` (19/24) | **`4.5%` (9/200)** | **`100.0%`** | **`100%` / `0`** | `5.00 s/case` | `147.9` | **`0 USD`** |

- **v3 synchronized benchmark run (Colab `Tesla T4` `15.6 GB`, `MedGemma-2-E4B` `UD-Q4_K_XL`, `v24_lean`, updated `kg_reading_run.py` with `claim_override` + null-mutation fix, new strict `kg_reading_eval.py` + `claim_grid.py`, 2026-12-13):**
  1. **Synchronized `holdout_v2` (`n=200`, strict mutation scoring, `4.65 s/case`, `0` truncations, `2` HTTP timeouts, `0 USD`):**
     - `positive_exact_rate`: **`94.4%` (`68/72`)** *(passes Phase 1 gate `>=93%`)*
     - `null_catch_rate`: **`67.9%` (`19/28`)**
     - `mutation_catch_rate` **(strict!)**: **`94.0%` (`94/100`)** *(passes Phase 1 gate `>=93%`; legacy `95.0%`; `mutation_irrelevant_rate = 2.0%`; breakdown: `species_flip 100.0%` 39/39, `endpoint_flip 93.5%` 29/31, `direction_flip 87.5%` 21/24, `sex_flip 83.3%` 5/6)*
     - `forbidden_error_rate`: **`2.0%` (`4/200`)** *(passes Phase 1 gate `<=5%` with 2.5× margin)*
     - `quote_grounding_rate`: **`100.0%`** *(passes Phase 1 gate `100%`)*
  2. **Synthetic `claim_grid` (`n=268` invented-compound cases, `3.30 s/case`, `100%` valid JSON, `0` truncations, `0 USD`):**
     - Overall: `acceptable 79.9%`, `exact 75.0%`, `forbidden 17.9%`.
     - Strong axes: `claim_sex=other 100.0%` (72/72, `0%` forb), `role=speculation 100.0%` (`0%` forb), `outcome=other 92.9%` (`0%` forb), `system=human 86.6%`, `intervention=synonym 86.1%`, `intervention=exact 85.5%`, `intervention=analog 83.3%`, `direction=match 83.7%`, `direction=null 81.8%`.
     - **Exact diagnostic failure modes exposed by `claim_grid` (invisible on `holdout_v2`):**
       1. `intervention=unrelated`: **`0.0%` acceptable / `66.7%` forbidden (n=18)** — harness/code gap: `postprocess_record` downgraded `intervention_match="other"` to `"related"` instead of dropping to `"irrelevant"` (and did not enforce `names_intervention()`). Fixable deterministically in code.
       2. `outcome=same_negative` (polarity trap: *"reduces memory decline"* vs *"memory scores fell faster"*): **`69.6%` acceptable / `30.4%` forbidden (n=92)** and `direction=opposite` (`73.9%` / `23.9%` forb) — genuine zero-shot 4B reasoning weakness on double-negative polarity inversion; **#1 target for QLoRA / few-shot**.
       3. `species=other` on `mouse ↔ rat` (`system=mouse` `73.1%` vs `system=human` `86.6%`) and `role=background` (`75.0%` / `25.0%` forb) — **#2 target for QLoRA**.

- **Decisions & Architectural Conclusions (2026-12-13):**
  1. **`MedGemma-2-E4B` (`Gemma 4` biomedical, 5.13 GB Q4_K_XL) is confirmed as the Phase 1 base model** — completely zero-shot on synchronized `holdout_v2` it already passes the Phase 1 Go/No-Go gate on `positive_exact` (`94.4%`), strict `mutation_catch` (`94.0%`), `forbidden_error` (`2.0%`), and `quote_grounding` (`100.0%`) at `0 USD`.
  2. **Deterministic unrelated-intervention bug FIXED in production `verifier.py` (2026-12-13):**
     - `enforce_relation_to_claim()` now normalizes `intervention_match in ("no", "different", "none", "other")` → `"irrelevant"` (previously downgraded to `"related"`), `verify_claim()` excludes `"irrelevant"` records from `cv.no_stance`, and `unresolved_compound_unmentioned()` flags unresolved single-token compounds claimed `exact` when absent from `title + abstract` → `"other"` → `"irrelevant"`.
     - Verified with `189/189` pytest passing (`tests/test_claim_grid.py::test_unrelated_intervention_guards_in_verifier`, `test_verify_claim_drops_unrelated_intervention_to_irrelevant`): catches `18/18` `claim_grid` `intervention=unrelated` cases with `0/250` false positives on `exact`/`synonym`/`analog` and `0/100` false drops on `holdout_v2` originals.

## 7. Tracked Reader Weaknesses & Future Work Backlog (2026-12-13)

Every weakness below was isolated quantitatively by `holdout_v2` (strict, `n=200`) and `claim_grid` (`n=268`) and is tracked as a concrete work item for Phase 1 QLoRA + two-stage reader integration:

| Priority | Weakness | Observed Zero-Shot Metric (`MedGemma-2-E4B`) | Root Cause | Planned Fix (Concrete Action) |
|---|---|---|---|---|
| **DONE** | `intervention=unrelated` (`pelafin` vs `velutrin`) | `0.0%` acc / `66.7%` forb (`n=18`, pre-fix) | `enforce_relation_to_claim` mapped `other -> related` and `names_intervention` skipped unresolved compounds | **Fixed in `hyparena/reading/verifier.py` (2026-12-13)** + `tests/test_claim_grid.py` (`18/18` caught, `0` FP on `holdout_v2`/`claim_grid`) |
| **P1 (QLoRA #1)** | Double-negative polarity traps (`same_negative` × `opposite`) | `outcome=same_negative`: `69.6%` acc / `30.4%` forb (`n=92`); `direction=opposite`: `73.9%` / `23.9%` forb | Zero-shot 4B confuses sign inversion on negatively-framed claims (*"reduces decline"* vs *"scores fell faster"*) | Generate targeted synthetic polarity-inversion pairs (`reduces/prevents/attenuates decline/loss/impairment` × `preserved/worsened/unchanged`) in QLoRA training + add 1 concise polarity contrast example |
| **P2 (QLoRA #2)** | Null-result catch rate (`no_effect` → `direct_contradiction`) | `holdout_v2`: `67.9%` (`19/28`) vs `gemini-3.5-flash` `20/20` | Model occasionally softens null/NS findings into `related` or `direct_support` when secondary/trend wording exists | Oversample verified `no_effect` / NS primary-outcome rows from leak-free `longevity-kg/extracted/` in QLoRA training (0 overlap with `holdout_v2` / `gold/`) |
| **P3 (QLoRA #3)** | Closely related species mismatch (`mouse ↔ rat`) | `claim_grid` `system=mouse`: `73.1%` acc / `24.6%` forb vs `system=human`: `86.6%` (while `human ↔ mouse` on `holdout_v2` is `100%`) | Zero-shot 4B blurs rodents (`mice` vs `rats`) as same species | Include explicit `mouse ↔ rat` and `C. elegans ↔ Drosophila` species-flip negatives in QLoRA training + explicit rodent warning in prompt |
| **P4 (QLoRA #4)** | `quote_role="background"` vs `"finding"` | `claim_grid` `role=background`: `75.0%` acc / `25.0%` forb (`n=12`; 3/12 treated cited prior work as own finding) | Study-rationale / protocol abstracts citing an earlier group's result trigger `finding` | Include protocol/rationale/cited-work negatives in QLoRA training; keep deterministic `quote_role in ("background", "speculation") -> related` code guard |
| **P5 (Arch)** | Full 42-field `v24.j2` truncation on local 4B/8B models | `v24_full` (`-c 6144 -np 2`): `50/50` truncated vs `v24_lean`: `0/468` truncated (`160–178` avg tok) | 42-field prompt + output exceeds per-slot budget and wastes tokens on irrelevant/related papers | Implement **two-stage local reading**: Stage 1 `v24_lean` (10-field core verdict + verbatim quote on all abstracts) → Stage 2 Step-4 RoB/`effect_numbers` extraction **only** on accepted `direct_support` / `direct_contradiction` records |
| **P6 (Eval)** | Unmeasured reserve model & real-pipeline reading recall | `MedGemma-2-26B-MoE` (`17.01 GB`) skipped on 15.6 GB T4; `MedGemma-2-E4B` not yet scored on Argon Pack 16 / Pack 25 | Requires `>=20 GB` VRAM (`2×T4` / `L4`) and Pack 16/25 harness | Benchmark `MedGemma-2-E4B` (zero-shot + post-QLoRA) on Argon Pack 16 & Pack 25 (zero PMID overlap) and optionally `MedGemma-2-26B-MoE` when `>=20 GB` GPU is available |
