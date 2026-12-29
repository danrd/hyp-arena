"""Method v3.2 (method-v3.md section 13, user decision 2026-11-06): continuous scores, so that hypotheses whose links are all
"weak" are still told apart. Applied offline to saved records; runs record v3.

On top of v3.1 (rules_v3 variant "v3.1": preclinical design scale before the outcome, retractions, approval with a matching
target, pathway cascades as one slot):
- precision continuous in n: min(1, log n / log 300), floor 1/4 (unknown n stays 1/4);
- effect continuous where the phrase gives a ratio or a standardised difference: d = |ln ratio| * sqrt(3) / pi (logit
  conversion) or |d|, weight 1/4 + 3/4 * min(1, d / 0.8); otherwise the rule-A class as before; a record against keeps the top
  effect weight (a clear null weighs like a clear positive);
- link strength S = (c F + 1) / (c (F + A) + 2): the mean of Beta(1 + cF, 1 + cA), with F and A the summed record weights. No
  record: 0.5; conflict: about 0.5 with a narrow interval. c is anchored so that F = 0.6 with nothing against gives 5/6, the v3
  "moderate" (c = 4 / 0.6); its sensitivity is checked at +-50%. The gate (strong refutation) stays the v3 rule;
- P = product of S over the slots (outcome group and pathway cascades as in v3.1), with a 90% interval from the Beta quantiles
  of each link;
- alternative support a = max(0, 2 (S - 0.5)): continuous above "no record";
- scope W is not a factor of V: V = P x I; W stays an indicator of ASPID;
- fold=True (2026-11-06, specs/scoring/v32-independence-fold-2026-11-06.yaml): records of one independence group (one trial in
  several papers) count as one source: the heaviest fully, the rest with FOLD_REST.

v3.3 = evaluate(..., fold=True, neutral_unverified=True) (specs/scoring/v33-2026-11-06.yaml): a link with no usable record on either
side counts as 1 in P and its interval instead of 0.5, and `coverage` (share of the chain's slots with a usable record or
established by approval) is reported; the ASPID indicator is `support_share`, the mean over the slots of
max(0, 2 (S - 0.5)): how much of the chain is supported, continuous (amendment before scoring, specs/scoring/v33-2026-11-06.yaml).

v3.4 = evaluate(..., v34=True) (specs/scoring/v34-frontier-2026-11-07.yaml), fold on: P is non-refutation, the product over the
slots of R = (1 + cF) / (1 + cF + cA) (1 when nothing is against; support is in support_share alone; no interval); on the
outcome link of a claim about humans another species is charged by the design scale only; on the links before the outcome
precision is a constant 1/2.
"""
from __future__ import annotations

import os

import math
import re
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from typing import Optional

from hyparena.alternatives import threats
from hyparena.scoring import rules_v3 as r3
from hyparena.scoring import v3_levels as lv
from hyparena.reading.effect_class import _FOLD, _RATIO, _SMD, is_risk_ratio
from hyparena.card.models import Claim, ClaimVerification, EvidenceRecord, HypothesisCard

C_ANCHOR = 4 / 0.6
VARIANT_BASE = "v3.1"
FOLD_REST = 0.0         # fold=True: further records of one independence group (0.25 until 2026-11-15; specs/scoring/weight-sources-2026-11-15.yaml, F8)


def group_key(rec: EvidenceRecord) -> str:
    if rec._study_key is not None:
        return rec._study_key
    cid = (getattr(rec, "cohort_or_trial_id", "") or "").strip()
    if rec.reports_trial:
        return rec.reports_trial
    if cid:
        return cid.lower()
    return rec.lab_or_cohort or rec.record_id


def side_weight(recs: list[EvidenceRecord], claim: Claim, against: bool, fold: bool, v34: bool = False) -> float:
    if not fold:
        return sum(record_weight(r, claim, against, v34) for r in recs)
    return fold_weights(group_weights(recs, claim, against, v34))


def group_weights(recs: list[EvidenceRecord], claim: Claim, against: bool, v34: bool) -> dict[str, list[float]]:
    groups: dict[str, list[float]] = {}
    for r in recs:
        groups.setdefault(group_key(r), []).append(record_weight(r, claim, against, v34))
    return groups


def fold_weights(groups: dict[str, list[float]]) -> float:
    total = 0.0
    for ws in groups.values():
        ws.sort(reverse=True)
        total += ws[0] + FOLD_REST * sum(ws[1:])
    return total


def precision(n: Optional[int]) -> float:
    if not n or n < 2:
        return 0.25
    return max(0.25, min(1.0, math.log(n) / math.log(300)))


# The kinds of code-computed d (effect_class.d_from_numbers) the weight reads: those the manual's effect rule already names (a
# standardised difference, a ratio, a raw difference with its interval). "means" and "change_sd" are kept on the record and
# enter only through the manual (two means with their spread were scored as variant E2 and not adopted).
EFFECT_D_KINDS = frozenset({"smd", "ratio", "interval"})
EFFECT_MIN_N = 0         # variant (pack 27, T6): the effect factor is full only from this sample size; 0 = off
EFFECT_SHRINK_K, EFFECT_SHRINK_TO = 0, 0.3   # variant (T6): d shrunk to (n d + k 0.3) / (n + k); 0 = off
RISK_RATIO_LINE = 1.33   # since 2026-11-16: a risk, hazard or rate ratio of at least 1.33 (at most 0.75) counts fully (GRADE); 0 = by the conversion, as an odds ratio


def ec_percent() -> bool:
    from hyparena.reading import effect_class
    return effect_class.PERCENT


def effect_weight(rec: EvidenceRecord, against: bool) -> float:
    if against:
        return 1.0
    p = (rec.effect_reported or "").replace("−", "-")
    d = None
    for rx, kind in ((_RATIO, "ratio"), (_FOLD, "ratio"), (_SMD, "d")):
        m = rx.search(p)
        if m:
            x = float(next(g for g in m.groups() if g).replace(" ", ""))
            if kind == "ratio" and x > 0:
                if RISK_RATIO_LINE and rx is _RATIO and is_risk_ratio(m.group(0)) and max(x, 1 / x) >= RISK_RATIO_LINE - 1e-9:
                    return 1.0                            # a risk, hazard or rate ratio: GRADE's appreciable effect
                d = abs(math.log(x)) * math.sqrt(3) / math.pi
            elif kind == "d":
                d = abs(x)
            break
    if d is None:                                         # 2026-11-08: a raw difference with its 95% CI and n
        from hyparena.reading.effect_class import d_from_ci
        d = d_from_ci(p, rec.n_total, rec.comparison)
    if d is None and rec.effect_class != "none":          # more written forms of the interval (effect_class.EXTRA)
        from hyparena.reading import effect_class as ec
        d = ec.d_extra(p, rec.n_total, rec.comparison)
    if d is None and rec.effect_class != "none" and rec.effect_d is not None and rec.effect_d_kind in EFFECT_D_KINDS:
        d = rec.effect_d                                  # reader v18: the effect's numbers as fields, d computed by code
    if d is None:
        if rec.effect_class == "unclear":                 # 2026-11-08: a percent change the extractor class missed
            from hyparena.reading import effect_class as ec
            c = ec.from_phrase(p)
            if c == "unclear":
                c = ec.class_two_values(p)
            if c != "unclear":
                return lv.weight("effect", c)
            if ec.mcid_from_numbers(rec.effect_numbers, rec.outcome_measure) or ec.mcid_reached(p, rec.quote + " " + rec.outcome_measure):
                return 1.0                                # the measure's minimal clinically important difference is reached
            d = ec.d_from_p(p, rec.n_total, rec.comparison)
        if d is None:
            if not ec_percent() and rec.effect_class in ("small", "medium", "large"):
                from hyparena.reading.effect_class import class_from_percent
                if class_from_percent(p):                 # a record read before 2026-11-16: its stored class came from a percent
                    return lv.weight("effect", "unclear")
            return lv.weight("effect", rec.effect_class)
    if EFFECT_SHRINK_K and rec.n_total:                   # variant (pack 27, T6): shrink towards the field's median effect
        d = (rec.n_total * d + EFFECT_SHRINK_K * EFFECT_SHRINK_TO) / (rec.n_total + EFFECT_SHRINK_K)
    return 0.25 + 0.75 * min(1.0, d / 0.8)


PRECLINICAL_PRECISION = 0.5    # v3.4: replicates of cells or animals are not comparable with trial participants


def _claim_fixes(claim: Claim, key: str) -> bool:
    """Does the claim itself fix this qualifier? (population: population, disease or age; species: a species or a human claim)"""
    q = claim.qualifiers or {}
    if key == "population":
        return any(q.get(x) for x in ("population", "disease", "age_at_start"))
    if key == "species":
        return bool(q.get("species")) or r3.human_claim(claim)
    return bool(q.get(key))


def only_claim_qualifiers(rec: EvidenceRecord, claim: Claim) -> EvidenceRecord:
    """v3.5 amendment (user decision 2026-11-08, specs/scoring/record-weight-2026-11-08.yaml context_variants.claim_qualifiers): a
    "no" in qualifiers_match counts only on a qualifier the claim fixes; the verifier marked sex, dose or population "no"
    for claims that say nothing about them (53 of 98 adjacent records)."""
    qm = {k: v for k, v in rec.qualifiers_match.items() if k == "intervention_match" or v != "no" or _claim_fixes(claim, k)}
    return rec if qm == rec.qualifiers_match else rec.model_copy(update={"qualifiers_match": qm})


def context_v34(rec: EvidenceRecord, claim: Claim) -> Optional[str]:
    """v3.4: on the outcome link of a claim about humans, another species is charged by the design scale only. Since
    2026-11-08 only the qualifiers the claim fixes count (only_claim_qualifiers); context_v34_verifier is the earlier rule."""
    if getattr(rec, "relation_to_claim", None) == "related":
        return None if (rec.qualifiers_match or {}).get("intervention_match") in ("no", "different", "none") else "adjacent"
    return context_v34_verifier(only_claim_qualifiers(rec, claim), claim)


def context_v34_verifier(rec: EvidenceRecord, claim: Claim) -> Optional[str]:
    """The v3.4 context with every "no" of the verifier counted (before 2026-11-08)."""
    ctx = r3.context_level(rec)
    if ctx != "adjacent" or claim.link in r3.PRECLINICAL_LINKS or not r3.human_claim(claim):
        return ctx
    no = {k for k, v in rec.qualifiers_match.items() if v == "no" and k != "intervention_match"}
    return "exact" if no == {"species"} else ctx


NULL_POWER_D, NULL_POWER_N_UNKNOWN = 0.4, 40     # specs/scoring/link-scoring-2026-11-08.yaml, B


def null_power(n: Optional[int], comparison: str) -> float:
    """Power of a study to detect d = 0.4 at two-sided 5% (B): the weight of its null result."""
    n = n if n and n > 1 else NULL_POWER_N_UNKNOWN
    z = NULL_POWER_D * math.sqrt(n / 4 if comparison == "between_groups" else n) - 1.96
    return 0.5 * (1 + math.erf(z / math.sqrt(2)))


NULL_POWER = False          # set by evaluate(..., null_power=True); module switch so side_weight need not carry it


V36 = False                 # set by evaluate(..., v36=True)
DESIGN_GRADE3 = {"rct": 1.0, "meta_analysis": 1.0, "non_randomised": 0.5, "observational": 0.5}   # else 1/4
EFFECT_MEDIUM_D = 0.35                          # since 2026-11-16 (before: 0.5): the median effect of trials in the field
EFFECT_FULL_FROM = 0.25 + 0.75 * EFFECT_MEDIUM_D / 0.8      # the continuous effect weight of a medium d
EFFECT_RULE = "medium"      # "medium": full weight from a stated effect of medium size; "stated": any stated effect (variant)
CLASS_WEIGHT = 0.75         # (1 until 2026-11-15; weight-sources F7) the weight of a record about another intervention of the same class (context "class")
LOGLR_LAMBDA = math.log(5)   # F - A = 1 (one record of full weight) gives S 5/6 (2 atanh(2/3) / 0.6 = 2.68 until 2026-11-15; weight-sources F9)


META_CERTAINTY = True     # 2026-11-11 (user decision): GRADE certainty of a meta-analysis scales its design weight
ROB_WEIGHT = {"low": 1.0, "some_concerns": 0.75, "high": 0.5}   # 2026-12-06: GRADE RoB factor; absent/unknown stays 1.0
_ROB_RANK = {"low": 1, "some_concerns": 2, "high": 3}
from hyparena.reading.review_kind import certainty_factor  # noqa: E402


def _effective_rob(rec: EvidenceRecord) -> Optional[str]:
    """Worst verified Risk-of-Bias level from `rec.worst_domain_risk` and `rec.risk_domains`."""
    best_lbl = getattr(rec, "worst_domain_risk", None)
    best_val = _ROB_RANK.get(best_lbl or "", 0)
    for item in getattr(rec, "risk_domains", None) or []:
        if isinstance(item, dict):
            j = str(item.get("judgment") or "").strip().lower()
            v = _ROB_RANK.get(j, 0)
            if v > best_val:
                best_val, best_lbl = v, j
    return best_lbl if best_lbl in ROB_WEIGHT else None


def record_weight_v36(rec: EvidenceRecord, claim: Claim, against: bool) -> float:
    """v3.6 (specs/scoring/record-weight-2026-11-08.yaml, user decision 2026-11-08): GRADE-shaped weight.
    design: on the outcome link of a human claim RCT and meta-analysis 1, non-randomised and observational 1/2, else 1/4
    (before the outcome the preclinical scale as before); precision: a null by its power (v3.5), a record for min(1, ln n /
    ln 300) (1/2 before the outcome); effect: a record for with a stated effect of at least medium size 1, else (small, none,
    not stated) 1/2; comparison: between groups 1, else 1/2; context: adjacent 1/2, exact and class 1; risk_of_bias:
    verified worst_domain_risk (low=1.0, some_concerns=0.75, high=0.5, absent/unknown=1.0)."""
    factors = _factors_v36(rec, claim, against)
    return math.prod(value for _, value in factors.values()) if factors is not None else 0.0


def _factors_v36(rec: EvidenceRecord, claim: Claim, against: bool) -> Optional[dict]:
    if not r3.usable(rec, VARIANT_BASE):
        return None
    ctx = context_v34(rec, claim)
    if ctx is None:
        return None
    pre = claim.link in r3.PRECLINICAL_LINKS
    design = r3.record_design(rec)
    dw = DESIGN_GRADE3.get(design, 0.25) if (r3.human_claim(claim) and not pre) else lv.design_weight(design, False)
    if design == "meta_analysis" and META_CERTAINTY:      # 2026-11-11: a meta-analysis weighs by its GRADE certainty
        dw *= certainty_factor(rec.certainty)
        design = f"meta_analysis ({rec.certainty or 'certainty not reported'})"
    if against:
        prec, eff = ["power", null_power(rec.n_total, rec.comparison)], ["against", 1.0]
    else:
        prec = [rec.n_total, PRECLINICAL_PRECISION if pre else precision(rec.n_total)]
        if EFFECT_RULE == "stated":                     # variant (pack 24, F5): any stated effect 1, none stated 1/2
            full = bool((rec.effect_reported or "").strip())
            label = "stated effect"
        else:
            full = effect_weight(rec, False) >= EFFECT_FULL_FROM - 1e-9
            if EFFECT_MIN_N and (rec.n_total or 0) < EFFECT_MIN_N:
                full = False                              # variant (pack 27, T6): no effect bonus under the sample size
            label = rec.effect_class if rec.effect_class in ("medium", "large") else "medium or large (from the phrase)"
        eff = [label if full else "small or not stated", 1.0 if full else 0.5]
    rob = _effective_rob(rec)
    factors = {"design": [design, dw], "precision": prec, "effect": eff,
               "comparison": [rec.comparison if rec.comparison != "unknown" else "none",
                              1.0 if rec.comparison == "between_groups" else 0.5],
               "context": [ctx, 0.5 if ctx == "adjacent" else (CLASS_WEIGHT if ctx == "class" else 1.0)]}
    if rob is not None:
        factors["risk_of_bias"] = [rob, ROB_WEIGHT[rob]]
    return factors


@contextmanager
def method(v36: bool = True):
    """The current rules for code that weighs records outside evaluate (reports, improvements): v3.6 by default."""
    global NULL_POWER, V36
    saved = NULL_POWER, V36
    NULL_POWER, V36 = True, v36
    try:
        yield
    finally:
        NULL_POWER, V36 = saved


def current_weight(rec: EvidenceRecord, claim: Claim, against: bool) -> float:
    """The record weight under the current rules (for reports)."""
    with method():
        return record_weight(rec, claim, against, True)


def current_factors(rec: EvidenceRecord, claim: Claim, against: bool) -> Optional[dict]:
    with method():
        return weight_factors(rec, claim, against, True)


def current_support(recs_for: list, recs_against: list, claim: Claim) -> float:
    """a = max(0, 2 (S - 0.5)) of a link or an alternative under the current rules."""
    with method():
        F, A = side_weight(recs_for, claim, False, True, True), side_weight(recs_against, claim, True, True, True)
        return max(0.0, 2 * (link_point(F, A) - 0.5))


def link_point(F: float, A: float, c: float = C_ANCHOR) -> float:
    """The strength S of a link: v3.6 sigmoid(lambda (F - A)) (the log-likelihood sum), else the Beta mean."""
    return 1 / (1 + math.exp(-LOGLR_LAMBDA * (F - A))) if V36 else strength(F, A, c)[0]


def record_weight(rec: EvidenceRecord, claim: Claim, against: bool, v34: bool = False) -> float:
    if V36:
        return record_weight_v36(rec, claim, against)
    if not r3.usable(rec, VARIANT_BASE):
        return 0.0
    ctx = context_v34(rec, claim) if v34 else r3.context_level(rec)
    if ctx is None:
        return 0.0
    preclinical = claim.link in r3.PRECLINICAL_LINKS
    w = lv.design_weight(r3.record_design(rec), r3.human_claim(claim) and not preclinical)
    if against and NULL_POWER:                            # B: the null weighs by the study's power (replaces precision and effect)
        w *= null_power(rec.n_total, rec.comparison)
    else:
        w *= PRECLINICAL_PRECISION if (v34 and preclinical) else precision(rec.n_total)
        w *= effect_weight(rec, against)
    w *= lv.weight("comparison", rec.comparison if rec.comparison != "unknown" else "none")
    w *= lv.weight("context", ctx)
    return w


def weight_factors(rec: EvidenceRecord, claim: Claim, against: bool, v34: bool = True) -> Optional[dict]:
    """The factors of record_weight, for display: {design, precision, effect, comparison, context: [label, value]}; None when the
    record does not count."""
    if V36:
        return _factors_v36(rec, claim, against)
    if not r3.usable(rec, VARIANT_BASE):
        return None
    ctx = context_v34(rec, claim) if v34 else r3.context_level(rec)
    if ctx is None:
        return None
    pre = claim.link in r3.PRECLINICAL_LINKS
    comp = rec.comparison if rec.comparison != "unknown" else "none"
    return {"design": [r3.record_design(rec), lv.design_weight(r3.record_design(rec), r3.human_claim(claim) and not pre)],
            "precision": [rec.n_total, PRECLINICAL_PRECISION if (v34 and pre) else precision(rec.n_total)],
            "effect": ["against" if against else rec.effect_class, effect_weight(rec, against)],
            "comparison": [comp, lv.weight("comparison", comp)], "context": [ctx, lv.weight("context", ctx)]}


def strength(F: float, A: float, c: float = C_ANCHOR) -> tuple[float, float, float]:
    """(mean, 5%, 95%) of Beta(1 + cF, 1 + cA)."""
    from scipy.stats import beta
    a, b = 1 + c * F, 1 + c * A
    return a / (a + b), float(beta.ppf(0.05, a, b)), float(beta.ppf(0.95, a, b))


def non_refutation(F: float, A: float, c: float = C_ANCHOR) -> float:
    """v3.4: R = (1 + cF) / (1 + cF + cA); 1 when nothing is against."""
    return (1 + c * F) / (1 + c * F + c * A)


@dataclass
class V32Result:
    gate: str = "pass"
    P: float = 0.0
    P_lo: float = 0.0
    P_hi: float = 0.0
    I: float = 0.0
    V: float = 0.0
    scope: str = "local"
    links: dict[str, list[float]] = field(default_factory=dict)      # id -> [S, lo, hi, F, A]
    weakest: str = ""
    coverage: float = 0.0                                             # share of slots with data (reported)
    coverage_counts: Optional[tuple[int, int]] = None               # exact covered/total when required links are annotated
    support_share: float = 0.0                                        # mean support of the slots (v3.3 indicator)
    chain_state: float = 0.0                                          # A: mean of 2S - 1 over the slots
    silent_share: float = 0.0                                         # G: slots read but with no stance and no record
    headroom_I: Optional[float] = None                                # v3.4: I if the experiment cut off every supported alternative
    checklist: Optional[dict] = None                                  # v3.11: methodological threats of the system and their verdicts

    def as_dict(self) -> dict:
        return asdict(self)


# Steps before the outcome in the evidence balance: "separate" (v3.9: each step a place, consecutive cellular processes one
# place by their best link); "min" or "mean": all steps one place, by the weakest step with data or by their mean (v3.10
# candidate: an added well-supported step cannot raise the balance; specs/card/merge-steps-2026-11-14.yaml)
STEPS_SLOT = os.environ.get("STEPS_SLOT", "min")             # v3.10 (2026-11-14)
# v3.11 (user 2026-11-16, specs/alternatives/threat-checklist-2026-11-16.yaml): a fixed checklist of methodological threats
# per system in I in place of the methodological alternatives the proposer writes; THREAT_CHECKLIST=0 gives v3.10
THREAT_CHECKLIST = os.environ.get("THREAT_CHECKLIST", "1") != "0"
EMPTY_SLOTS = os.environ.get("EMPTY_SLOTS", "skip")       # v3.7 (user 2026-11-09, specs/scoring/empty-slots-2026-11-09.yaml): "skip"; "count" = v3.6


REFUTATION_MIN_POWER = 0.50  # 2026-12-16: minimum power (d=0.4, N>=97 between-groups) for a null RCT to fire hard gate


def evaluate(card: HypothesisCard, ver_claims: list[ClaimVerification],
             alt_verifications: Optional[dict[str, ClaimVerification]] = None, c: float = C_ANCHOR,
             fold: bool = False, neutral_unverified: bool = False, v34: bool = False, null_power: bool = False,
             v35: bool = False, v36: bool = False, *, slot_trace: list[dict] | None = None) -> V32Result:
    """v3.5 (2026-11-08, specs/scoring/link-scoring-2026-11-08.yaml) = v3.4 + a null weighted by its power; the profiles use the
    signed chain state (mean of 2S - 1 over the slots) instead of P and the support share."""
    global NULL_POWER, V36
    if v36:
        v35 = True
    if v35:
        v34, null_power = True, True
    NULL_POWER, V36 = null_power, v36
    prev_gate_pwr = r3.GATE_MIN_NULL_POWER
    if null_power:
        r3.GATE_MIN_NULL_POWER = REFUTATION_MIN_POWER
    try:
        return _evaluate(card, ver_claims, alt_verifications, c, fold, neutral_unverified, v34, slot_trace)
    finally:
        NULL_POWER, V36 = False, False
        r3.GATE_MIN_NULL_POWER = prev_gate_pwr


def _evaluate(card: HypothesisCard, ver_claims: list[ClaimVerification],
              alt_verifications: Optional[dict[str, ClaimVerification]], c: float,
              fold: bool, neutral_unverified: bool, v34: bool, slot_trace: list[dict] | None = None) -> V32Result:
    base = r3.evaluate(card, ver_claims, alt_verifications, variant=VARIANT_BASE)     # gate, scope, approval, flags
    res = V32Result(gate=base.gate, scope=base.scope)
    fold = fold or v34
    by_id = {cv.id: cv for cv in ver_claims}
    links = r3.chain(card)
    if not links:
        return res
    for cl in links:
        cv = by_id.get(cl.id)
        F = side_weight(cv.evidence if cv else [], cl, False, fold, v34)
        A = side_weight(cv.counterevidence if cv else [], cl, True, fold, v34)
        s, lo, hi = strength(F, A, c)
        s = link_point(F, A, c)                       # v3.6: the log-likelihood sum; the interval stays the Beta's (amount of data)
        if base.links.get(cl.id) == "moderate" and f"{cl.id}_established_by_approval" in base.flags:
            s, lo, hi = max(s, 5 / 6), max(lo, 5 / 6), max(hi, 5 / 6)
        res.links[cl.id] = [round(s, 4), round(lo, 4), round(hi, 4), round(F, 3), round(A, 3)]
    checked = {cl.id for cl in links if res.links[cl.id][3] + res.links[cl.id][4] > 0
               or f"{cl.id}_established_by_approval" in base.flags}
    if v34:
        tri_of = {k: [non_refutation(v[3], v[4], c)] * 3 for k, v in res.links.items()}
    else:
        tri_of = {k: ([1.0, 1.0, 1.0] if neutral_unverified and k not in checked else v[:3]) for k, v in res.links.items()}
    outs, primary = r3.outcome_group(card, links)
    tri = [1.0, 1.0, 1.0]
    run: list[list[float]] = []

    def take(vals: list[list[float]]):
        for k in range(3):
            prod = 1.0
            for v in vals:
                prod *= v[k]
            tri[k] *= prod ** (1 / len(vals))
    for cl in links + [None]:
        if cl is not None and cl.link == "pathway" and cl not in outs:
            run.append(tri_of[cl.id])
            continue
        if run:
            take(run)
            run = []
        if cl is None or cl in outs:
            continue
        take([tri_of[cl.id]])
    if outs:
        if primary is not None:
            take([tri_of[primary.id]])
        else:
            tri = [tri[k] * sum(tri_of[o.id][k] for o in outs) / len(outs) for k in range(3)]
    res.P, res.P_lo, res.P_hi = (round(x, 5) for x in tri)
    res.weakest = min(links, key=lambda x: res.links[x.id][0]).id
    slots, run_ = [], []
    # Background claims explicitly tagged chain_role="background" never occupy their own required balance slot.
    required_ids = {cl.id for cl in links if cl.required_for_balance and getattr(cl, "chain_role", None) != "background"}
    # Required links get their own slot. A required primary outcome already has one.
    separate = [cl for cl in links if cl.id in required_ids and (primary is None or cl.id != primary.id)]
    remaining = [cl for cl in links if cl not in separate]
    if STEPS_SLOT == "none":                        # a check only: the outcome alone (specs/mechanism-chain-comparison)
        pass
    elif STEPS_SLOT != "separate":                  # every step before the outcome is one place (method v3.10, see below)
        steps = [cl.id for cl in remaining if cl not in outs]
        if steps:
            slots.append(steps)
    else:
        for cl in remaining + [None]:
            if cl is not None and cl.link == "pathway" and cl not in outs:
                run_.append(cl.id)
                continue
            if run_:
                slots.append(run_)
                run_ = []
            if cl is not None and cl not in outs:
                slots.append([cl.id])
    slots.extend([cl.id] for cl in separate)
    if outcome_slot := ([primary.id] if primary is not None else [o.id for o in outs if o in remaining]):
        slots.append(outcome_slot)
    covered = sum(any(i in checked for i in sl) for sl in slots)
    res.coverage = round(covered / len(slots), 4) if slots else 0.0
    if required_ids:
        res.coverage_counts = (covered, len(slots))

    def slot_S(sl):
        if len(sl) > 1 and outs and sl[0] in {o.id for o in outs}:
            # parallel outcomes without a primary: the mean over those with a counting record (2026-11-11, H49: an empty
            # outcome pulled a supported slot from 1.0 to 0.83, and would soften a refuted one; as v3.7 for empty slots)
            known = [i for i in sl if res.links[i][3] + res.links[i][4] > 0] or sl
            return sum(res.links[i][0] for i in known) / len(known)
        if STEPS_SLOT != "separate" and not (outs and sl[0] in {o.id for o in outs}):
            known = [i for i in sl if res.links[i][3] + res.links[i][4] > 0] or sl
            vals = [res.links[i][0] for i in known]
            return min(vals) if STEPS_SLOT == "min" else sum(vals) / len(vals)
        return max(res.links[i][0] for i in sl)                         # a cascade: its best link
    if slot_trace is not None:
        # Keep the scorer's exact grouping, including the primary outcome,
        # combined steps, and the approval exception used by coverage.
        for sl in slots:
            slot_trace.append(dict(
                claim_ids=list(sl), required=any(i in required_ids for i in sl),
                covered_ids=[i for i in sl if i in checked],
                approval_ids=[i for i in sl if f"{i}_established_by_approval" in base.flags],
                state=2 * slot_S(sl) - 1 if any(i in checked for i in sl) else None,
            ))
    # EMPTY_SLOTS = "skip" (v3.7, user 2026-11-09): a slot none of whose links has a counting record is left out of the
    # balance and the support share ("nothing known" is not averaged in; gaps show in coverage and the improvement list)
    sl_used = [sl for sl in slots if any(res.links[i][3] + res.links[i][4] > 0 for i in sl)] if EMPTY_SLOTS == "skip" else slots
    res.support_share = round(sum(max(0.0, 2 * (slot_S(sl) - 0.5)) for sl in sl_used) / len(sl_used), 4) if sl_used else 0.0
    res.chain_state = round(sum(2 * slot_S(sl) - 1 for sl in sl_used) / len(sl_used), 4) if sl_used else 0.0
    if required_ids:
        observed = [2 * slot_S(sl) - 1 for sl in slots if any(i in checked for i in sl)]
        missing = sum(not any(i in checked for i in sl) and any(i in required_ids for i in sl) for sl in slots)
        positive = sum(max(0.0, state) for state in observed)
        negative = sum(min(0.0, state) for state in observed)
        if observed:
            res.chain_state = round(positive / (len(observed) + missing) + negative / len(observed), 4)
    silent = [sl for sl in slots if all(res.links[i][3] + res.links[i][4] == 0 for i in sl)
              and any(by_id.get(i) is not None and by_id[i].no_stance for i in sl)]
    res.silent_share = round(len(silent) / len(slots), 4) if slots else 0.0
    total = 0.0
    total_all = 0.0
    supported = False
    ck = threats.checklist(card) if v34 and THREAT_CHECKLIST else None
    res.checklist = ck
    for alt in card.proposed_alternatives:
        if ck is not None and threats.is_methodological(alt):
            continue                                      # v3.11: methodological threats are judged by the checklist
        cv = (alt_verifications or {}).get(alt.id)
        a_claim = Claim(id=alt.id, subject=alt.subject, relation=alt.relation, object=alt.object, qualifiers=alt.qualifiers,
                        role="premise", source_span="")
        F = side_weight(cv.evidence if cv else [], a_claim, False, fold, v34)
        A = side_weight(cv.counterevidence if cv else [], a_claim, True, fold, v34)
        a = max(0.0, 2 * (link_point(F, A, c) - 0.5))
        d = max(lv.weight("discrimination", alt.on_positive), lv.weight("discrimination", alt.on_negative))
        supported |= a > 0
        total += a * d
        total_all += a
    if v34:                                               # 2026-11-08 (user): I on 0-1, no floor of 1/3
        if ck is not None:                                # v3.11: the checklist counts as one alternative of support 1/2
            total += threats.A_CHECKLIST * ck["share"]
            total_all += threats.A_CHECKLIST
            supported = True
        res.I = round(min(1.0, total / r3.I_CAP), 4) if supported else 0.0
        res.headroom_I = round(min(1.0, total_all / r3.I_CAP), 4) if supported else 0.0
    else:
        res.I = round(1 / 3 + 2 / 3 * min(1.0, total / r3.I_CAP), 4) if supported else round(1 / 3, 4)
    res.V = round(res.P * res.I, 6) if res.gate == "pass" else 0.0
    return res


def _claim_roles(cl: Claim) -> set[str]:
    """Resolve diagnostic roles (background / mechanism / novel_contribution / outcome) for one claim."""
    roles = set(getattr(cl, "chain_roles", None) or [])
    if getattr(cl, "chain_role", None):
        roles.add(cl.chain_role)
    if roles:
        return roles
    if cl.link == "outcome" or cl.role == "outcome":
        roles.add("outcome")
    elif cl.part == "premise" or (cl.role == "premise" and not cl.required_for_balance):
        roles.add("background")
    else:
        roles.add("mechanism")
    if cl.required_for_balance:
        roles.add("novel_contribution")
    return roles


_SPECIES_TAXON_RULES: tuple[tuple[tuple[str, ...], str], ...] = (
    (("human", "homo sapiens", "patient", "adult", "elderly", "older adults", "clinical"), "NCBITaxon:9606"),
    (("mouse", "mice", "mus musculus", "murine", "c57bl", "um-het3"), "NCBITaxon:10090"),
    (("rat", "rats", "rattus", "wistar", "sprague"), "NCBITaxon:10116"),
    (("elegans", "worm", "nematode"), "NCBITaxon:6239"),
    (("drosophila", "fruit fly", "flies"), "NCBITaxon:7227"),
    (("macaque", "rhesus", "primate", "monkey"), "NCBITaxon:9544"),
    (("dog", "canine", "beagle"), "NCBITaxon:9615"),
)

_HUMAN_EVIDENCE_DESIGNS = frozenset({"rct", "non_randomised", "observational", "meta_analysis"})
_PRECLINICAL_EVIDENCE_DESIGNS = frozenset({"animal", "cells"})


def _normalize_species_taxon(raw: Optional[str]) -> Optional[str]:
    if not raw or not str(raw).strip():
        return None
    s = str(raw).strip().lower()
    for keys, taxon in _SPECIES_TAXON_RULES:
        if any(k in s for k in keys):
            return taxon
    return None


def detect_chain_species_seams(
    card: HypothesisCard,
    ver_claims: list[ClaimVerification],
) -> dict:
    """Strictly diagnostic detector for cross-species transfer boundaries across adjacent claims
    in a HypothesisCard chain (never modifies P, I, V, gate, adequacy, or ASPID weights).

    Captures two empirical failure modes observed on real cards (30/164 cards on 2026-12-21):
      1. `internal_species_jump`: claims along the card explicitly span >= 2 distinct species taxa
         (e.g. c0/c1 mouse -> c2 human), with explicit adjacent `claim_transitions`.
      2. `evidence_layer_transitions` & `human_claims_with_preclinical_only_support`: adjacent claims
         whose usable supporting literature comes strictly from different organism layers
         (`animal_or_cells` vs `human_clinical`), even when claim text omits the species qualifier.
    """
    by_id = {cv.id: cv for cv in ver_claims}
    claim_taxa: list[tuple[str, str, Optional[str]]] = []
    evidence_layers: list[tuple[str, str]] = []
    preclin_only_human_claims: list[str] = []

    for cl in card.claims:
        sp_raw = (cl.qualifiers or {}).get("species")
        tax = _normalize_species_taxon(sp_raw)
        if tax:
            claim_taxa.append((cl.id, str(sp_raw), tax))

        cv = by_id.get(cl.id)
        if cv is not None:
            usable_ev = [r for r in cv.evidence if r3.usable(r, "v3")]
            designs = {str(r3.record_design(r) or "") for r in usable_ev}
            has_hum = bool(designs & _HUMAN_EVIDENCE_DESIGNS)
            has_pre = bool(designs & _PRECLINICAL_EVIDENCE_DESIGNS)
            if has_hum and not has_pre:
                evidence_layers.append((cl.id, "human_clinical"))
            elif has_pre and not has_hum:
                evidence_layers.append((cl.id, "preclinical_only"))
                if tax == "NCBITaxon:9606":
                    preclin_only_human_claims.append(cl.id)
            elif has_hum and has_pre:
                evidence_layers.append((cl.id, "mixed"))

    distinct_taxa = sorted({t for _, _, t in claim_taxa})
    claim_transitions: list[dict[str, str]] = []
    for i in range(1, len(claim_taxa)):
        prev_id, prev_sp, prev_tax = claim_taxa[i - 1]
        cur_id, cur_sp, cur_tax = claim_taxa[i]
        if prev_tax != cur_tax:
            claim_transitions.append({
                "from_claim": prev_id,
                "from_species": prev_sp,
                "from_taxon": prev_tax,
                "to_claim": cur_id,
                "to_species": cur_sp,
                "to_taxon": cur_tax,
            })

    ev_transitions: list[dict[str, str]] = []
    for i in range(1, len(evidence_layers)):
        prev_id, prev_layer = evidence_layers[i - 1]
        cur_id, cur_layer = evidence_layers[i]
        if prev_layer != cur_layer and "mixed" not in (prev_layer, cur_layer):
            ev_transitions.append({
                "from_claim": prev_id,
                "from_layer": prev_layer,
                "to_claim": cur_id,
                "to_layer": cur_layer,
            })

    internal_jump = len(distinct_taxa) >= 2
    has_seam = bool(internal_jump or ev_transitions or preclin_only_human_claims)
    return {
        "has_seam": has_seam,
        "internal_species_jump": internal_jump,
        "distinct_taxa": distinct_taxa,
        "claim_transitions": claim_transitions,
        "evidence_layer_transitions": ev_transitions,
        "human_claims_with_preclinical_only_support": preclin_only_human_claims,
    }


def diagnostic_chain_summary(
    card: HypothesisCard,
    ver_claims: list[ClaimVerification],
    res: Optional[V32Result] = None,
) -> dict:
    """Diagnostic slot breakdown (evaluation-calibration-2026-11-25.md section 1 & Implementation item 3):
    - Folds all background links into one gate block (cannot inflate score when background links are added).
    - Reports separate status & strength for mechanism, novel_contribution, and outcome.
    - Explicitly distinguishes 'unchecked' vs 'searched_empty' on empty slots (never a free 1.0).
    Does not change v3.13 evaluate() or ASPID profiles.
    """
    from hyparena.reading.verifier import classify_search_state

    if res is None:
        res = evaluate(card, ver_claims, fold=False, neutral_unverified=True, v34=True, null_power=True, v35=True, v36=True)
    by_id = {cv.id: cv for cv in ver_claims}

    buckets: dict[str, list[Claim]] = {
        "background": [],
        "mechanism": [],
        "novel_contribution": [],
        "outcome": [],
    }
    implicit_ids: list[str] = []
    for cl in card.claims:
        if getattr(cl, "is_implicit", False):
            implicit_ids.append(cl.id)
        for r in _claim_roles(cl):
            if r in buckets:
                buckets[r].append(cl)

    def _summarize_bucket(claims_in_bucket: list[Claim]) -> dict:
        if not claims_in_bucket:
            return {"claim_ids": [], "status": "not_annotated", "min_S": None, "has_contradiction": False}
        ids = [c.id for c in claims_in_bucket]
        s_vals: list[float] = []
        has_contra = False
        states: list[str] = []
        for c in claims_in_bucket:
            cv = by_id.get(c.id)
            st = classify_search_state(cv)
            states.append(st)
            link_vec = res.links.get(c.id)
            if link_vec and (link_vec[3] + link_vec[4] > 0):
                s_vals.append(link_vec[0])
                if link_vec[4] > link_vec[3]:
                    has_contra = True
            elif cv and cv.counterevidence:
                has_contra = True
        if not s_vals:
            if any(st == "searched_empty" for st in states):
                status = "searched_empty"
            else:
                status = "unchecked"
            return {"claim_ids": ids, "status": status, "min_S": None, "has_contradiction": has_contra}
        min_s = round(min(s_vals), 4)
        status = "contradicted" if has_contra and min_s < 0.5 else ("mixed" if has_contra else "supported")
        return {"claim_ids": ids, "status": status, "min_S": min_s, "has_contradiction": has_contra}

    bg = _summarize_bucket(buckets["background"])
    mech = _summarize_bucket(buckets["mechanism"])
    novel = _summarize_bucket(buckets["novel_contribution"])
    out = _summarize_bucket(buckets["outcome"])

    # Gate rule: background can flag a refuted foundation, never boost positive score.
    bg_gate_ok = not bg["has_contradiction"]
    critical_mins = [b["min_S"] for b in (novel, out) if b["min_S"] is not None]
    bottleneck_min_s = round(min(critical_mins), 4) if critical_mins else None
    contradicted_flag = bool(bg["has_contradiction"] or novel["has_contradiction"] or out["has_contradiction"])

    return {
        "background_gate": {**bg, "gate_ok": bg_gate_ok},
        "mechanism": mech,
        "novel_contribution": novel,
        "outcome": out,
        "implicit_transitions": implicit_ids,
        "bottleneck_min_S": bottleneck_min_s,
        "contradicted_flag": contradicted_flag,
        "species_seams": detect_chain_species_seams(card, ver_claims),
    }
