"""Method v4.4 scorer and evaluator (`v4.4`, adopted 2026-12-03).

Core architectural principles (`Method v4.4`):
  1. Hard gate ONLY from proven findings:
     - `gate = 'filtered'` triggers strictly on proven top-design refutations (`refuted_chain`,
       `refuted_background`) or proven irreversible safety risk in living humans (`unsafe_protocol`).
     - Unverified / missing components (`insufficient` readiness, `searched_empty` links) NEVER
       filter a hypothesis out of rankings; instead they incur localized uncertainty fees so
       stronger aspects of a hypothesis still differentiate it.
  2. Relation-to-claim enforcement (`verify_claim/v23` + adjacent mechanism & organismal outcome priors):
     - Applies `verifier.enforce_relation_to_claim(rec, claim)` (preserving `direct_contradiction`
       on prepared between-group records with verbatim quotes, `M6`, and normalizing confirmed
       different-outcome `insufficient` findings to `related`).
     - Intermediate `mechanism` claims admit verified `relation_to_claim == 'related'` supporting
       records at `0.5x` adjacent context without demoting novelty `N`.
     - `outcome` claims additionally admit verified intact-organism `related` prior trials
       (excluding cell/slice/review records, upstream-duplicated papers, and AE-only safety quotes)
       at `0.5x` adjacent context (`context_v34`) AND pass them to `novelty_v34` so prior trials in
       adjacent cohorts/species/classes map accurately to `new_context` / `translation` / `analog`.
     - Cohort/trial IDs (`cohort_or_trial_id`) fold repeat/secondary reports of the same cohort into
       one independent source (`rules_v32.group_key`).
  3. Smoothed deduplicated informativeness (`I_trial`) & decoupled operational feasibility (`v4.3`):
     - `I` uses `alternatives_v3.trial_informativeness` (`I_trial = Σ(a_g·d_g) / (Σ a_g + 0.50)` over
       deduplicated Top-3 discriminated groups plus all open competitors, with `i_unassessed=True` when
       no supported alternative exists and `strongest_open_competitor` surfaced explicitly; threat
       checklist remains diagnostic without additive credit to `I`).
     - `feasibility` uses `v3_extra.operational_feasibility` (removing the bare `n_score` bonus,
       applying a non-double-counted multi-arm control burden `0.90x` for 3 arms / `0.82x` for 4+ arms,
       and reporting statistical precision separately via the 4-tier `precision_diagnostic` waterfall).
     - Localized uncertainty fees on `I`, `feasibility`, and `novelty` remain active (`0.5x` / `0.75x`
       translational fees, `0.25x` / `0.5x` readiness fees, `cap_novelty_v4`, `PRECLINICAL_SCALE_FEE = 0.5`,
       and `READINESS_FLOOR_MULT = 0.5`). Pass `v42_compat=True` to reproduce exact Method v4.2 baseline scores.
"""
from __future__ import annotations

import copy
import re
from dataclasses import asdict, dataclass, field
from typing import Optional

from hyparena import METHOD_V4_VERSION
from hyparena.alternatives import alternatives_v3, threats
from hyparena.card.models import Claim, ClaimVerification, EvidenceRecord, HypothesisCard, ProposedAlternative
from hyparena.novelty.novelty_v34 import novelty as _novelty_v34
from hyparena.reading import implementation as impl_mod, verifier
from hyparena.scoring import applicability, participants, rules_v3 as r3, rules_v32 as r32, v3_extra

TRANSLATIONAL_PREREQ_I_FACTOR = 0.5
EX_VIVO_PREREQ_I_FACTOR = 0.75
UNCLEAR_SCOPE_I_FACTOR = 0.5
UNOBTAINABLE_MODEL_I_FACTOR = 0.25
UNVALIDATED_COMPONENT_I_FACTOR = 0.5

_EFFICACY_CUES = (
    "improv", "reduc", "increas", "decreas", "enhanc", "restor", "lower", "rais",
    "change", "score", "threshold", "visual", "walk", "memory", "pain", "urgency", "fatigue",
)


@dataclass
class V4Result:
    method_version: str = METHOD_V4_VERSION
    gate: str = "pass"
    gate_reason: str = ""
    P: float = 0.0
    P_lo: float = 0.0
    P_hi: float = 0.0
    I: float = 0.0
    raw_I: float = 0.0
    headroom_I: Optional[float] = None
    V: float = 0.0
    scope: str = "local"
    chain_state: float = 0.0
    support_share: float = 0.0
    coverage: float = 0.0
    coverage_counts: Optional[tuple[int, int]] = None
    weakest: str = ""
    links: dict[str, list[float]] = field(default_factory=dict)
    chain_summary: dict = field(default_factory=dict)
    checklist: Optional[dict] = None
    worst_domain_risk: str = "unknown"
    resource_tier: Optional[str] = None
    feasibility: float = 0.0
    execution_readiness: dict = field(default_factory=dict)
    routed_contradicting_alt_pmids: dict[str, list[str]] = field(default_factory=dict)
    trial_informativeness: Optional[dict] = None
    precision_diagnostic: Optional[dict] = None
    operational_feasibility: Optional[dict] = None
    i_unassessed: bool = False

    def as_dict(self) -> dict:
        return asdict(self)


def _is_pure_background(cl: Claim) -> bool:
    roles = set(getattr(cl, "chain_roles", None) or [])
    if getattr(cl, "chain_role", None):
        roles.add(cl.chain_role)
    if roles:
        return roles == {"background"}
    return cl.part == "premise"


def _is_intermediate_mechanism(cl: Claim) -> bool:
    """True when `cl` is an intermediate causal mechanism step (not background, novel_contribution, or outcome)."""
    if _is_pure_background(cl):
        return False
    if cl.role == "outcome" or cl.link == "outcome":
        return False
    roles = r32._claim_roles(cl)
    if "outcome" in roles or "novel_contribution" in roles:
        return False
    return ("mechanism" in roles) or (cl.role == "mechanism")


_INCREASE_RELATIONS = frozenset({
    "extends_lifespan_in", "slows_aging_in", "improves_healthspan_in",
    "activates", "increases_expression", "promotes",
})
_DECREASE_RELATIONS = frozenset({
    "shortens_lifespan_in", "inhibits", "decreases_expression", "suppresses",
})


def _expected_claim_direction(claim: Claim) -> Optional[str]:
    """Return `'increase'`, `'decrease'`, `'no_effect'`, or `None` (undirected) from a claim's qualifiers/relation."""
    qdir = str((claim.qualifiers or {}).get("direction") or "").strip().lower()
    if qdir in ("increase", "increases", "up", "higher", "positive", "improve", "improves", "extend", "extends", "activate", "activates"):
        return "increase"
    if qdir in ("decrease", "decreases", "down", "lower", "negative", "reduce", "reduces", "shorten", "shortens", "inhibit", "inhibits", "suppress", "suppresses"):
        return "decrease"
    if qdir in ("no_effect", "none", "null", "unchanged"):
        return "no_effect"
    if claim.relation == "no_lifespan_effect_in":
        return "no_effect"
    if claim.relation in _INCREASE_RELATIONS:
        return "increase"
    if claim.relation in _DECREASE_RELATIONS:
        return "decrease"
    return None


def _related_effect_supports_claim(rec: EvidenceRecord, claim: Claim) -> bool:
    """True when a `related` finding stored in `cv.no_stance` by verifier v23/v24 has a non-null effect
    strictly aligned with the claim's explicit expected polarity (`increase` or `decrease`). Never promotes
    `no_effect`, `unknown`, opposite-direction rows, or undirected claims without an explicit direction.
    """
    if rec.relation_to_claim != "related":
        return False
    if rec.quote_role != "finding":
        return False
    eff = str(rec.effect or "unknown").strip().lower()
    if eff not in ("increase", "decrease"):
        return False
    if "direction_mismatch" in (rec.flags or []):
        return False
    expected = _expected_claim_direction(claim)
    if expected not in ("increase", "decrease"):
        return False
    return eff == expected


def _is_organismal_outcome_prior(rec: EvidenceRecord, upstream_pmids: set[str]) -> bool:
    """True when a `related` supporting record on an `outcome` claim represents an intact-organism
    clinical or animal outcome trial (e.g. same drug in a broader cohort or same-class trial) rather
    than an upstream cell/slice assay, review, or adverse-event-only safety note.
    """
    if rec.record_id in upstream_pmids:
        return False
    if rec.system in ("ex_vivo", "in_vitro") or r3.record_design(rec) in ("cells", "review", "other"):
        return False
    if rec.outcome_match == "other":
        return False
    im = (rec.qualifiers_match or {}).get("intervention_match")
    if im not in ("exact", "dose_differs", "regimen_differs", "class", "same_class", "related_compound"):
        return False
    ql = rec.quote.casefold().strip()
    if rec.quote_role != "finding" or not ql or re.match(
        r"^(?:background|rationale|objectives?|methods?|aims?)\s*:|^eligible participants were randomly allocated", ql
    ):
        return False
    if re.fullmatch(r".+ was used as the (?:primary|secondary) [\w -]*outcome[.]?", ql):
        return False
    if "adverse event" in ql and not any(w in ql for w in _EFFICACY_CUES):
        return False
    return True


_BG_NULL_PHRASE_RE = re.compile(
    r"\b(?:significantly\s+worsened|worsened\s+the\s+change|no\s+evidence\s+of\s+improvement"
    r"|failed\s+to\s+improve|did\s+not\s+(?:significantly\s+)?improve|no\s+significant\s+effects?\s+of)\b",
    re.I,
)
_BG_PLACEBO_OR_HARM_RE = re.compile(
    r"\b(?:placebo|sham|usual\s+care|standard\s+care|significantly\s+worsened|worsened\s+the\s+change)\b",
    re.I,
)
_BG_HEALTHY_CONTROL_RE = re.compile(
    r"\b(?:uninjured|basal\s+vascular\s+tone|healthy\s+(?:human\s+)?(?:forearms?|volunteers?|controls?))\b",
    re.I,
)
_BG_INTERVENTION_STOP = frozenset({
    "oral", "with", "without", "from", "into", "after", "before", "during", "over", "under",
    "human", "older", "adult", "adults", "aged", "years", "chronic", "acute", "single", "dose",
    "daily", "twice", "weeks", "days", "month", "months", "first", "early", "late", "local",
    "adjunctive", "selective", "therapeutic", "consistent", "delayed", "real", "time", "based",
    "added", "usual", "care", "study", "trial", "treatment", "therapy", "intervention", "active",
    "stimulation", "modulation", "modulator", "inhibitor", "activator", "blocker", "agonist",
    "antagonist", "infusion", "administration", "channel", "receptor", "current", "field",
})


def _intervention_tokens(card: HypothesisCard) -> set[str]:
    tokens: set[str] = set()
    for item in (card.pico.intervention or []):
        lbl = getattr(item, "label", "") or ""
        for w in re.findall(r"[a-zA-Z][a-zA-Z0-9-]{3,}", lbl.lower()):
            if w not in _BG_INTERVENTION_STOP:
                tokens.add(w)
    return tokens


def _population_looks_clinical(card: HypothesisCard) -> bool:
    pop = f"{getattr(card.pico.population, 'label', '')} {getattr(card.pico.population, 'condition', '')}".lower()
    return bool(re.search(
        r"\b(?:disease|failure|hfpef|ulcer|neuropathy|ischemia|reperfusion|sarcopenia|hypertension"
        r"|sclerosis|als|infarct|tachycardia|vestibul|hypofunction|cough|oedema|edema|bladder|injury|wound|mci)\b",
        pop,
    ))


def _d6_target(outcomes: list[Claim], rec: EvidenceRecord) -> Optional[Claim]:
    """With several endpoints, require one literal measure match and no unknown rival."""
    def measure(text: str) -> str:
        value = " ".join(text.casefold().split())
        return "" if value in ("unknown", "n/a", "?") else value

    reported = measure(rec.outcome_measure)
    measures = [measure(c.qualifiers.get("measure", "")) for c in outcomes]
    if not reported or not all(measures) or measures.count(reported) != 1:
        return None
    return outcomes[measures.index(reported)]


def _route_background_null_trials_to_outcome(
    c4: HypothesisCard,
    cvs4: list[ClaimVerification],
    *,
    result_refs: bool = False,
    checks: Optional[applicability.Checks] = None,
) -> list[str]:
    """Route null/harmful between-group placebo/sham/worsening human RCTs hidden in pure `background`
    claims to the target `outcome` claim's `counterevidence` as `related` (0.5x adjacent weight; never
    triggering hard `gate='filtered'`). Prevents the premise-framing loophole (`D6`, e.g. framing
    failed prior RCTs of the same drug/disease solely as `background` premise support).
    """
    outcome_claims = [cl for cl in c4.claims if not _is_pure_background(cl) and (cl.role == "outcome" or cl.link == "outcome")]
    if not outcome_claims:
        return []
    # Historical policies keep their original first-outcome route.
    targets = {}
    outcome_ids = {c.id for c in outcome_claims}
    for cv in cvs4:
        if cv.id in outcome_ids:
            targets.setdefault(cv.id, cv)
    multi = checks is not None and len(outcome_claims) > 1
    if not multi and outcome_claims[0].id not in targets:
        return []
    int_tokens = _intervention_tokens(c4)
    if not int_tokens:
        return []
    clinical_pop = _population_looks_clinical(c4)
    by_id = {cl.id: cl for cl in c4.claims}
    def source_key(r):
        return participants.reference(r) if result_refs else r.record_id

    seen = {cid: {source_key(r) for r in cv.evidence + cv.counterevidence}
            for cid, cv in targets.items()}
    routed: list[str] = []

    if checks is not None:
        # Admission visits each verification once, in the original snapshot
        # order. Keep that order for D6 ties and provenance across retries.
        order = {cid: i for i, cid in enumerate(checks.admitted)}
        cvs4 = sorted(cvs4, key=lambda cv: (order.get(cv.id, len(order)), cv.id))

    for cv in cvs4:
        cl = by_id.get(cv.id)
        if cl is None or not _is_pure_background(cl):
            continue
        for index, rec in enumerate(cv.evidence):
            origin = (cv.id, index)
            # Preserve single-target diagnostics, including early species rejections.
            if not multi and checks is not None and applicability.species_mismatch(rec, outcome_claims[0]):
                checks.reject_route(origin, outcome_claims[0], rec, "species_mismatch")
                continue
            if r3.record_design(rec) not in ("rct", "meta_analysis"):
                continue
            if rec.quote_role != "finding" or rec.comparison != "between_groups":
                continue
            blob = f"{rec.actual_contrast or ''} {rec.actual_outcome or ''} {rec.quote or ''}"
            if not _BG_PLACEBO_OR_HARM_RE.search(blob):
                continue
            is_null_or_harm = (rec.effect_class == "none") or bool(_BG_NULL_PHRASE_RE.search(rec.quote or ""))
            if not is_null_or_harm:
                continue
            blob_l = blob.lower()
            if not any(tok in blob_l for tok in int_tokens):
                continue
            if clinical_pop and _BG_HEALTHY_CONTROL_RE.search(blob_l) and not re.search(r"\b(?:after\s+i/r|post-?ischemi|hfpef|ulcer|patient)\b", blob_l):
                continue
            target = _d6_target(outcome_claims, rec) if multi else outcome_claims[0]
            if target is None:
                checks.reject_route(origin, cl, rec, "ambiguous_target", candidates=sorted(c.id for c in outcome_claims))
                continue
            target_cv = targets.get(target.id)
            if target_cv is None:
                if checks is not None:
                    checks.reject_route(origin, cl, rec, "missing_target_verification", target_id=target.id)
                continue
            if multi and applicability.species_mismatch(rec, target):
                checks.reject_route(origin, target, rec, "species_mismatch")
                continue
            if source_key(rec) in seen[target.id]:
                continue
            routed_rec = rec.model_copy(update={
                "relation_to_claim": "related",
                "flags": list(dict.fromkeys([*(rec.flags or []), "routed_from_background_null"])),
            })
            if result_refs or checks is not None:
                routed_rec._routed_from_background = True
            target_cv.counterevidence.append(routed_rec)
            if checks is not None:
                checks.routed[target.id] += 1
            seen[target.id].add(source_key(rec))
            routed.append(rec.record_id.replace("PMID:", "").strip())
    return routed


def _filter_records_v4(
    recs: list[EvidenceRecord],
    claim: Claim,
    *,
    against: bool,
    upstream_pmids: Optional[set[str]] = None,
    allow_related_counterevidence: bool = True,
) -> list[EvidenceRecord]:
    out: list[EvidenceRecord] = []
    allow_related = (not against) or allow_related_counterevidence
    is_mech = allow_related and _is_intermediate_mechanism(claim)
    is_out = allow_related and (claim.role == "outcome" or claim.link == "outcome")
    up_set = upstream_pmids or set()
    for rec in recs:
        guarded = verifier.enforce_relation_to_claim(rec, claim)
        rel = guarded.relation_to_claim
        if rel is None:
            out.append(guarded)
        elif not against and rel == "direct_support":
            out.append(guarded)
        elif against and rel == "direct_contradiction":
            out.append(guarded)
        elif is_mech and rel == "related":
            im = (guarded.qualifiers_match or {}).get("intervention_match")
            if (
                guarded.quote_role == "finding"
                and im not in ("no", "different", "none", "other")
                and guarded.outcome_match != "other"
                and "direct_outcome_mismatch" not in guarded.flags
            ):
                out.append(guarded)
        elif is_out and rel == "related":
            if _is_organismal_outcome_prior(guarded, up_set):
                out.append(guarded)
    return out


def has_unobtainable_model(implementation: Optional[dict]) -> bool:
    if not isinstance(implementation, dict) or not implementation.get("component_checks"):
        return False
    return any(
        isinstance(cc, dict)
        and str(cc.get("component") or "").lower() in ("population_or_model", "system_or_population_fit")
        and str(cc.get("evidence_status") or "").lower() == "insufficient"
        for cc in implementation["component_checks"]
    )


def novelty_verifications_v4(
    card: HypothesisCard, raw: list[ClaimVerification], prepared: list[ClaimVerification],
) -> list[ClaimVerification]:
    """Recover organismal outcome priors for novelty only, on both sides of the comparison."""
    outcomes = {c.id for c in card.claims if c.role == "outcome" or c.link == "outcome"}
    by_id = {cv.id: cv for cv in raw}
    result = []
    for cv in prepared:
        if cv.id not in outcomes or cv.id not in by_id:
            result.append(cv)
            continue
        original = by_id[cv.id]

        def eligible(records, candidates):
            existing = {r.record_id for r in records}
            return [*records, *(r for r in candidates if r.record_id not in existing
                                and r.relation_to_claim == "related" and _is_organismal_outcome_prior(r, set()))]

        result.append(cv.model_copy(update={
            "evidence": eligible(cv.evidence, original.evidence),
            "counterevidence": eligible(cv.counterevidence, original.counterevidence),
        }))
    return result


def cap_novelty_v4(
    card_v4: HypothesisCard,
    cvs_v4: list[ClaimVerification],
    base_v32: Optional[r32.V32Result] = None,
    *,
    implementation: Optional[dict] = None,
    absence: Optional[dict] = None,
    paper_outcomes: Optional[list[dict]] = None,
) -> Optional[str]:
    """Compute Method v4.2 novelty `N`, capping `new_link -> new_combination` when the experimental
    model/population itself is unverified (`population_or_model == 'insufficient'`).
    """
    nov = _novelty_v34(card_v4, cvs_v4, base_v32, absence=absence, paper_outcomes=paper_outcomes)
    if nov == "new_link" and has_unobtainable_model(implementation):
        return "new_combination"
    return nov


def _align_informativeness_v42(
    raw_i: float,
    card_raw: HypothesisCard,
    card_v4: HypothesisCard,
    implementation: Optional[dict] = None,
    source_text: str = "",
) -> float:
    """Apply translational scope and readiness uncertainty fees to `I` (`Method v4.4`)."""
    i_val = raw_i
    human_cl = v3_extra.claim_is_human_organismal(card_raw, source_text)
    ex_vivo = v3_extra.is_human_ex_vivo(card_v4, implementation)
    sys_name = str(card_v4.decisive_experiment.system or "unknown").lower()
    t_scope = getattr(card_v4.decisive_experiment, "tested_scope", None)

    if human_cl and sys_name not in ("human", "unknown"):
        i_val = round(i_val * TRANSLATIONAL_PREREQ_I_FACTOR, 4)
    elif human_cl and ex_vivo and t_scope == "prerequisite":
        i_val = round(i_val * EX_VIVO_PREREQ_I_FACTOR, 4)
    elif t_scope == "unclear":
        i_val = round(i_val * UNCLEAR_SCOPE_I_FACTOR, 4)

    if isinstance(implementation, dict) and implementation.get("component_checks"):
        min_r = float(
            implementation.get("min_readiness_score")
            if implementation.get("min_readiness_score") is not None
            else 1.0
        )
        if has_unobtainable_model(implementation):
            i_val = round(i_val * UNOBTAINABLE_MODEL_I_FACTOR, 4)
        elif min_r <= 0.0:
            i_val = round(i_val * UNVALIDATED_COMPONENT_I_FACTOR, 4)
    return i_val


def remove_overlapping_reviews(cv: ClaimVerification) -> int:
    """Existing v5 design-based heuristic, applied in place to a private copy."""
    designs = {r.design for r in cv.evidence + cv.counterevidence}
    drop = set()
    if designs & {"rct", "non_randomised", "observational", "animal", "cells"}:
        drop.add("review")
    if "rct" in designs:
        drop.add("meta_analysis")
    before = len(cv.evidence) + len(cv.counterevidence)
    cv.evidence = [r for r in cv.evidence if r.design not in drop]
    cv.counterevidence = [r for r in cv.counterevidence if r.design not in drop]
    return before - len(cv.evidence) - len(cv.counterevidence)


def prepare_for_v4(
    card: HypothesisCard,
    ver_claims: list[ClaimVerification],
    alt_verifications: Optional[dict[str, ClaimVerification]] = None,
    *,
    experiment_text: str = "",
    use_precision_diagnostic_for_null: bool = False,
    allow_related_counterevidence: bool = True,
    reduction: Optional[participants.Reduction] = None,
    checks: Optional[applicability.Checks] = None,
) -> tuple[HypothesisCard, list[ClaimVerification], dict[str, ClaimVerification], dict[str, list[str]], bool]:
    """Return deep-copied `(card_v4, ver_claims_v4, alt_ver_v4, routed_alt_pmids, bg_refuted)` with all v4
    deterministic guards applied, without mutating caller inputs.
    """
    c4 = copy.deepcopy(card)
    by_claim_id = {c.id: c for c in c4.claims}

    if checks is not None:
        ver_claims = [
            checks.apply(cv, cl, _expected_claim_direction(cl)) if (cl := by_claim_id.get(cv.id)) else cv
            for cv in ver_claims
        ]

    upstream_pmids = {
        r.record_id
        for cv in ver_claims
        for cl in [by_claim_id.get(cv.id)]
        if cl is not None and not _is_pure_background(cl) and cl.role != "outcome" and cl.link != "outcome"
        for r in (cv.evidence + cv.counterevidence)
    }

    # 1. Enforce v23 relation_to_claim guard on every claim verification, and recover polarity-matching
    #    `related` mechanism/organismal-outcome findings from `cv.no_stance` (where verifier v23/v24 places
    #    all `related` rows) so `rules_v32.context_v34`'s adjacent-analog weighting is active on live runs.
    cvs4: list[ClaimVerification] = []
    for cv in ver_claims:
        cv_copy = copy.deepcopy(cv)
        cl = by_claim_id.get(cv_copy.id) or cv_copy.claim or Claim(
            id=cv_copy.id, subject="intervention", relation="other", object="outcome"
        )
        direct_ev = _filter_records_v4(
            cv_copy.evidence,
            cl,
            against=False,
            upstream_pmids=upstream_pmids,
            allow_related_counterevidence=allow_related_counterevidence,
        )
        direct_ce = _filter_records_v4(
            cv_copy.counterevidence,
            cl,
            against=True,
            upstream_pmids=upstream_pmids,
            allow_related_counterevidence=allow_related_counterevidence,
        )
        seen_ids = {r.record_id for r in direct_ev} | {r.record_id for r in direct_ce}
        related_candidates = [
            r for r in (cv_copy.no_stance or [])
            if r.record_id not in seen_ids and _related_effect_supports_claim(r, cl)
        ]
        promoted_related = (
            _filter_records_v4(related_candidates, cl, against=False, upstream_pmids=upstream_pmids)
            if related_candidates else []
        )
        cv_copy.evidence = direct_ev + promoted_related
        cv_copy.counterevidence = direct_ce
        if checks is not None:
            checks.admitted[cl.id] = len(cv_copy.evidence) + len(cv_copy.counterevidence)
            checks.stage_filtered[cl.id] = len(cv.evidence) + len(cv.counterevidence) - checks.admitted[cl.id]
            if _is_pure_background(cl):
                checks.dropped_reviews += remove_overlapping_reviews(cv_copy)
        if reduction is not None and _is_pure_background(cl):
            cv_copy = reduction.reduce(cv_copy)
        cvs4.append(cv_copy)

    # 2. Fold pure background claims into a single gate check, ensure novel_contribution claims are required,
    #    and enforce the human outcome bridge when a human claim proposes a non-human experiment
    bg_refuted = False
    cross_species_human = (
        v3_extra.claim_is_human_organismal(card, experiment_text)
        and str(c4.decisive_experiment.system or "unknown").lower() not in ("human", "unknown")
    )
    cv_map = {cv.id: cv for cv in cvs4}
    with r32.method(v36=True):
        for cl in c4.claims:
            roles = r32._claim_roles(cl)
            if _is_pure_background(cl):
                cl.required_for_balance = False
                cv = cv_map.get(cl.id)
                if cv is not None:
                    f_w = r32.side_weight([r for r in cv.evidence if r._gate_eligible], cl, False, True, True)
                    a_w = r32.side_weight([r for r in cv.counterevidence if r._gate_eligible], cl, True, True, True)
                    s_pt = r32.link_point(f_w, a_w)
                    if a_w > f_w and s_pt <= 0.25:
                        bg_refuted = True
                cl.part = "premise"
                cl.link = None
            else:
                if "novel_contribution" in roles:
                    cl.required_for_balance = True
                if cross_species_human and (cl.role == "outcome" or cl.link == "outcome"):
                    cl.required_for_balance = True

    # 3. Ground competing alternatives against experiment_text & screen contradicting support_pmids
    exp_txt = experiment_text or c4.decisive_experiment.span or ""
    prec_status = getattr(c4.decisive_experiment, "precision_status", None) or (
        "stated_for_contrast" if (c4.decisive_experiment.precision_basis or "").strip() else "missing"
    )
    prec_null_ok: Optional[bool] = None
    prec_pseudo = False
    if use_precision_diagnostic_for_null:
        _pd = v3_extra.precision_diagnostic(c4, experiment_text=exp_txt)
        prec_null_ok = bool(_pd.get("null_inference_supported"))
        prec_pseudo = bool(_pd.get("pseudoreplication_risk"))
    alt_ver4 = copy.deepcopy(alt_verifications or {})
    routed_pmids: dict[str, list[str]] = {}
    bg_contra_routed = _route_background_null_trials_to_outcome(c4, cvs4, result_refs=reduction is not None, checks=checks)
    if bg_contra_routed:
        routed_pmids["background_null"] = bg_contra_routed
    if reduction is not None:
        # A D6 copy has to meet the other readings of its target before voting.
        cvs4 = [cv if cv.id in by_claim_id and _is_pure_background(by_claim_id[cv.id])
                else reduction.reduce(cv) for cv in cvs4]
    grounded_alts: list[ProposedAlternative] = []
    for alt in c4.proposed_alternatives:
        scr = alternatives_v3.screen_contradicting_pmids(
            alt.model_dump(), cvs4, canonical_pmids=checks is not None
        )
        if scr["should_route_to_counterevidence"]:
            routed_pmids[alt.id] = scr["contradicting_pmids"]
            if alt.id in alt_ver4:
                cv = alt_ver4[alt.id]
                if checks is not None:
                    bad_ids = set(scr["contradicting_pmids"])
                    cv.evidence = [r for r in cv.evidence
                                   if alternatives_v3.publication_id(r.record_id, source=r.source) not in bad_ids]
                else:
                    bad_set = {f"PMID:{p}" for p in scr["contradicting_pmids"]}
                    cv.evidence = [r for r in cv.evidence if r.record_id not in bad_set]
        if alt.discrimination_version in ("v4", "v5") or exp_txt:
            raw_d = alt.model_dump()
            if alt.discrimination_version in ("v4", "v5") or alt.control_span or alt.target_engagement_span or alt.loophole:
                if not alt.loophole_ruled_out_why and alt.discrimination_version not in ("v4", "v5") and not alt.loophole:
                    raw_d.setdefault("loophole_ruled_out_why", "addressed by explicit control_span" if alt.control_span else "")
                g_d = alternatives_v3.ground_discrimination_v4(
                    raw_d,
                    exp_txt,
                    precision_status=prec_status,
                    null_inference_supported=prec_null_ok,
                    pseudoreplication_risk=prec_pseudo,
                )
                alt = ProposedAlternative.model_validate(g_d)
        grounded_alts.append(alt)
    c4.proposed_alternatives = grounded_alts

    if reduction is not None:
        alt_ver4 = {name: reduction.reduce(cv) for name, cv in alt_ver4.items()}
    return c4, cvs4, alt_ver4, routed_pmids, bg_refuted


def evaluate(
    card: HypothesisCard,
    ver_claims: list[ClaimVerification],
    alt_verifications: Optional[dict[str, ClaimVerification]] = None,
    *,
    implementation: Optional[dict] = None,
    as_of: str = "",
    experiment_text: str = "",
    use_i_trial: bool = True,
    use_operational_feasibility: bool = True,
    candidate_v43: bool = False,
    v42_compat: bool = False,
) -> V4Result:
    """Evaluate one hypothesis under Method v4.3 (`V4Result`), using smoothed deduplicated `I_trial`
    and `operational_feasibility` by default alongside full diagnostics (`trial_informativeness`,
    `precision_diagnostic`, `operational_feasibility`).

    Pass `v42_compat=True` to reproduce the frozen Method v4.2 baseline (`base.I` + legacy `v3_extra.feasibility`).
    """
    if v42_compat:
        use_i_trial = False
        use_operational_feasibility = False
    elif candidate_v43:
        use_i_trial = True
        use_operational_feasibility = True

    exp_txt_for_guard = experiment_text or card.decisive_experiment.span or ""
    impl_eff = (
        implementation
        if v42_compat
        else impl_mod.apply_pilot_placeholder_guard(implementation, exp_txt_for_guard)
    )

    c4, cvs4, alt_ver4, routed_pmids, bg_refuted = prepare_for_v4(
        card,
        ver_claims,
        alt_verifications,
        experiment_text=experiment_text,
        allow_related_counterevidence=False,
    )
    base = r32.evaluate(c4, cvs4, alt_ver4, v36=True)
    gate = base.gate
    gate_reason = "" if gate == "pass" else "refuted_chain"
    if bg_refuted and gate == "pass":
        gate = "filtered"
        gate_reason = "refuted_background"

    sys_name = str(c4.decisive_experiment.system or "").lower()
    ex_vivo = v3_extra.is_human_ex_vivo(c4, impl_eff)
    s_flags = v3_extra.collect_safety_flags(c4, impl_eff)
    if gate == "pass" and sys_name == "human" and not ex_vivo and "irreversible_no_ltfu" in s_flags:
        gate = "filtered"
        gate_reason = "unsafe_protocol"

    trial_info = alternatives_v3.trial_informativeness(c4, alt_ver4, implementation=impl_eff)
    i_unassessed = bool(use_i_trial and trial_info["I_trial"] is None)
    raw_i = (
        (float(trial_info["I_trial"]) if trial_info["I_trial"] is not None else 0.0)
        if use_i_trial
        else base.I
    )
    aligned_i = _align_informativeness_v42(
        raw_i, card, c4, implementation=impl_eff, source_text=experiment_text
    )

    orig_card_copy = copy.deepcopy(card)
    cross_species_human = v3_extra.claim_is_human_organismal(card, experiment_text) and sys_name not in ("human", "unknown")
    for cl in orig_card_copy.claims:
        if not _is_pure_background(cl):
            if "novel_contribution" in r32._claim_roles(cl):
                cl.required_for_balance = True
            if cross_species_human and (cl.role == "outcome" or cl.link == "outcome"):
                cl.required_for_balance = True
    chain_sum = r32.diagnostic_chain_summary(orig_card_copy, cvs4, res=base)
    if bg_refuted:
        chain_sum["background_gate"]["gate_ok"] = False

    ck_diag = threats.checklist_diagnostic(c4, parse_preclinical=True)
    feas_diag = v3_extra.feasibility_diagnostic(c4, as_of, impl_eff)
    raw_r_sc = feas_diag["execution_readiness"]["readiness_score"]
    raw_r_rsn = feas_diag["execution_readiness"]["readiness_reason"]
    op_feas = v3_extra.operational_feasibility(
        c4,
        as_of,
        impl_eff,
        claim_aligned=True,
        experiment_text=experiment_text,
        offline_readiness=(raw_r_sc, raw_r_rsn),
    )
    feas_score = (
        op_feas["score"]
        if use_operational_feasibility
        else v3_extra.feasibility(
            c4, as_of, impl_eff, claim_aligned=True, experiment_text=experiment_text
        )
    )
    r_sc, r_rsn = v3_extra.safety_readiness_cap(
        c4,
        raw_r_sc,
        raw_r_rsn,
        impl_eff,
        experiment_text,
    )
    feas_diag["execution_readiness"]["readiness_score"] = round(r_sc, 3) if r_sc is not None else None
    feas_diag["execution_readiness"]["readiness_reason"] = r_rsn

    return V4Result(
        method_version=METHOD_V4_VERSION,
        gate=gate,
        gate_reason=gate_reason,
        P=base.P,
        P_lo=base.P_lo,
        P_hi=base.P_hi,
        I=aligned_i,
        raw_I=raw_i,
        headroom_I=base.headroom_I,
        V=round(base.P * aligned_i, 6) if gate == "pass" else 0.0,
        scope=base.scope,
        chain_state=base.chain_state,
        support_share=base.support_share,
        coverage=base.coverage,
        coverage_counts=base.coverage_counts,
        weakest=base.weakest,
        links=base.links,
        chain_summary=chain_sum,
        checklist=ck_diag,
        worst_domain_risk=ck_diag.get("worst_domain_risk", "unknown"),
        resource_tier=feas_diag["resource_tier"],
        feasibility=feas_score,
        execution_readiness=feas_diag["execution_readiness"],
        routed_contradicting_alt_pmids=routed_pmids,
        trial_informativeness=trial_info,
        precision_diagnostic=op_feas["precision"],
        operational_feasibility=op_feas,
        i_unassessed=i_unassessed,
    )
