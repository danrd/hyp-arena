"""Partial T15. Replay frozen alternatives and the pre-model novelty packet offline."""
from __future__ import annotations

import argparse
from copy import deepcopy
from itertools import product
import json
from pathlib import Path
import subprocess
from unittest.mock import patch

from hyparena import prespec
from hyparena.card.models import ClaimVerification, ProposedAlternative
from hyparena.novelty import novelty_v52
from hyparena.scoring import rules_v5
from hyparena.tools import compounds
from scripts.validation import independence_grid as pilot
from scripts.validation.route_grid import fingerprint

SPEC = Path("specs/scoring/v62-alternative-routes-2026-12-29.yaml")
ORDERS = ("score_first", "novelty_first", "reverse_map", "reverse_map_novelty_first")
SIGNALS = dict(claim_system="human_in_vivo", closest_precedent=dict(
    pmid="95000001", prior_system="human_in_vivo", prior_condition_match="same_condition",
    prior_factor_match="exact_or_partial", precedent_maturity="established_same_level",
))


def fixture(case, copies):
    _, sign, claim_id, support_id, alt_id, extra, *_ = case
    forms = dict(canonical="PMID:95000001", bare="95000001", lower="pmid:95000001", spaces=" PMID: 95000001 ")
    card = pilot.eg.make_base_card()
    outcome = pilot.pair("null" if sign == "null" else "support", 160, "copy")[0]
    outcome["record_id"] = forms[claim_id]
    if sign == "opposite":
        outcome.update(effect="decrease", relation_to_claim="direct_contradiction",
                       quote=outcome["quote"].replace("improved", "reduced"))
    side = "evidence" if sign == "support" else "counterevidence"
    cvs = [ClaimVerification(id="c1", **{side: [outcome]})]
    second = pilot.pair("support", 160, "independent")[1][1]
    third = dict(second, record_id="PMID:95000003", lab_or_cohort="PMID:95000003",
                 cohort_or_trial_id="NCT00000003")
    primary = dict(outcome, record_id=forms[alt_id], relation_to_claim="direct_support")
    if extra == "independent":
        primary = third
    suffix = []
    cited = ["95000003" if extra == "independent" else forms[support_id]]
    if extra == "shared":
        suffix.append(dict(second, quote="Another finding in the same paper."))
        cited.append("95000002")
    if extra == "distinct":
        suffix.append(third)
        cited.append("95000003")
    card.proposed_alternatives = [
        ProposedAlternative(id="a1", subject={"label": "training"}, relation="promotes",
                            object={"label": "mobility"}, support_pmids=cited, on_positive="weakened"),
        ProposedAlternative(id="a2", subject={"label": "sleep"}, relation="promotes",
                            object={"label": "alertness"}, support_pmids=["95000002"]),
    ]
    alts = dict(a1=ClaimVerification(id="a1", evidence=[primary] * copies + suffix),
                a2=ClaimVerification(id="a2", evidence=[second]))
    return card, cvs, alts


def evaluate(inputs, order, *, baseline=False):
    card, cvs, alts = inputs
    if order.startswith("reverse_map"):
        alts = dict(reversed(alts.items()))
    snapshot = deepcopy((card, cvs, alts))

    def novelty():
        options = {} if baseline else {"policy_id": "v62a"}
        papers = novelty_v52._packet_from_live(cvs, alts, **options)
        return papers, novelty_v52.verify_and_reduce_novelty_v52(deepcopy(SIGNALS), papers=papers)

    def score():
        return rules_v5.evaluate(card, cvs, alts, policy_id="v62a").as_dict()

    if order.endswith("novelty_first"):
        papers, reduced = novelty()
        result = score()
    else:
        result = score()
        papers, reduced = novelty()
    return result, papers, reduced, snapshot == (card, cvs, alts) and list(snapshot[2]) == list(alts)


def check(run, case, copies):
    result, papers, reduced, unchanged = run
    _, sign, _, _, _, extra, removed, count = case
    groups = {g["id"]: g for g in result["trial_informativeness"]["groups"]}
    expected_support = not removed or extra in {"shared", "distinct"}
    trace = [e for e in result["identity_trace"] if e["claim_id"] == "a1"]
    n = copies + int(extra in {"shared", "distinct"})
    chain = result["chain_summary"]["by_claim"]["c1"]
    return dict(
        immutable=unchanged,
        routes=result["routed_contradicting_alt_pmids"] == ({"a1": ["95000001"]} if removed else {}),
        alternative=(groups.get("a1", {}).get("F", 0) > 0) == expected_support and groups["a2"]["F"] > 0,
        outcome=chain["n_voting"] == 1 and (chain["F"] > 0) == (sign == "support")
                and (chain["A"] > 0) == (sign != "support"),
        provenance=([e["path"] for e in trace] == [f"alternatives[a1].evidence[{i}]" for i in range(n)]
                    and all(dict(e, path=None) == dict(trace[0], path=None) for e in trace[:copies])),
        novelty=len(papers) == reduced["n_papers_checked"] == count and reduced["total_gap"] == 0,
    )


def run(spec, *, baseline=False):
    rules = spec["acceptance"]
    if (len(spec["cases"]) != rules["n"] or len({c[0] for c in spec["cases"]}) != rules["n"]
            or spec["runs"] != list(ORDERS) or spec["copies"] != [1, 2, 5]
            or rules["n"] * len(ORDERS) * len(spec["copies"]) != rules["runs"]):
        raise ValueError("Missing or repeated controls")
    cases, failures, originals = {}, [], {}
    with patch.object(compounds, "lookup", return_value=None):
        for case in spec["cases"]:
            name = case[0]
            for copies, order in product(spec["copies"], spec["runs"]):
                inputs = fixture(case, copies)
                actual = evaluate(inputs, order, baseline=baseline)
                result, packet, reduced, _ = actual
                checks = check(actual, case, copies)
                if order == "score_first":
                    reference = actual
                    if copies == 1:
                        single = actual
                        legacy = rules_v5.evaluate(*inputs).as_dict()
                        originals[name] = dict(legacy=fingerprint(legacy), candidate=fingerprint(result),
                                               packet=fingerprint(packet), novelty=fingerprint(reduced),
                                               I=result["I"], gate=result["gate"])
                checks.update(full_result=result == reference[0], packet=packet == reference[1],
                              novelty_result=reduced == reference[2])
                # Only the extra raw copies and their positions may change across multiplicities.
                expected = deepcopy(single[0])
                trace = expected["identity_trace"]
                pos = next(i for i, e in enumerate(trace) if e["claim_id"] == "a1")
                rows = [e for e in trace if e["claim_id"] == "a1"]
                expanded = [rows[0]] * copies + rows[1:]
                trace[pos:pos + len(rows)] = [dict(e, path=f"alternatives[a1].evidence[{i}]")
                                              for i, e in enumerate(expanded)]
                checks["copies"] = result == expected and packet == single[1] and reduced == single[2]
                key = f"{name}/{copies}/{order}"
                cases[key] = [k for k, passed in checks.items() if not passed]
                if cases[key]:
                    failures.append(key)
    return dict(cases=cases, failures=failures, originals=originals)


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
