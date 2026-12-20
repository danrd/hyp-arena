# Commands

The command-level reference moved out of the README. Tests: `pip install -e . pytest && python -m pytest tests/`. Runs that
call models need `ALLOW_PAID=1` and an API key (see [`configs/`](../configs/); [`configs/runs/v2-direct.yaml`](../configs/runs/v2-direct.yaml)
skips families whose key is not set; the aggregators CometAPI and OpenRouter are supported).

## Method v6.0 (v5 config) and December validation

The working method is selected by [`configs/runs/v5-flash.yaml`](../configs/runs/v5-flash.yaml) (active scorer `hyparena/scoring/rules_v5.py`, `method_version: "v6.0"`, spec [`specs/scoring/v60-method-revision-2026-12-17.yaml`](../specs/scoring/v60-method-revision-2026-12-17.yaml)). See the [method index](method/README.md) for its scoring and versioned components. The stage validation commands and artifact locations are indexed in the [benchmark register](validation/benchmarks/README.md). Inspect available commands with `python -m scripts.validation.validation_suite --help`.

For the biomedical CT.gov expansion, use the [ledger specification](../specs/data/ctgov-ledger-2026-12-12.yaml) and inspect `python -m scripts.data.ctgov_ledger --help` and `python -m scripts.data.ctgov_plan_gate --help`.

## Frozen registry benchmarks v2 and v2.1

Frozen revision: [`benchmark-v2.1.yaml`](../specs/data/benchmark-v2.1.yaml). The [benchmark protocol](validation/benchmark.md) also describes the original v2 dataset. Texts are private
(`$KG_DIR/hypotheses/sources`); the public repository holds ids, labels, dates and flags only.

- Unit list: `python -m scripts.whole_system.benchmark_v1` (writes `data/benchmark/v2.1_units.json` and prints its sha256)
- Codex run planning: `python -m scripts.whole_system.codex_benchmark plan --model MODEL`. Use `--benchmark v2` for the original 237-trial run.
- Hypothesis texts from registry fields: `python -m scripts.whole_system.benchmark_run texts`
- Registry header fields and the formal baseline: `python -m scripts.whole_system.benchmark_run features`, then `... baseline`
- Dry run with the fake LLM (calls and input tokens per role): `python -m scripts.whole_system.benchmark_run dry`
- Pilot on trials outside the benchmark (paid): `ALLOW_PAID=1 python -m scripts.whole_system.benchmark_run pilot`
- Registry labelling, per source: `scripts/data/ctgov_outcomes.py`, `isrctn_outcomes.py`, `drks_outcomes.py`, `ntr_outcomes.py`,
  `umin_outcomes.py`, `anzctr_outcomes.py` (paid steps behind `ALLOW_PAID=1`); flags and recomputed tests: `scripts/data/ctgov_flags.py`,
  `scripts/data/ctgov_recompute.py`

## Historical calibration and method v3

- Calibration on trials outside the benchmark, in steps: `scripts/whole_system/calibration.py` (pick, units, run, score, score-v3; usage in its docstring)
- Retrieval evaluation (gold from CT.gov background references and DrugAge): `scripts/search/retrieval_eval.py`
- Method v3: `configs/runs/v3-flash.yaml` (`method: v3`), with normalize_card/v10 `configs/runs/v3-flash-n10.yaml`; rules in
  `hyparena/scoring/rules_v3.py` (variants v3, v3.1), `rules_v32.py` (v3.2, applied to saved records), levels in `v3_levels.py`;
  ASPID over the axes `hyparena/scoring/aspid_v3.py` with `configs/profiles/profiles_v3.yaml`
- Rule variants on saved records (no calls): `python -m scripts.whole_system.calibration compare-v32 --steps 4,5`; scores by v3 / v3.1:
  `score-v3 --steps ... --variant v3.1`, sensitivity `--no-stance-as-support`
- Fresh sample (outcomes labelled by hand-run Argon from our tasks, checked by code and Claude): `scripts/data/fresh_outcomes.py`
  (task, check, expand, expand_registries, units)
- Prospective pool: `python -m scripts.whole_system.prospective pool | pick --n 60 | run | estimand | score | freeze` (paid steps behind
  `ALLOW_PAID=1`; scores frozen with a SHA-256 in `specs/prospective-<date>.yaml`); `score` writes method v3.4 to `scores_<n>_v34.json`
- Method v3.4 check (free; P v3.4 vs v3.3, admission rule for novelty, leverage, density): `python -m scripts.common.v34_check`
- Error analysis (free): `python -m scripts.scoring.error_analysis [--v33]`; ablation: `python -m scripts.common.ablation`; ceiling of the label: `python -m scripts.common.ceiling`
- Evolution: `python -m hyparena.evolution.evolve_v3 --top 10 --profile evidence --dry` (choice, free); `--mode tune` (доработка) or `--mode free --writer FAMILY` (свободная эволюция), paid behind `ALLOW_PAID=1`
- Analysis report of a hypothesis (by code, no calls): `python -m hyparena.reports.analyze RUN.json [--unit ID]`; reports on private
  hypotheses go to `$KG_DIR/hypotheses/sources/analysis/`
- Indicator checks (four conditions, criteria in `specs/`): extraction gold `scripts/reading/extraction_gold_v3.py`, normaliser
  `scripts/card/normalizer_v8_check.py`, OHF ideas `scripts/scoring/ohf_probe.py`, estimands `python -m scripts.scoring.estimand_check run | score`,
  trend and genetic support `python -m scripts.scoring.trend_genetics_check`

## Historical backtests (ITP, CITP)

- ITP pool as of a date, hidden labels: `python -m hyparena.whole_system.backtest build-itp --as-of 2010-12-31`, then
  `python -m hyparena.coscientist.live run --import-file data/backtest/itp_2010-12-31.json --as-of 2010-12-31 --out runs/r.json`
  (add `--mode coscientist` for the baseline), then `python -m hyparena.whole_system.backtest evaluate --labels data/backtest/itp_2010-12-31_labels.json --result runs/r.json`.
  The pool is derived from DrugAge (HAGR, CC BY 3.0; cite de Magalhães et al. 2024) and PubMed dates.
- Method v2 on a pool: `python -m hyparena.whole_system.backtest v2 --pool ... --out runs/x.json`
- Post-2022 ITP and CITP outcomes from the batch papers: `python -m hyparena.whole_system.outcomes build --as-of T`; metrics:
  `python -m hyparena.whole_system.outcomes metrics --labels ... --v2 runs/x.json`; model eligibility by cutoff: `python -m hyparena.whole_system.outcomes models --as-of T`
- Clean pool without an LLM verifier: `scripts/whole_system/clean_backtest.py` (usage in its docstring)

## Other tests and tools

- Negative-sampling test: `python -m hyparena.whole_system.negatives` ([`negative-sampling.md`](../archive/docs/negative-sampling.md))
- Retraction check: `python -m hyparena.tools.retractions download` (Retraction Watch CSV, ~67 MB, kept out of git)
- Graph skeleton with a fake LLM (no real calls): `python -m hyparena.coscientist.demo`
- Live runs on real models (free OpenRouter models by default): `python -m hyparena.coscientist.live smoke` and `python -m hyparena.coscientist.live run`
  (`--checkpoint runs/state.sqlite` makes a run resumable with `--resume --thread <id>`; `--criteria`, `--card`,
  `--search europepmc|none`, `--as-of YYYY-MM-DD`). Models: [`configs/runs/models.yaml`](../configs/runs/models.yaml); cheap paid models for
  small tests: [`configs/runs/paid-test.yaml`](../configs/runs/paid-test.yaml).
- Example data (private): `longevity-kg/external/chatgpt_hypotheses.json`, 27 hypotheses in Russian parsed from a ChatGPT
  dialogue with `scripts/data/parse_chatgpt_hypotheses.py`; load them into a run with `--import-file`.
