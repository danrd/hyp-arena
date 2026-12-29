"""Offline paired identity pilot. Run from repository root with a committed spec.

python -m scripts.validation.independence_grid --out run.json
Exit 1 denotes observed invariant violations. Pass --policy identity_only to exercise the opt-in P1a scorer.
"""
from __future__ import annotations

import argparse
import hashlib
import itertools
import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from hyparena import prespec
from hyparena.card.models import ClaimVerification
from hyparena.scoring import rules_v5
from hyparena.tools import compounds
from scripts.validation import evidence_grid as eg

SPEC = Path("specs/scoring/v62-evidence-2026-12-29.yaml")
TRIAL = "NCT00000001"  # synthetic identifier only, never looked up
FIELDS = ("F", "A", "chain_state", "coverage", "scope", "gate")


def pair(finding: str, n: int, change: str) -> tuple[dict, list[dict]]:
    """One finding from a synthetic RCT, then a different representation or a replication."""
    positive = finding == "support"
    first = eg._make_record(
        "PMID:95000001", design="rct", n_total=n, effect_size="medium",
        direction="support" if positive else "against", proximity="exact", cohort_or_trial_id=TRIAL,
    )
    if not positive:
        first.update(quote=f"{eg.DRUG} had no effect on walking speed versus placebo (n={n}).",
                     effect_class="none", effect_d=0.0, effect_reported="SMD 0.00")
    second = dict(first, record_id="PMID:95000002", lab_or_cohort="PMID:95000002")
    if change == "copy":
        second = first.copy()
    elif change == "independent":
        second.update(cohort_or_trial_id="NCT00000002")
    elif change == "case_variant":
        first.update(cohort_or_trial_id="", reports_trial=TRIAL)
        second.update(cohort_or_trial_id="", reports_trial=TRIAL.lower())
    elif change in ("mixed_fields", "mixed_reversed"):
        second.update(cohort_or_trial_id="", reports_trial=TRIAL)
    elif change != "second_report":
        raise ValueError(change)
    return first, [second, first] if change == "mixed_reversed" else [first, second]


def measure(finding: str, records: list[dict], policy: str = "legacy") -> dict:
    side = "evidence" if finding == "support" else "counterevidence"
    cv = ClaimVerification.model_validate({"id": "c1", side: records})
    with patch.object(compounds, "lookup", return_value=None):
        res = rules_v5.evaluate(eg.make_base_card(), [cv], policy_id=policy)
    return dict(F=res.links["c1"][3], A=res.links["c1"][4], chain_state=res.chain_state,
                coverage=res.coverage, scope=res.scope, gate=res.gate, version=res.method_version)


def violations(finding: str, n: int, change: str, before: dict, after: dict, tol: float) -> list[str]:
    active, other = ("F", "A") if finding == "support" else ("A", "F")
    independent = change == "independent"
    errors = []
    for label, obs, trials in (("before", before, 1), ("after", after, 2 if independent else 1)):
        if obs[active] <= 0 or obs[other] != 0:
            errors.append(f"{label}.weight")
        gate = "filtered" if finding == "null" and trials * n >= 97 else "pass"
        if obs["gate"] != gate:
            errors.append(f"{label}.gate")
    if independent:
        if abs(after[active] - 2 * before[active]) > tol:
            errors.append("replication.weight")
        if abs(after["chain_state"]) <= abs(before["chain_state"]):
            errors.append("replication.chain_state")
    else:
        errors.extend(f"duplicate.{key}" for key in FIELDS if before[key] != after[key])
    return errors


def run(plan: dict, policy: str = "legacy") -> dict:
    factors = plan["factors"]
    rows, inputs = {}, []
    for finding, n, change in itertools.product(
        factors["finding"], factors["n_per_trial"], factors["transformation"]
    ):
        key = f"{finding}/{n}/{change}"
        first, records = pair(finding, n, change)
        inputs.append([key, first, records])
        before, after = measure(finding, [first], policy), measure(finding, records, policy)
        failures = violations(finding, n, change, before, after, plan["oracle"]["weight_rounding_tolerance"])
        rows[key] = dict(before=before, after=after, failures=failures)
    if len(rows) != plan["n_pairs"] or len(rows) != len(inputs):
        raise ValueError("Incomplete or duplicate pair IDs")
    payload = json.dumps([eg.make_base_card().model_dump(), inputs], sort_keys=True).encode()
    return dict(input_sha256=hashlib.sha256(payload).hexdigest(),
                failed_pairs=sum(bool(row["failures"]) for row in rows.values()), pairs=rows)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--policy", choices=("legacy", "identity_only"), default="legacy")
    args = parser.parse_args()
    stamp = prespec.begin(SPEC, {"stage": "scoring"})
    spec = prespec.load(SPEC)
    plan = spec["identity_pilot"]
    commit = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    report = run(plan, args.policy)
    if report["input_sha256"] != spec["identity_pilot_result"]["input_sha256"]:
        raise ValueError("Inputs differ from the frozen identity pilot")
    expected = (spec["baseline"] if args.policy == "legacy" else spec[args.policy])["emitted_version"]
    if any(row[side]["version"] != expected for row in report["pairs"].values() for side in ("before", "after")):
        raise ValueError("Unexpected engine version")
    report["meta"] = dict(spec=stamp, code_commit=commit, policy_id=args.policy, emitted_version=expected, ranking=False)
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{report['failed_pairs']} failed pairs / {len(report['pairs'])}")
    return int(report["failed_pairs"] > plan["oracle"]["allowed_failed_pairs"])


if __name__ == "__main__":
    raise SystemExit(main())
