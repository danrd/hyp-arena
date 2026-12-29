"""Partial T15. Replay one frozen snapshot while varying only D6 traversal."""
from __future__ import annotations

import argparse
from copy import deepcopy
import hashlib
from itertools import chain
import json
from pathlib import Path
import subprocess
from unittest.mock import patch

from hyparena import prespec
from hyparena.card.models import ClaimVerification
from hyparena.scoring import rules_v4, rules_v5
from hyparena.tools import compounds
from scripts.validation import independence_grid as pilot

SPEC = Path("specs/scoring/v62-routes-2026-12-29.yaml")
ORDERS = {
    "original": (False,), "replay": (False,), "reverse": (True,),
    "twice": (False, False), "reverse_then_forward": (True, False),
    "forward_then_reverse": (False, True),
}


def fixture(background, target):
    card = pilot.eg.make_base_card()
    outcome = card.claims[0]
    _, (first, second) = pilot.pair("null", 80, "independent")
    targets = {
        "empty": [], "same": [first], "independent": [second],
        "second_report": [dict(second, cohort_or_trial_id=pilot.TRIAL)],
        "third": [dict(second, record_id="PMID:95000003", lab_or_cohort="PMID:95000003",
                       cohort_or_trial_id="NCT00000003")],
    }
    cvs = [ClaimVerification(id=outcome.id, counterevidence=targets[target],
                             search_state="searched_empty" if target == "empty" else "searched_with_records")]
    for index, name in enumerate(background, 1):
        bg = outcome.model_copy(deep=True, update=dict(
            id=f"b{index}", role="premise", link=None, part="premise", primary=False,
            chain_role="background", chain_roles=["background"],
        ))
        card.claims.append(bg)
        design = {"rct": "rct", "meta": "meta_analysis", "mouse": "rct"}[name[:-1]]
        row = dict({"1": first, "2": second}[name[-1]], relation_to_claim="direct_support", design=design)
        if name.startswith("mouse"):
            row["species"] = "mouse"
        cvs.append(ClaimVerification(id=bg.id, evidence=[row]))
    return card, cvs


def evaluate(card, cvs, order, policy="v62a"):
    route = rules_v4._route_background_null_trials_to_outcome

    def traverse(prepared, rows, **kwargs):
        # Keep the caller's verifications and the original source paths in place.
        # Each pass sees previously inserted routes, exactly as a retry would.
        return list(chain.from_iterable(
            route(prepared, rows[::-1] if reverse else rows, **kwargs) for reverse in ORDERS[order]
        ))

    with patch.object(compounds, "lookup", return_value=None):
        if order in {"original", "replay"}:
            return rules_v5.evaluate(card, cvs, policy_id=policy).as_dict()
        with patch.object(rules_v4, "_route_background_null_trials_to_outcome", traverse):
            return rules_v5.evaluate(card, cvs, policy_id=policy).as_dict()


def check(result, target, expected):
    report = result["chain_summary"]["by_claim"]
    item = report["c1"]
    excluded = item["excluded_by_reason"]
    routed = result["routed_contradicting_alt_pmids"].get("background_null", [])
    rejected = [t for t in result["applicability_trace"] if t["side"] == "D6"]
    observed = [item["n_routed"], item["n_voting"], excluded.get("review_overlap", 0),
                excluded.get("same_group", 0), len(rejected)]
    return dict(
        expected=observed == expected,
        inserted=len(routed) == sum(row["n_routed"] for row in report.values()),
        accounting=all(row["n_input"] + row["n_routed"] == row["n_voting"] + sum(row["excluded_by_reason"].values())
                       for row in report.values()),
        admitted=item["n_applicable"] == item["n_input"] + item["n_routed"],
        search=(item["n_input"] == int(target != "empty") and item["n_found"] is None
                and item["search_state"] == ("empty" if target == "empty" else "with_records")),
    )


def fingerprint(result):
    return hashlib.sha256(json.dumps(result, sort_keys=True, allow_nan=False).encode()).hexdigest()


def run(spec):
    rules = spec["acceptance"]
    if (len(spec["cases"]) != rules["n"] or len({c[0] for c in spec["cases"]}) != rules["n"]
            or spec["runs"] != list(ORDERS) or len(ORDERS) != rules["runs"]):
        raise ValueError("Incomplete or repeated controls")
    cases, comparisons, failures = {}, {}, []
    for name, background, target, *expected in spec["cases"]:
        card, cvs = fixture(background, target)
        snapshot = deepcopy((card, cvs))
        original = None
        for order in spec["runs"]:
            result = evaluate(card, cvs, order)
            if original is None:
                original = result
            checks = check(result, target, expected)
            checks.update(unchanged=snapshot == (card, cvs), identical=result == original)
            case = f"{name}/{order}"
            cases[case] = dict(failed=[k for k, ok in checks.items() if not ok],
                               changed=[k for k in sorted(result.keys() | original.keys())
                                        if result.get(k) != original.get(k)])
            if not all(checks.values()):
                failures.append(case)
        # Compare baseline and candidate without dropping any score, gate or trace.
        # Record the only three fields allowed to change in the original run.
        comparable = deepcopy(original)
        item = comparable["chain_summary"]["by_claim"]["c1"]
        counters = {k: item.pop(k) for k in ("n_routed", "n_applicable", "excluded_by_reason")}
        comparisons[name] = dict(legacy=fingerprint(evaluate(card, cvs, "original", "legacy")),
                                 v62a_without_counters=fingerprint(comparable), counters=counters)
    return dict(cases=cases, failures=failures, comparisons=comparisons)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    stamp = prespec.begin(SPEC, {"stage": "scoring"})
    spec = prespec.load(SPEC)
    result = run(spec)
    result["meta"] = dict(spec=stamp, code_commit=subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True).strip())
    args.out.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(f"{len(result['cases'])} runs, {len(result['failures'])} failures")
    return int(len(result["failures"]) > spec["acceptance"]["errors"])


if __name__ == "__main__":
    raise SystemExit(main())
