# Generation prompt v8 (`A8 / BS8`): universal general-science base + dictionary `task_spec`

Date: 2026-12-07
Status: implemented in `scripts/argon/generation_tasks.py` (`build_v8`, `render_task_spec`, `V8_ARMS`), wired in `scripts/evolution/generate_sol_pilot.py` (`v5-v8`, `v7-v8`) and `scripts/evolution/generate_api.py`; **2026-12-08 Sol pilot completed (negative result on feasibility/readiness — do not promote unchanged)**.

## Pilot result (`longevity-kg/reviews/generation-2026-12-08-v5-vs-v8-sol/`, 2026-12-08)

On 20 bioelectricity/ageing hypotheses (`A5, BS5, A8, BS8`, `T = 2026-11-27`, Method v5.2 at `15dafce`, two blind Codex judges on all 190 pairs):
- **Method v5.2:** `v5` got `10/10` `direct_rigorous` vs `v8` `2/10` (`8/10` `v8` hit `readiness_zero`); mean ASPID `v5` vs `v8`: `Evidence 0.488 vs 0.308`, `Funding 0.492 vs 0.326`, `Frontier 0.451 vs 0.335`. `A5` led all 4 arms (`Frontier 0.502`, `N = 0.430`, `5/5 direct_rigorous`).
- **Blind judges (100 cross-version pairs):** `v5` beat `v8` on `testability` (`67–7`, `BS5 vs BS8 19–0`), `grounding` (`57–12`), and `benefit` (`30–13`); `v8` won only on `novelty` (`40–7`, concentrated in `BS8 vs BS5 14–0`; `A5 vs A8` was nearly tied `3–5`, 17 ties).
- **Root causes:** (1) explicitly inviting unvalidated new tools/methods led `v8` to embed unbuilt controllers or ex vivo prerequisites inside 8/10 in vivo clinical tests; (2) dropping explicit pre-`T` literature verification reduced web searches (`6–7` vs `10/10`) and halved `chain_state` (`0.032 vs 0.069`).
- **Method v5.2 alignment on this fresh unseen pool:** `novelty_score vs Judge novelty` `ρ = +0.650` (`τ = +0.461`), `feasibility vs Judge testability` `ρ = +0.705`, `chain_state vs Judge grounding` `ρ = +0.551`. One edge case (`H05`, `NCT05660538` posted results without PMID) fixed in `novelty_v52.py`.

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
