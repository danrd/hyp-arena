# Generation prompt v9 (`A9 / BS9`): smoothed general-science base + dictionary `task_spec`

Date: 2026-12-08
Status: implemented in `scripts/argon/generation_tasks.py` (`build_v9`, `V9_ARMS`, `_V9_GUIDANCE`, `_V9_BS`, `_CARD_V9`), wired in `scripts/evolution/generate_sol_pilot.py` (`v5-v9`, `v8-v9`, `--web-search`) and `scripts/evolution/generate_api.py`; pilot run pending.

## Rationale (from the 2026-12-08 Sol `v5 vs v8` pilot)

In the blinded 20-hypothesis Sol pilot (`longevity-kg/reviews/generation-2026-12-08-v5-vs-v8-sol/ANALYSIS.md`), `v8` lost sharply to `v5` on both Method v5.2 (`direct_rigorous` 2/10 vs 10/10; `Evidence` 0.308 vs 0.488; `Frontier` 0.335 vs 0.451) and blind judges (`testability` 7 vs 67; `grounding` 12 vs 57; `benefit` 13 vs 30), while winning only on `novelty` (40 vs 7, driven by `BS8 vs BS5` 14–0).

Crucially, `v5` is partially adapted to biomedical/Method-v5 conventions; the goal of `v9` is **not** to overfit to `v5`, but to keep `v8`'s truly domain-agnostic general-science base and dictionary `task_spec` while smoothly fixing the two concrete failure modes that caused `v8` to underperform:

1. **Unvalidated tool/prerequisite embedding (8/10 `readiness_zero` in `v8`):** `v8` explicitly invited unvalidated tools/methods (*"if the test depends on a new or unvalidated tool, state clearly what must be built or qualified first"*), and `BS8` added a required card field `prerequisite_tool_or_step_check`. Sol followed this literally and embedded unbuilt controllers or unvalidated ex vivo prerequisites inside 8/10 in vivo human clinical tests—hurting both Method v5.2 feasibility and blind judge testability (`BS5 vs BS8` 19–0).
2. **Under-use of available search (`6–7` vs `10/10` calls; `chain_state` 0.032 vs 0.069):** `v8` said nothing about using available literature search to check premises and operational constraints before finalizing.

## Targeted changes in v9 (preserving full general-science universality)

1. **Smooth operational readiness without banning new-tool hypotheses (`_V9_GUIDANCE`):**
   - Base the decisive test on concrete, actionable means whose critical operations are already available or credibly demonstrable in the chosen system by `{T}`.
   - Do **not** embed an unbuilt/unvalidated tool, device, assay, or prerequisite protocol inside a larger downstream test: either use an already available operational analog, or narrow the hypothesis and test setting so that qualifying the new tool/step is itself the explicit primary test (where allowed by `task_spec`).
2. **Gentle, tool-agnostic literature verification (`_V9_GUIDANCE`):**
   - *"When external search or literature access is available, actively verify key premises, closest prior studies, and known operational limits up to `{T}` before finalizing, so the proposed step is grounded rather than speculative."*
   - Remains strictly free of PubMed/PMID or biomedical lock-in; works offline or with matched `--web-search` in `generate_sol_pilot.py`.
3. **Balanced `BS9` card (`_V9_BS` & `_CARD_V9`):**
   - Replaces the provocative `prerequisite_tool_or_step_check` field with neutral `operational_readiness_and_step_check`.
   - Explicitly instructs the model to fix operational gaps *without retreating to a trivial or already-settled repeat* (guarding against `BS5`'s novelty collapse while avoiding `BS8`'s unbuilt-tool trap).

## Planned validation (`v5-v9` Sol pilot)

- Compare `A9 / BS9` against `A5 / BS5` under identical cutoff `T`, `V8_AGEING_BIOELECTRIC_SPEC`, and matched `--web-search` (`max_tool_calls=10`) with Method v5.2 (including registry-results precedent support) + two blind judges.
- Target success criterion: `v9` remains fully domain-agnostic, eliminates the `8/10 readiness_zero` collapse (`direct_rigorous` close to `v5`), closes most of the `grounding`/`testability` gap to `v5`, and preserves `A5`-level or better novelty without `BS5`'s conservative `gap = 0` drift.
