"""DIAGNOSTIC ONLY. Synthetic counterexamples for the review of Method v6.2 (docs/spec/method-evolution-v62-review.md).

Run with python -m scripts.validation.v62_review_probe. No network, model calls or private inputs. Three independent parts:
  engine    what the unchanged scorer returns on invented records, default policy and P1a. Observations, not expectations.
  intervals arithmetic of the null rule: N against the upper bound.
  overlap   three readings of rule F3 on toy groups. A reference for expected values, not a candidate implementation.
Exit 1 when the toy reference (rule "side_max") misses an expected value or a property fails.
"""
from __future__ import annotations

import itertools
import json
import math
import random
from dataclasses import dataclass
from unittest.mock import patch

from hyparena.card.models import ClaimVerification
from hyparena.scoring import rules_v4, rules_v5
from hyparena.scoring.rules_v32 import null_power
from hyparena.tools import compounds
from scripts.validation import evidence_grid as eg
from scripts.validation.independence_grid import pair

GATE_POWER = 0.5
POLICY = "legacy"      # engine() is run once per policy, see main


# --- part 1: the unchanged engine ------------------------------------------------------------------------------------

def score(evidence=(), counterevidence=(), no_stance=(), card=None, background=None) -> dict:
    card = card or eg.make_base_card()
    cvs = [ClaimVerification.model_validate(dict(id="c1", evidence=list(evidence), counterevidence=list(counterevidence),
                                                 no_stance=list(no_stance)))]
    if background is not None:
        cvs.append(ClaimVerification.model_validate(dict(id="b1", **background)))
    with patch.object(compounds, "lookup", return_value=None):
        res = rules_v5.evaluate(card, cvs, policy_id=POLICY)
    return dict(F=res.links["c1"][3], A=res.links["c1"][4], chain_state=res.chain_state, coverage=res.coverage,
                gate=res.gate, reason=res.gate_reason)


def null(n: int, **changes) -> dict:
    return dict(pair("null", n, "copy")[0], cohort_or_trial_id="", **changes)


def plus(n: int, **changes) -> dict:
    return dict(pair("support", n, "copy")[0], cohort_or_trial_id="", **changes)


def rec(base: dict, i: int, **changes) -> dict:
    pmid = f"PMID:9600000{i}"
    return dict(base, record_id=pmid, lab_or_cohort=pmid, **changes)


def background_card():
    card = eg.make_base_card()
    bg = card.claims[0].model_copy(update=dict(id="b1", role="premise", link=None, part="premise", primary=False,
                                               chain_role="background", chain_roles=["background"]))
    card.claims.append(bg)
    return card


def engine() -> dict:
    n80 = null(80)
    out = {}
    # identity forms that the NCT-only key of the 24/24 control does not cover
    out["identity"] = {
        "singleton": score(counterevidence=[rec(n80, 1)]),
        "isrctn_case": score(counterevidence=[rec(n80, 1, reports_trial="ISRCTN00000001"),
                                              rec(n80, 2, reports_trial="isrctn00000001")]),
        "acronym_and_nct": score(counterevidence=[rec(n80, 1, reports_trial="the SYNTH trial"),
                                                  rec(n80, 2, cohort_or_trial_id="NCT00000001")]),
        "conflict_two_nct_direct_n160": score(counterevidence=[
            rec(null(160), 1, cohort_or_trial_id="NCT00000001", reports_trial="NCT00000002")]),
        "pooled_two_nct": score(counterevidence=[rec(n80, 1, cohort_or_trial_id="NCT00000001"),
                                                 rec(n80, 2, cohort_or_trial_id="NCT00000001; NCT00000002")]),
    }
    # A shared control: two contrasts of 30 v 30, the same 30 controls, published without a common ID
    out["shared_control_30_30_30"] = {
        "one_contrast": score(counterevidence=[rec(null(60), 1)]),
        "two_contrasts": score(counterevidence=[rec(null(60), 1), rec(null(60), 2)]),
    }
    # review removal looks only at the design of the neighbour, not at its composition, weight or validity
    meta = plus(5000, design="meta_analysis")
    out["review"] = {
        "meta_alone": score([rec(meta, 1)]),
        "meta_and_small_rct": score([rec(meta, 1), rec(plus(20), 2)]),
        "meta_and_retracted_rct": score([rec(meta, 1), rec(plus(20), 2, flags=["retracted"])]),
        "null_meta_n30": score(counterevidence=[rec(null(30, design="meta_analysis"), 1)]),
        "null_rct_n30": score(counterevidence=[rec(null(30), 1)]),
    }
    # the background gate is computed before reviews are removed and from a weight, not from a direct top-design result
    two_reports = dict(counterevidence=[rec(n80, 1, cohort_or_trial_id="NCT00000001"),
                                        rec(n80, 2, reports_trial="NCT00000001")])
    out["background"] = {
        "one_null_n80": score([rec(plus(80), 5)], card=background_card(),
                              background=dict(counterevidence=[rec(n80, 1)])),
        "same_trial_two_fields": score([rec(plus(80), 5)], card=background_card(), background=two_reports),
        "meta_and_its_rct": score([rec(plus(80), 5)], card=background_card(), background=dict(
            counterevidence=[rec(n80, 1), rec(n80, 2, design="meta_analysis")])),
    }
    # `related` findings reach the scorer through no_stance; only the supporting direction is recovered
    related = dict(relation_to_claim="related")
    out["related_from_no_stance"] = {
        "aligned": score(no_stance=[rec(plus(160), 1, **related)]),
        "opposite": score(no_stance=[rec(plus(160), 1, **related, effect="decrease")]),
    }
    # M6 with the qualifier names that the reader prompt asks for (species) and those of the published probe (species_match)
    mouse = null(160, design="animal", species="mouse")
    out["m6_keys"] = {
        f"{name}/{rel or 'missing'}": score(counterevidence=[rec(mouse, 1, relation_to_claim=rel, qualifiers_match=qm)])
        for name, qm in (("reader", dict(intervention_match="exact", species="no", population="no")),
                         ("probe", dict(intervention_match="exact", species_match="no", population_match="no")))
        for rel in ("direct_contradiction", None)}
    # D6 compares PMIDs only: a second report of the outcome trial, met in the background, votes again
    routed = dict(relation_to_claim="direct_support", quote=f"{eg.DRUG} had no significant effect of treatment versus placebo.")
    first = rec(n80, 1, cohort_or_trial_id="NCT00000001")
    out["d6_second_report"] = {
        name: score(counterevidence=[first], card=background_card(),
                    background=dict(evidence=[rec(null(80, **routed), 2, **ids)]))
        for name, ids in (("same_field", dict(cohort_or_trial_id="NCT00000001")),
                          ("other_field", dict(reports_trial="NCT00000001")))}
    # preparing the prepared input again must not add records
    cvs = [ClaimVerification.model_validate(dict(id="c1", evidence=[rec(plus(80), 5)], no_stance=[rec(plus(160), 6, **related)])),
           ClaimVerification.model_validate(dict(id="b1", evidence=[rec(null(80, **routed), 7)]))]
    c1, once, *_ = rules_v4.prepare_for_v4(background_card(), cvs)
    _, twice, *_ = rules_v4.prepare_for_v4(c1, once)
    ids = [[[r.record_id for r in v.evidence + v.counterevidence] for v in p] for p in (once, twice)]
    out["prepare_twice"] = dict(once=ids[0], twice=ids[1], equal=ids[0] == ids[1])
    # The gate reads N, or a bare effect word, instead of the interval
    out["gate"] = {
        "null_d0.2_n160": score(counterevidence=[rec(null(160, effect_reported="SMD 0.20 (95% CI -0.11 to 0.51)",
                                                          effect_d=0.2), 1)]),
        "n12_effect_word_same_direction": score(counterevidence=[rec(null(12, effect="increase", effect_class="medium",
                                                                          effect_reported=""), 1)]),
        "direct_plus_n20_against_null_n5000": score([rec(plus(20), 2)], [rec(null(5000), 1)]),
    }
    return out


def intervals() -> dict:
    """95% interval of a standardised difference, equal arms, SE = 2 / sqrt(N). Margin 0.4 is the d of the legacy power rule."""
    def upper(d, n):
        return d + 1.96 * 2 / math.sqrt(n)
    cases = dict(d0_n96=(0, 96), d0_n97=(0, 97), d0_n160=(0, 160), d0_n5000=(0, 5000), d02_n160=(0.2, 160), d0_n60=(0, 60),
                 d0_two_disjoint_n60=(0, 120), d0_shared_control_30_30_30=(0, 4 * 60 * 30 / 90))
    return {k: dict(n=n, upper=round(upper(d, n), 3), legacy_power_ok=null_power(round(n), "between_groups") >= GATE_POWER,
                    excludes_0_4=upper(d, n) < 0.4, minus_for_any_positive_effect=upper(d, n) <= 0)
            for k, (d, n) in cases.items()}


# --- part 2: toy reference for F3 ------------------------------------------------------------------------------------

@dataclass(frozen=True)
class G:
    """One group after within-study reduction: `sign` and `direct` as F2 would return them, `w` a weight in [0, 1]."""
    id: str
    n: int
    sign: int
    w: float
    direct: bool = True


def disjoint(groups, overlap: dict) -> bool:
    return all(overlap.get(frozenset((a.id, b.id)), "none") == "none" for a, b in itertools.combinations(groups, 2))


def subsets(groups):
    for k in range(len(groups) + 1):
        yield from itertools.combinations(groups, k)


def side_max(groups, overlap):
    """Proposed. Per side, the largest mass of groups that are pairwise shown to be disjoint. N likewise for the gate.
    Independence is needed to ADD. A single sufficient minus and a direct plus need only an admitted observation."""
    mass = {s: max(sum(g.w for g in sub) for sub in subsets([g for g in groups if g.sign == s]) if disjoint(sub, overlap))
            for s in (1, -1)}
    minus = [g for g in groups if g.sign < 0 and g.direct]
    n = max(sum(g.n for g in sub) for sub in subsets(minus) if disjoint(sub, overlap))
    blocked = any(g.sign > 0 and g.direct for g in groups)
    return dict(F=round(mass[1], 3), A=round(mass[-1], 3),
                gate="filtered" if n and null_power(n, "between_groups") >= GATE_POWER and not blocked else "pass")


def component(groups, overlap):
    """Literal F3.2: a connected block (possible edges included) keeps one estimate, an uncertain block never decides."""
    left, F, A, n = list(groups), 0.0, 0.0, 0
    blocked = False
    while left:
        block, stack = [], [left.pop(0)]
        while stack:
            g = stack.pop()
            block.append(g)
            for h in [h for h in left if overlap.get(frozenset((g.id, h.id)), "none") != "none"]:
                left.remove(h)
                stack.append(h)
        states = {overlap.get(frozenset((a.id, b.id)), "none") for a, b in itertools.combinations(block, 2)}
        one = min(block, key=lambda g: g.id)          # a stable reference, not the weight or the sign
        F, A = F + one.w * (one.sign > 0), A + one.w * (one.sign < 0)
        if "possible" not in states and one.direct:
            n += one.n * (one.sign < 0)
            blocked |= one.sign > 0
    return dict(F=round(F, 3), A=round(A, 3),
                gate="filtered" if n and null_power(n, "between_groups") >= GATE_POWER and not blocked else "pass")


def additive(groups, overlap):
    """Every record a source of its own: the error the patch removes."""
    return side_max(groups, {})


def overlap_cases():
    a160, c160 = G("A", 160, -1, 0.7), G("C", 160, -1, 0.7)
    a60, c60 = G("A", 60, -1, 0.3), G("C", 60, -1, 0.3)
    maybe = {frozenset("AB"): "possible", frozenset("BC"): "possible"}
    shared = {frozenset("AC"): "shared"}
    return {   # name: groups, edges, expected (F, A, gate)
        "K1 A,C disjoint and sufficient, B unclear": ([a160, G("B", 40, -1, 0.2), c160], maybe, (0, 1.4, "filtered")),
        "K2 same, B a related plus": ([a160, G("B", 40, 1, 0.2, False), c160], maybe, (0.2, 1.4, "filtered")),
        "K3 same, B a direct plus": ([a160, G("B", 160, 1, 0.7), c160], maybe, (0.7, 1.4, "pass")),
        "K4 A,C disjoint, each short, jointly enough": ([a60, G("B", 40, -1, 0.2), c60], maybe, (0, 0.6, "filtered")),
        "K5 mirror: A,C share a control": ([a60, c60], shared, (0, 0.3, "pass")),
        "K6 mirror with B unclear": ([a60, G("B", 40, -1, 0.2), c60], maybe | shared, (0, 0.3, "pass")),
        "K7 shared control, A enough alone": ([a160, c160], shared, (0, 0.7, "filtered")),
        "K8 A enough alone, B unclear": ([a160, G("B", 40, -1, 0.2)], {frozenset("AB"): "possible"},
                                         (0, 0.7, "filtered")),
        "K9 A short, B unclear, sum would be enough": ([a60, G("B", 60, -1, 0.3)], {frozenset("AB"): "possible"},
                                                       (0, 0.3, "pass")),
        "K10 support side of K1": ([G("A", 160, 1, 0.7), G("B", 40, 1, 0.2), G("C", 160, 1, 0.7)], maybe,
                                   (1.4, 0, "pass")),
        "K11 meta includes A and C, both read": ([a160, G("M", 320, -1, 0.9), c160],
                                                 {frozenset("AM"): "shared", frozenset("CM"): "shared"},
                                                 (0, 1.4, "filtered")),
        "K12 meta of many, one small trial read": ([G("A", 40, 1, 0.2), G("M", 5000, 1, 1.0)],
                                                   {frozenset("AM"): "shared"}, (1.0, 0, "pass")),
    }


def overlap() -> tuple[dict, list[str]]:
    rows, bad = {}, []
    for name, (groups, edges, want) in overlap_cases().items():
        got = {rule.__name__: rule(groups, edges) for rule in (side_max, component, additive)}
        rows[name] = dict(expected=want, **got)
        if tuple(got["side_max"].values()) != want:
            bad.append(name)
    rng = random.Random(0)
    for trial in range(400):
        gs = [G(str(i), rng.choice([20, 40, 60, 97, 160]), rng.choice([1, -1]), rng.choice([0.2, 0.5, 0.9]),
                rng.random() < 0.7) for i in range(rng.randint(1, 6))]
        ov = {frozenset((a.id, b.id)): rng.choice(["none", "possible", "shared"]) for a, b in itertools.combinations(gs, 2)}
        base = side_max(gs, ov)
        shuffled = rng.sample(gs, len(gs))
        if side_max(shuffled, ov) != base:
            bad.append(f"order/{trial}")
        twin = G("copy", gs[0].n, gs[0].sign, gs[0].w, gs[0].direct)      # a copy inherits every edge of the original
        ov2 = ov | {frozenset(("copy", g.id)): "shared" if g is gs[0] else ov[frozenset((gs[0].id, g.id))] for g in gs}
        if side_max(gs + [twin], ov2) != base:
            bad.append(f"copy/{trial}")
        more = G("new", 40, -1, 0.2)                                       # one more minus never rescues a hypothesis
        ov3 = ov | {frozenset(("new", g.id)): "possible" for g in gs}
        after = side_max(gs + [more], ov3)
        if after["A"] < base["A"] or (base["gate"] == "filtered" and after["gate"] != "filtered"):
            bad.append(f"monotone/{trial}")
        free = {k: ("none" if v == "possible" else v) for k, v in ov.items()}
        upper = side_max(gs, free)                                         # the scenario of independence bounds each side
        if upper["F"] < base["F"] or upper["A"] < base["A"]:
            bad.append(f"bound/{trial}")
    return rows, bad


def main() -> int:
    global POLICY
    rows, bad = overlap()
    runs = {}
    for POLICY in ("legacy", "identity_only"):
        runs[POLICY] = engine()
    print(json.dumps(dict(engine=runs, intervals=intervals(), overlap=rows, reference_failures=bad), indent=1, ensure_ascii=False))
    return int(bool(bad))


if __name__ == "__main__":
    raise SystemExit(main())
