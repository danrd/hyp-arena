"""Frozen offline test of source support for signed intervals and contrast wording."""
from __future__ import annotations

import argparse
from collections import Counter
from collections.abc import Iterable
from dataclasses import asdict
import json
from pathlib import Path
import subprocess

from hyparena import prespec
from hyparena.card.models import EvidenceRecord
from hyparena.reading.interval_audit import audit

SPEC = Path("specs/reading/v62-interval-audit-2026-12-29.yaml")


def fixture(quote, changes):
    source = changes.get("source", changes.get("prefix", "") + quote + changes.get("suffix", ""))
    if changes.get("repeat"):
        source += " " + source
    row = EvidenceRecord(source="synthetic", record_id="fixture", quote=quote,
                         quote_role=changes.get("role", "finding"), n_total=changes.get("n"),
                         actual_contrast=changes.get("contrast", "A vs B"),
                         effect_numbers=changes.get("numbers", {}))
    return row, source


def run(spec):
    cases = {}
    failures = []
    for name, quote, changes, status, contrast, expected in spec["cases"]:
        if name in cases:
            raise ValueError(f"Duplicate control: {name}")
        row, source = fixture(quote, changes)
        before = row.model_dump()
        result = audit(row, source)
        cases[name] = asdict(result)
        actual = None
        checks = [row.model_dump() == before, result.ci_status == status, result.contrast_status == contrast]
        if result.quote_span:
            checks.append(source[slice(*result.quote_span)] == row.quote)
        if result.contrast_span:
            checks.append(source[slice(*result.contrast_span)] == row.actual_contrast)
        if value := result.interval:
            actual = [value.estimate, value.lower, value.upper]
            offsets = [value.estimate_span, value.lower_span, value.upper_span]
            checks.append(actual == [source[slice(*loc)].replace("−", "-") for loc in offsets])
        if actual != expected or not all(checks):
            failures.append(name)
    if len(cases) != spec["acceptance"]["n"]:
        raise ValueError("Incomplete manifest")
    return dict(cases=cases, failures=failures)


def summarize(rows: Iterable[tuple[EvidenceRecord, str | None]]) -> dict:
    """Aggregate already guarded evidence/counterevidence, one count per row.

    The comparison quote is a secondary diagnostic. Count an exact, unique
    fragment of the finding only, using all rows as denominator in each pool.
    No correctness threshold, fallback to it, or change to the original checks.
    """
    fields = ("quote_status", "contrast_status", "ci_status", "n_only", "comparison",
              "comparison_quote_status")
    counts = {field: Counter() for field in fields}
    total = 0
    for row, source in rows:
        result = audit(row, source)
        total += 1
        for field in fields:
            counts[field][getattr(result, field)] += 1
    return {"rows": total, **{key: dict(values) for key, values in counts.items()}}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    stamp = prespec.begin(SPEC, {"stage": "reading"})
    spec = prespec.load(SPEC)
    result = run(spec)
    result["meta"] = dict(spec=stamp, code_commit=subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True).strip())
    args.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(f"{len(result['cases'])} checks, failures: {result['failures']}")
    return int(len(result["failures"]) > spec["acceptance"]["errors"])


if __name__ == "__main__":
    raise SystemExit(main())
