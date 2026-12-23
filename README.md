# hyp-arena

A research prototype that evaluates, ranks, and improves biomedical hypotheses. Ageing and healthy lifespan were its first application.

[Knowledge graph progress and decisions](docs/plans/graph-log.md)

## How it works

1. **Build a hypothesis card.** Turn a registered trial, a written idea, or a generated hypothesis into a card with
   the population, intervention, expected outcome, and steps of the proposed mechanism.
2. **Collect and weigh evidence.** Search the literature available at the scoring cutoff for each part of the card.
   Record relevant findings with verbatim quotes. Weights reflect study design, sample size, effect, and how closely
   the study matches the claim.
3. **Assess the claim and its experiment.** Assess evidence support and novelty. For the proposed experiment, assess
   which competing explanations it can distinguish, how adequately it tests the claim, and how feasible it is.
4. **Rank and report.** Compare hypotheses under Evidence, Funding, and Frontier Research profiles. ASPID (Analysis
   and Synthesis of Indicators under Information Deficiency) aggregates indicators with partially specified weights.
   Here it is equivalent to SMAA (Stochastic Multicriteria Acceptability Analysis). Reports show the expected score,
   probability of placing among the top hypotheses, and opportunities for improvement.

## How it is validated

- **Stage benchmarks.** Card extraction, search, reading, evidence aggregation, novelty, competing explanations,
  ranking, and hypothesis improvement each have their own benchmark. Inputs, an independent reference, a metric,
  and a threshold are fixed before the run. A direct prompt to a general-purpose LLM serves as a baseline.
- **Order of work.** Improve one stage at a time, starting with the stages that downstream evaluation depends on.
- **Prospective test.** Freeze scores for ongoing trials before results become public, then compare them with the
  observed outcomes.

The rankings are research output, not medical advice.

Code is distributed under the [MIT licence](LICENSE).

## Documentation

### Method and workflow

- **Method v6.0 (built on v5).** The working configuration uses separate measures for informativeness, adequacy, feasibility, and 3-pillar hype momentum, plus strict biomedical normalization (`hyparena/normalization/`).
  [Configuration](configs/runs/v5-flash.yaml) · [v6.0 spec](specs/scoring/v60-method-revision-2026-12-17.yaml) · [Method evolution spec](docs/spec/method-evolution.md) · [Scoring rules](hyparena/scoring/rules_v5.py) · [Ranking profiles](configs/profiles/profiles_v5.yaml)
- **Novelty research.** The working configuration selects `v6_rel_pm`. The dated benchmark and offline v10 experiments track later candidates. [Novelty guide](docs/method/novelty.md) · [Dated benchmark](specs/novelty/novelty-dated-benchmark-2026-12-13.yaml)
- **Method guides.** Workflow, diagrams, stage-by-stage explanations, and version history.
  [Method index](docs/method/README.md) · [Workflow](docs/method/steps.md) · [Diagrams](docs/method/schemes/) · [Changelog](docs/method/changelog.md)
- **Consolidated manual.** Covers Method v6.0 rules, constants, worked examples, and how to read reports (with v3/v4 regression compatibility).
  [Manual](docs/method/manual.md) · [Normalization contract](docs/spec/normalization.md)
- **Project presentation.** Overview in Russian, dated 27 November 2026.
  [PDF](docs/presentation/hyp-arena-v5-2026-11-27.pdf) · [Slides and details](docs/presentation/README.md)

### Validation and benchmarks

- **Validation protocol.** Component checks, comparisons with other approaches, outcome-based validation, and
  comparison of hypothesis generation with a standalone LLM.
  [Testing overview](docs/validation/testing.md) · [Generation arena](docs/validation/generation-arena.md)
- **Benchmarks and decision rules.** Stage datasets, frozen test specifications, and the benchmark of registry hypotheses.
  [Stage benchmarks](docs/validation/benchmarks/README.md) · [Test specifications](specs/README.md) · [Registry benchmark](docs/validation/benchmark.md)

### Technical reference

| Topic | What it covers | Reference |
| --- | --- | --- |
| Hypothesis card | Card fields and shared relation vocabulary for the knowledge graph. | [Card specification](docs/spec/hypothesis-card-spec.md) |
| Ranking | ASPID/SMAA aggregation and preference constraints. | [Aggregation specification](docs/spec/aggregation-spec.md) |
| Data | Literature and registries, including PubMed, PMC, and ClinicalTrials.gov, plus DrugAge, ChEMBL, and ChEBI. | [Data sources](docs/spec/data-sources.md) |

DrugAge is maintained by HAGR and distributed under CC BY 3.0 (de Magalhães et al., 2024).

### Running and contributing

- **Run the system.** [Commands for tests, runs, and reports](docs/commands.md)
- **Find the implementation.** [Method code by stage](hyparena/README.md) · [Validation scripts](scripts/README.md) · [Diagram sources](scripts/docs/)
- **Track project work.** [Workstream specs (SSOT)](docs/spec/README.md) · [Project master dashboard](docs/plans/README.md) · [Graph log](docs/plans/graph-log.md) · [Backlog](docs/backlog.md) · [Archive](archive/README.md)

Quick start: `pip install -e . pytest && python -m pytest tests/`.
