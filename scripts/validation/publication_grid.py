"""Frozen offline F5 controls for source withdrawal across all saved roles."""
from __future__ import annotations

import argparse
from copy import deepcopy
from itertools import product
import json
from pathlib import Path
import subprocess

from hyparena import prespec
from hyparena.card.models import ClaimVerification, EvidenceRecord, ProposedAlternative
from scripts.validation import independence_grid as pilot
from scripts.validation.publication_sensitivity import Snapshot, evaluate, withdraw

SPEC = Path("specs/scoring/v62-publication-removal-2026-12-29.yaml")
PMID = "95000001"
FORMS = [f"PMID:{PMID}", PMID, f"pmid:{PMID}", f" PMID: {PMID} ", f"PmId:{PMID}"]


def fixture(case, copies):
    """At zero copies, construct the reference without ever adding the first source."""
    name, roles, survivor, *_ = case
    n = 60 if name == "pooled" else 160
    plus, (_, other_plus) = pilot.pair("support", n, "independent")
    minus, (_, other_minus) = pilot.pair("null", n, "independent")
    card = pilot.eg.make_base_card()
    outcome = card.claims[0]
    cv = ClaimVerification(id="c1", search_state="searched_with_records")
    claims = [cv]
    if "background" in roles or survivor == "other_background":
        card.claims.append(outcome.model_copy(deep=True, update=dict(
            id="b1", role="premise", link=None, part="premise", primary=False,
            chain_role="background", chain_roles=["background"])))
        bg = ClaimVerification(id="b1")
        claims.append(bg)
    if "second_outcome" in roles:
        card.claims.append(outcome.model_copy(deep=True, update=dict(
            id="c2", primary=False, qualifiers=dict(species="human", measure="grip strength"))))
        second = ClaimVerification(id="c2")
        claims.append(second)

    alts = {}
    if any(r.startswith("alt_") or r == "citation" for r in roles):
        alternative = ProposedAlternative(id="a1", subject={"label": "training"}, relation="promotes",
                                          object={"label": "mobility"}, on_positive="weakened",
                                          support_pmids=FORMS[:copies])
        card.proposed_alternatives.append(alternative)
        alts["a1"] = ClaimVerification(id="a1")

    for raw_id in FORMS[:copies]:
        p = EvidenceRecord.model_validate(dict(plus, record_id=raw_id))
        m = EvidenceRecord.model_validate(dict(minus, record_id=raw_id))
        for role in roles:
            if role == "plus":
                cv.evidence.append(p)
            elif role == "minus":
                cv.counterevidence.append(m)
            elif role == "background":
                bg.evidence.append(m.model_copy(update={"relation_to_claim": "direct_support"}))
            elif role == "second_outcome":
                second.evidence.append(p.model_copy(update={"outcome_measure": "grip strength",
                                                           "quote": p.quote.replace("walking speed", "grip strength")}))
            elif role == "related":
                cv.no_stance.append(p.model_copy(update=dict(relation_to_claim="related",
                    qualifiers_match=dict(intervention_match="same_class", species="yes", comparator="yes"))))
            elif role == "linked":
                cv.evidence.append(p.model_copy(update=dict(source="DrugAge", record_id="DrugAge:synthetic",
                                                           linked_pmid=raw_id)))
            elif role == "alt_plus":
                alts["a1"].evidence.append(p)
            elif role == "alt_minus":
                alts["a1"].counterevidence.append(m)
            elif role == "alt_unassigned":
                alts["a1"].no_stance.append(p)
            elif role != "citation":
                raise ValueError(f"Unknown role {role}")

    if survivor == "same_trial_null":
        other_minus["cohort_or_trial_id"] = pilot.TRIAL
    if survivor in ("independent_null", "same_trial_null"):
        cv.counterevidence.append(EvidenceRecord.model_validate(other_minus))
    elif survivor == "independent_plus":
        cv.evidence.append(EvidenceRecord.model_validate(other_plus))
    elif survivor == "other_background":
        bg.evidence.append(EvidenceRecord.model_validate(dict(other_minus, relation_to_claim="direct_support")))
    elif survivor == "other_alternative":
        alternative.support_pmids.append("95000002")
        alts["a1"].evidence.append(EvidenceRecord.model_validate(other_plus))
    elif survivor != "none":
        raise ValueError(f"Unknown survivor {survivor}")
    return Snapshot(card, claims, alts, search_log={"c1": dict(state="with_records", n_found=7,
                                                               partial_errors=["timeout"])})


def run(spec):
    rules = spec["acceptance"]
    if (len(spec["cases"]) != rules["n"] or len({c[0] for c in spec["cases"]}) != rules["n"]
            or spec["copies"] != [1, 2, 5] or rules["runs"] != rules["n"] * len(spec["copies"])):
        raise ValueError("Missing or repeated controls")
    cases, failures = {}, []
    for case, copies in product(spec["cases"], spec["copies"]):
        name, roles, _, before_gate, after_gate = case
        raw = fixture(case, copies)
        frozen = deepcopy(raw)
        reference = fixture(case, 0)
        expected = evaluate(reference)
        before = evaluate(raw)
        after, report = withdraw(raw, PMID, before)
        child, paths = raw.without(FORMS[2])
        repeat, removed_again = child.without(PMID)
        expected_paths = copies * (len(roles) + int(bool(raw.alternatives) and "citation" not in roles))
        checks = dict(
            rebuilt=child == reference and after == expected,
            repeat=repeat == child and not removed_again and (after, report) == withdraw(raw, PMID, before),
            paths=report["changed_paths"] == paths and len(set(paths)) == len(paths) == expected_paths,
            immutable=frozen == raw,
            gate=report["gate_transition"] == [before_gate, after_gate],
            search=before.search() == after.search() and after.search()["c1"]["n_found"] == 7,
            accounting=all(row["n_input"] + row["n_routed"] == row["n_voting"] + sum(row["excluded_by_reason"].values())
                           for row in after.score["chain_summary"]["by_claim"].values()),
        )
        key = f"{name}/{copies}"
        cases[key] = dict(failed=[k for k, ok in checks.items() if not ok], **report)
        if not all(checks.values()):
            failures.append(key)
    return dict(cases=cases, failures=failures)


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
    print(f"{len(result['cases'])} checks, failures: {result['failures']}")
    return int(len(result["failures"]) > spec["acceptance"]["errors"])


if __name__ == "__main__":
    raise SystemExit(main())
