"""Analysis type (superiority / non-inferiority / equivalence) of the registry analysis a ready-or-held point uses.

    python -m scripts.data.ctgov_selected_analysis --decisions decisions.jsonl.gz --analyses outcome_analyses.jsonl.gz \
        --out types.jsonl.gz

The funnel keeps the estimate (value, lower, upper) of the estimate_data step but not the analysis type. AACT
outcome_analyses has it (non_inferiority_type). A registry_analysis estimate is matched to the AACT analysis rows of
the same trial with the same value and the same two CI limits (rounded to 6 decimals). Every matching type is kept;
several different types (or none) are reported as such and decided by the status rule, nothing is guessed.
"""
from __future__ import annotations

import argparse
import gzip
import json

from scripts.data.ctgov_group_estimate import read_table


def r6(x):
    try:
        return round(float(x), 6)
    except (TypeError, ValueError):
        return None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--decisions", required=True)
    ap.add_argument("--analyses", required=True, help="AACT outcome_analyses as jsonl.gz (first row header)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    ev = {}
    with gzip.open(a.decisions, "rt", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            if d.get("decision") != "ready_for_model_acceptance":
                continue
            e = next((s.get("evidence") or {} for s in d.get("steps") or [] if s.get("step") == "estimate_data"), {})
            if e.get("pool") == "registry_analysis":
                ev[d["nct_id"]] = (r6(e.get("value")), {r6(e.get("lower")), r6(e.get("upper"))})
    types = {n: set() for n in ev}
    for row in read_table(a.analyses):
        n = row.get("nct_id")
        if n not in ev or row.get("_ambiguous"):
            continue
        v, ci = ev[n]
        if r6(row.get("param_value")) == v and {r6(row.get("ci_lower_limit")), r6(row.get("ci_upper_limit"))} == ci:
            types[n].add((row.get("non_inferiority_type") or "").upper())
    with gzip.open(a.out, "wt", encoding="utf-8") as f:
        for n in sorted(types):
            f.write(json.dumps({"nct_id": n, "types": sorted(types[n])}) + "\n")
    print(json.dumps({"registry_analysis_points": len(ev), "matched": sum(1 for t in types.values() if t)}))


if __name__ == "__main__":
    main()
