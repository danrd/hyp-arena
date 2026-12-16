# Archive

Historical methods, experiments, and notes. The package ships code from `hyparena/`, and the default pytest run starts in
`tests/`. The active suite includes checks against selected historical reference data.

| Folder | What is in it |
|---|---|
| [`docs/`](docs/README.md) | Documents of method v2 and earlier v3 rules, drafts of specifications, notes on Bio Arena and Co-Scientist |
| [`handoffs/`](handoffs/) | Hand-offs between sessions (2026-10-29 … 2026-11-15): the chain of decisions |
| [`code/`](code/README.md) | Code v3 does not use: the v2 demonstration page and tournament simulation, v2 checks and metrics with their tests |
| [`experiments/`](experiments/) | Argon Pack 29 and 30, the November novelty-cap replay, and tests for the October exploratory ITP snapshots |
| [`data/itp2010/`](data/itp2010/) | Two exploratory ITP-2010 snapshots from October 2026 |
| [`data/demo/`](data/demo/) | Example inputs and runs of the demonstration page |
| [`tasks/`](tasks/) | Task texts for other coding agents (Jules): the LLM catalogue and parts B and C of the knowledge-graph extraction set |

See the [method index](../docs/method/README.md) for the current method. Checks are in [`specs/`](../specs/README.md), their
calculations in [`scripts/`](../scripts/README.md). Task texts for the outside reader (Argon) and its answers are only in the
private `longevity-kg` (`reviews/argon-<date>/`).

## Superseded documentation

- [November stage benchmark register](docs/stage-benchmarks-november-2026.md) and [registry benchmark v2/v2.1](docs/registry-benchmark-v2.md) preserve the earlier datasets, rules and results.
- Completed investigations through 1 December are in [archived documents](docs/README.md). Current entry points are the [stage benchmark register](../docs/validation/benchmarks/README.md) and [project plans](../docs/plans/README.md).

## Replay checks

From the repository root, run the archived experiment tests explicitly.

```sh
python -m pytest archive/experiments/
```

The [review benchmark](../specs/whole-system/review-gold-2026-11-17.yaml) records the Pack 29 and 30 commands. The
[novelty-cap specification](../specs/scoring/sample-size-and-novelty-cap-2026-11-19.yaml) records the offline replay command.
