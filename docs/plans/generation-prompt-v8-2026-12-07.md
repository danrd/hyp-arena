# Generation prompt v8 (`A8 / BS8`): universal general-science base + dictionary `task_spec`

Date: 2026-12-07
Status: implemented in `scripts/argon/generation_tasks.py` (`build_v8`, `render_task_spec`, `V8_ARMS`), wired in `scripts/evolution/generate_sol_pilot.py` (`v5-v8`, `v7-v8`) and `scripts/evolution/generate_api.py`; pilot run pending.

## Rationale (from the 2026-12-06 Sol `v5 vs v7` pilot)

In the blinded 20-hypothesis Sol pilot (`longevity-kg/reviews/generation-2026-12-06-v5-vs-v7-sol/ANALYSIS.md`), `v7` raised novelty (`Judge novelty` 0.674 vs 0.326; `BS7` #1 on `Frontier` 0.627 and `I` 0.086) but lost to `v5` on `Evidence` (0.434 vs 0.506), `Funding` (0.498 vs 0.544), and `Judge sum4` (0.455 vs 0.545), primarily because `A7` drifted into narrow low-stakes physiological tests (`benefit` 0.216 vs 0.679) and unvalidated custom/ex-vivo designs (`testability` 0.347 vs 0.653; `direct_rigorous` 5/10 vs 9/10).

## Design decisions for v8

1. **Strict dictionary `task_spec` for all run-specific parameters:** `n` (hypothesis count), `cutoff`, `domain`, `topic`, `target_system`, `study_setting`, `exclusions`, `desired_stakes`, `batch_diversity`, and `extra_constraints` live strictly in a structured dict (`render_task_spec`). Empty keys are omitted; `batch_diversity` is omitted automatically when `n == 1`.
2. **Truly general-science base (not biomedicine-only, not tuned to Method v5.0):**
   - Drops biomedical/clinical assumptions from the base prompt (`organ`, `molecular target`, mandatory `randomization + blinding + sham`, `pathogens/venoms`) in favor of study-appropriate controls and bias safeguards across interventional, observational, physical, and computational sciences.
   - Replaces conservative `"well-established"` grounding bias with an explicit requirement to distinguish what is supported by `{T}` from the specific assumption or link put to the test.
   - Allows new-tool / new-method hypotheses by requiring explicit disclosure of what must be built or qualified first rather than banning unvalidated apparatus.
   - Remains tool- and search-agnostic (no forced PMID hunting or web search requirement in the base prompt).
3. **Structured card (`BS8`):** uses domain-neutral fields (`claim_scope`, `factor_or_intervention`, `unresolved_problem`, `scientific_or_practical_impact`, `claims`, `new_contribution`, `decisive_test`).
