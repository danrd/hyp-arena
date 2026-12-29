"""Offline v6.2 P1b paired checks. Run with python -m scripts.validation.participant_grid --out FILE."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import subprocess
from unittest.mock import patch

from hyparena import prespec
from hyparena.card.models import ClaimVerification
from hyparena.scoring import rules_v5
from hyparena.tools import compounds
from scripts.validation import independence_grid as pilot

SPEC = Path("specs/scoring/v62-participants-2026-12-29.yaml")


def fixtures(spec):
    records, plan = {}, {}
    for i, (name, data) in enumerate(spec["records"].items()):
        sign, n, trial, obs, blocks, priority, pool, design = data
        rec = pilot.pair("support" if sign == "plus" else "null", n, "copy")[0]
        rid = f"PMID:{96000001+i}"
        rec.update(record_id=rid, cohort_or_trial_id=f"NCT{trial:08d}", design=design)
        if design == "meta_analysis":
            rec["quote"] = rec["quote"].replace("rct", "meta-analysis")
        records[name] = rec
        plan[rid] = dict(source_ref=f"fixture/{name}", observation=obs, blocks=blocks, priority=priority, pool=pool)
    return records, plan


def verification(names, records):
    plus, minus = [], []
    for name in names:
        r = records[name]
        (plus if r["relation_to_claim"] == "direct_support" else minus).append(r)
    return ClaimVerification(id="c1", evidence=plus, counterevidence=minus)


def measure(card, cv, policy, plan, scenario="main"):
    opts = {}
    if policy == "participants":
        opts["participant_plan"] = plan
        if scenario == "separate_unknown":
            opts["separate_unknown"] = True
        elif scenario.startswith("choose:"):
            opts["choice"] = ("c1", scenario.split(":", 1)[1])
        elif scenario != "main":
            raise ValueError(scenario)
    result = rules_v5.evaluate(card, [cv], policy_id=policy, **opts)
    out = dict(F=result.links["c1"][3], A=result.links["c1"][4], gate=result.gate,
               coverage=result.coverage, balance=result.chain_state, scope=result.scope)
    if policy == "participants":
        out["selected"] = sorted(d["target"] for d in result.participant_trace if d["reason"] == "selected")
        out["reasons"] = sorted(d["reason"] for d in result.participant_trace)
    return out


def check(row, retained, gate, spec, singleton):
    errors = []
    tol = spec["acceptance"]["absolute_weight_tolerance"]
    for key in ("F", "A"):
        if abs(row[key] - sum(singleton[k][key] for k in retained)) > tol:
            errors.append(key)
    expected = sorted(spec["records"][k][3] for k in retained)
    if "selected" in row and row["selected"] != expected:
        errors.append("observations")
    if row["gate"] != gate:
        errors.append("gate")
    if row["coverage"] != int(bool(retained)):
        errors.append("coverage")
    return errors


def run(spec):
    records, plan = fixtures(spec)
    card = pilot.eg.make_base_card()
    cases = spec["cases"]
    rules = spec["acceptance"]
    if len(cases) != rules["n_cases"] or rules["n_orders"] != 2:
        raise ValueError("Incomplete manifest")
    inputs = json.dumps([card.model_dump(), records, plan, cases], sort_keys=True).encode()
    report = {}
    with patch.object(compounds, "lookup", return_value=None):
        def score(names, policy, scenario="main"):
            cv = verification(names, records)
            before = cv.model_dump()
            out = measure(card, cv, policy, plan, scenario)
            if cv.model_dump() != before:
                raise ValueError("Input mutated")
            return out

        singleton = {name: score([name], "identity_only") for name in records}
        for name, row in singleton.items():
            pos = spec["records"][name][0] == "plus"
            if row["F" if pos else "A"] <= 0 or row["A" if pos else "F"] != 0:
                raise ValueError(f"Inactive singleton {name}")
        for case, (names, retained, gate, *scenarios) in cases.items():
            rows = {}
            for order, seq in (("forward", names), ("reverse", names[::-1])):
                base = score(seq, "identity_only")
                old_errors = check(base, retained, gate, spec, singleton)
                outputs, errors = {}, []
                for scenario, keep, decision in [("main", retained, gate), *scenarios]:
                    actual = score(seq, "participants", scenario)
                    outputs[scenario] = actual
                    errors.extend(f"{scenario}.{e}" for e in check(actual, keep, decision, spec, singleton))
                if order == "reverse" and outputs != rows["forward"]["candidate"]:
                    errors.append("order")
                rows[order] = dict(baseline=base, baseline_deltas=old_errors, candidate=outputs, failures=errors)
            report[case] = rows
    if json.dumps([card.model_dump(), records, plan, cases], sort_keys=True).encode() != inputs:
        raise ValueError("Fixture or plan mutated")
    return dict(input_sha256=hashlib.sha256(inputs).hexdigest(), cases=report,
                failed_cases=sum(any(r["failures"] for r in rows.values()) for rows in report.values()),
                baseline_differences=sum(any(r["baseline_deltas"] for r in rows.values()) for rows in report.values()))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    stamp = prespec.begin(SPEC, {"stage": "scoring"})
    spec = prespec.load(SPEC)
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    report = run(spec)
    report["meta"] = dict(spec=stamp, code_commit=commit, policy_id=spec["candidate"],
                          emitted_version=spec["method_version"], ranking=False)
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{report['failed_cases']} failed cases / {len(report['cases'])}, "
          f"{report['baseline_differences']} differences from P1a on main controls")
    return int(report["failed_cases"] > spec["acceptance"]["allowed_failures"])


if __name__ == "__main__":
    raise SystemExit(main())
