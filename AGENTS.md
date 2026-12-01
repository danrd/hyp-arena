# Project context for agents

Start with [README.md](README.md). This repository is the source of truth for the method, code, current specifications and validation protocols; do not rely on an external knowledge-base snapshot as a second manual.

- Current method and rationale: [manual](docs/method/manual.md), [stage manuals](docs/method/README.md), [version history](docs/method/changelog.md) and the version-specific changelogs. Read the relevant stage before editing.
- Schema, data sources and aggregation: [docs/spec/](docs/spec/). Earlier v2 specifications retain useful format details but do not override the current method or implementation.
- Validation: [docs/validation/](docs/validation/testing.md), [specs/](specs/README.md), and [stage benchmarks](docs/validation/benchmarks/README.md). Freeze inputs, metric, comparison and decision rule before evaluating; distinguish a planned test, a completed run, and an independently verified result. Record negative results and limitations as well as positive ones. Keep tuning data separate from holdout data; enforce time cutoffs and check model-memory leakage separately.
- Work in progress: [docs/plans/](docs/plans/) and [deferred work](docs/backlog.md). Record new decisions, rationale, rejected alternatives and their evidence in the relevant spec or changelog; update the current manual only when a rule actually changes. Do not create a parallel running manual.
- Generation and judging: [generation validation](docs/validation/generation-arena.md) and the explicitly versioned prompts in [docs/method/](docs/method/README.md) and [docs/plans/](docs/plans/). Judge preference is not an experimental outcome.
- Experimental artifacts, third-party hypothesis texts, restricted or publisher-owned texts and detailed private research records belong in the private companion repository, longevity-kg. Never publish them here without an explicit rights and privacy check. If the private repo is inaccessible, state that limitation; do not infer results.
- Historical notes in [archive/](archive/) are evidence of past decisions, not current instructions. Keep literature commentary and unrelated research ideas outside the operational documentation unless adopted into a named project task.

When changing behavior, keep implementation, tests, applicable spec, and the current documentation in agreement. Run relevant tests and report what was actually checked. Never start paid model runs merely to update documentation.
