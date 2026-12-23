# Generation prompt v9 (`A9 / BS9`): general-science base + `experiment_context` + method-explicit `BS9` card

Date: 2026-12-10 (initial draft 2026-12-08)
Status: implemented in `scripts/evolution/generation_tasks.py` (`build_v9`, `V9_ARMS`, `V9_AGEING_BIOELECTRIC_SPEC`, `_V9_GUIDANCE`, `_V9_BS`, `_CARD_V9`, `_v9_card_problem`; backward-compatibility alias preserved at `scripts/argon/generation_tasks.py`), wired in `scripts/evolution/generate_sol_pilot.py` (`v5-v9`, `v8-v9`, `--web-search`) and `scripts/evolution/generate_api.py`; pilot run pending.

## Rationale (from the 2026-12-08 Sol `v5 vs v8` and 2026-12-06 `v5 vs v7` pilots)

In the blinded 20-hypothesis Sol pilot (`longevity-kg/reviews/generation/generation-2026-12-08-v5-vs-v8-sol/ANALYSIS.md`), `v8` lost to `v5` on both Method v5.2 (`direct_rigorous` 2/10 vs 10/10; `Evidence` 0.308 vs 0.488; `Frontier` 0.335 vs 0.451) and blind judges (`testability` 7 vs 67; `grounding` 12 vs 57; `benefit` 13 vs 30), while winning on `novelty` (40 vs 7, concentrated in `BS8 vs BS5` 14–0). Moreover, `BS8` trailed `A8` on grounding, benefit, testability, and all three ASPID profiles because its instructions largely restated `A8` while its `prerequisite_tool_or_step_check` field invited unbuilt dependencies.

The goal of `v9` is **not** to overfit to `v5` (which is partially tailored to biomedical / Method-v5 conventions), but to stay strictly domain-agnostic while closing the real scientific weaknesses seen across both Method v5.2 and blind judges:

## Key changes in v9

1. **Moved `generation_tasks.py` to `scripts/evolution/generation_tasks.py`** (next to `generate_api.py`, `generate_sol_pilot.py`, and `generation_compare.py`), keeping a `sys.modules` alias shim at `scripts/argon/generation_tasks.py` so existing references and tests stay intact.
2. **Optional `experiment_context` key in `task_spec`:**
   - Captures setting-specific operational expectations (e.g., in `V9_AGEING_BIOELECTRIC_SPEC`: *"critical interventions, devices, and assays must already be available and qualified for the stated human setting by the cutoff date"*) while leaving the base prompt 100% universal for exploratory physical, computational, or preclinical domains where `experiment_context` is omitted.
3. **Refined general-science base (`A9`, `_V9_GUIDANCE`):**
   - **Coherent support chain (no numeric quota):** isolate the untested claim on a coherent chain of support rather than burying it inside a stack of simultaneous unverified assumptions whose failure cannot be localized.
   - **Outcome-to-stakes alignment:** match primary outcome and observation horizon directly to the claimed significance (or narrow the claim honestly for intermediate/short-term readouts).
   - **Concrete operational parameters & non-duplicative tool scope:** specify magnitude/regime, horizon, and primary comparison criterion suited to the chosen system by `{T}`; if a new tool is unproven, make qualifying it the explicit scope rather than assuming it works inside a larger study.
   - **Differential fork against the strongest competing explanation:** specify a concrete data pattern where the main and competing hypotheses make distinct predictions (not merely effect vs. no effect).
   - **Gentle tool-agnostic source verification:** when external search or literature access is available, actively verify key premises, closest prior studies, and known operational limits up to `{T}` before finalizing.
4. **Method-explicit `BS9` (`_V9_BS` & `_CARD_V9`):**
   - Instead of repeating generic science advice from `A9`, `BS9` explains the structured review method concretely to an outside scientist in four explicit components:
     - `claims` with both `role` (`premise | mechanism | outcome`) and `importance` (`supporting | critical`), paired with `new_contribution` (`known_baseline` + `claim_ids`);
     - `alternatives`: dedicated list of empirically plausible competing explanations up to `{T}` (`explanation`, `empirical_basis`, `how_test_discriminates`);
     - `decisive_test`: concrete adequacy, operational parameters, controls, key-step/specificity check, and null interpretation;
     - `feasibility_and_safety`: explicit `resources_and_scale`, `operational_readiness_by_T`, and `risks_and_safeguards` — with a guard against retreating to a trivial or already-settled repeat when fixing weak spots.

## Planned validation (`v5-v9` Sol pilot)

- Compare `A9 / BS9` (`V9_AGEING_BIOELECTRIC_SPEC`) against `A5 / BS5` under identical cutoff `T` and matched `--web-search` (`max_tool_calls=10`), evaluated with Method v5.2 (including registry-results precedent support) + two blind judges.
- Target: preserve full domain-agnosticism, eliminate the `8/10 readiness_zero` collapse, close most of the `grounding`/`testability`/`benefit` gap to `v5`, and verify whether the method-explicit `BS9` card improves over `A9` without `BS5`'s conservative novelty collapse.
