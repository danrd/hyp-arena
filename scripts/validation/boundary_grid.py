"""Frozen synthetic checks for explicit intervals, admission and D6. No model calls."""
from __future__ import annotations

import argparse
from dataclasses import asdict
from itertools import product
import json
from pathlib import Path
import subprocess
from unittest.mock import patch

from hyparena import prespec
from hyparena.card.models import ClaimVerification
from hyparena.scoring import rules_v5
from hyparena.tools import compounds
from scripts.validation import independence_grid as pilot

SPEC = Path("specs/scoring/v62-boundaries-2026-12-29.yaml")


def gate_case(name, policy, *, actual_contrast=""):
    minus = pilot.pair("null", 160, "copy")[0]
    minus["actual_contrast"] = actual_contrast
    positives = []
    if name in {"direct_plus_blocks", "related_plus"}:
        plus = pilot.pair("support", 160, "independent")[1][1]
        if name == "related_plus":
            plus.update(relation_to_claim="related",
                        qualifiers_match=dict(intervention_match="same_class", species="yes", comparator="yes"))
        positives.append(plus)
    elif name in {"unknown", "unknown_with_id"}:
        minus.update(comparison="unknown", reports_trial=pilot.TRIAL if name == "unknown_with_id" else "")
    elif name == "missing_relation":
        minus["relation_to_claim"] = None
    elif name == "direct_minus_no_id":
        minus["cohort_or_trial_id"] = ""
    elif name != "direct_minus":
        raise ValueError(f"Unknown control: {name}")
    cv = ClaimVerification(id="c1", counterevidence=[minus], evidence=positives)
    result = rules_v5.evaluate(pilot.eg.make_base_card(), [cv], policy_id=policy)
    f, a = result.links["c1"][3:]
    return dict(gate=result.gate, F=f, A=a)


def route_case(measures, source, reverse_card=False, reverse_cvs=False, policy="v62a"):
    card = pilot.eg.make_base_card()
    c1 = card.claims[0]
    c1.qualifiers["measure"] = measures[0]
    c2 = c1.model_copy(deep=True, update=dict(id="c2", primary=False))
    c2.qualifiers["measure"] = measures[1]
    bg = c1.model_copy(update=dict(id="b1", role="premise", link=None, part="premise", primary=False,
                                  chain_role="background", chain_roles=["background"]))
    card.claims = [bg, c2, c1] if reverse_card else [bg, c1, c2]
    prior = dict(pilot.pair("null", 80, "copy")[0], relation_to_claim="direct_support",
                 outcome_measure=source, quote=f"{pilot.eg.DRUG} had no effect on {source or 'the outcome'} versus placebo.")
    cvs = [ClaimVerification(id="b1", evidence=[prior]), ClaimVerification(id="c1"), ClaimVerification(id="c2")]
    if reverse_cvs:
        cvs.reverse()
    result = rules_v5.evaluate(card, cvs, policy_id=policy)
    targets = [cid for cid in ("c1", "c2") if result.links[cid][4] > 0]
    decisions = [e["reason"] for e in getattr(result, "applicability_trace", []) if e["side"] == "D6"]
    return dict(targets=targets, decisions=decisions, A=[result.links[cid][4] for cid in targets],
                routed=len(result.routed_contradicting_alt_pmids.get("background_null", [])))


def run(spec):
    from hyparena.scoring.interval_claim import assess_interval

    cases, failures = {}, []
    rules = spec["acceptance"]
    for family in ("intervals", "gates", "routing"):
        ids = [row[0] for row in spec[family]]
        if len(set(ids)) != len(ids) or len(ids) != rules[family]:
            raise ValueError(f"Incomplete or repeated {family} controls")
    for name, scale, op, t, low, high, orientation, expected in spec["intervals"]:
        item = assess_interval(low, high, operator=op, target=t, scale=scale, orientation=orientation)
        cases["intervals/" + name] = asdict(item)
        if item.sign != expected or item.reason not in {"supports", "excludes", "inconclusive", "direction_only"}:
            failures.append("intervals/" + name)
    with patch.object(compounds, "lookup", return_value=None):
        for name, legacy, candidate in spec["gates"]:
            outcomes = {policy: gate_case(name, policy) for policy in ("legacy", "v62a")}
            cases["gates/" + name] = outcomes
            if outcomes["legacy"]["gate"] != legacy:
                failures.append("gates/" + name + "/legacy")
            if (outcomes["v62a"]["gate"] != candidate
                    or (name == "related_plus" and outcomes["v62a"]["F"] <= 0)):
                failures.append("gates/" + name + "/v62a")
        for name, first, second, source, expected in spec["routing"]:
            orders = [route_case((first, second), source, *order) for order in product((False, True), repeat=2)]
            if len(orders) != rules["orders"]:
                raise ValueError("Incomplete order grid")
            cases["routing/" + name] = orders
            for index, row in enumerate(orders):
                if expected == "ambiguous_target":
                    ok = not row["targets"] and row["routed"] == 0 and row["decisions"] == [expected]
                else:
                    ok = row["targets"] == [expected] and row["routed"] == 1 and row["A"] == [0.216]
                if not ok or row != orders[0]:
                    failures.append(f"routing/{name}/{index}")
        # Exploratory follow-up, separate from the frozen expectation for an empty field.
        contrast = {p: gate_case("unknown_with_id", p, actual_contrast="active vs control")
                    for p in ("legacy", "v62a")}
    return dict(cases=cases, failures=failures, exploratory_with_contrast=contrast)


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
    print(f"{len(result['cases'])} cases, failures: {result['failures']}")
    return int(len(result["failures"]) > spec["acceptance"]["errors"])


if __name__ == "__main__":
    raise SystemExit(main())
