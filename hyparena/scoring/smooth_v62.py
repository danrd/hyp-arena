"""Opt-in v6.2 smooth monotone scoring prototype (`smooth_v62_proto`, J-P1..J-P3).

Strictly isolated from production `rules_v5.evaluate` (`legacy`, `identity_only`, `participants`, `v62a`).
Addresses the jump inventory `J1-J16` and the separate `(mu, u)` value/uncertainty model documented in
`docs/spec/method-evolution.md#v62-jumps` and frozen in `specs/scoring/v62-score-jumps-2026-12-30.yaml`:
  - Class A (`J1`, `J3-J6`): no design-based dropping of meta-analyses/reviews; monotone alternative
    fallback; unknowns never treated as `exact`, optimistic, or zero-guard penalties; no double penalty
    for `readiness == 0.0`.
  - Class B (`J2`, `J7-J13`): monotone uncovered-slot prior (`0.0`); continuous effect curve without
    binary `SMD=0.35` / `RR=1.33` cliffs; symmetric precision curve for positive and negative findings;
    explicit CI + `delta` gate (no 1-participant `N=96->97` or background weight cliff); smooth MDE in
    `adequacy`; smooth `scope`; smooth `novelty_v52` maturity; linear `readiness` without `x0.5` cliff.
  - Class C (`J14-J16`): preserves `unsafe_protocol`, translational/applicability separation, and
    proven structural flaws (`no_control_arm`, `pseudoreplication_risk`, `violated` threats).
  - `(mu, u)` uncertainty: every axis exposes midpoint `mu`, admissible interval `[lo, hi]`, and
    four explicit uncertainty components (`u_criterion`, `u_search`, `u_inputs`, `u_dispersion`),
    consumed natively as intervals by `hyparena.scoring.aspid.aggregate`.
"""
from __future__ import annotations

import copy
import math
from dataclasses import asdict, dataclass, field
from typing import Any, Optional

from hyparena.alternatives import alternatives_v3, threats
from hyparena.card.models import Claim, ClaimVerification, EvidenceRecord, HypothesisCard
from hyparena.novelty.novelty_v52 import (
    _COND_GAP_INT,
    _FAC_GAP_INT,
    _SYS_GAP_INT,
    translational_gap,
)
from hyparena.reading import effect_class as ec, implementation as impl_mod, review_kind, verifier
from hyparena.scoring import (
    applicability,
    aspid,
    aspid_v3,
    interval_claim,
    rules_v3 as r3,
    rules_v32 as r32,
    rules_v4,
    study_identity,
    v3_extra,
    v3_levels as lv,
)

POLICY = "smooth_v62_proto"
VERSION = "v6.2-smooth-proto"

_VERBAL_EFFECT_ANCHORS: dict[str, tuple[float, float, float, float]] = {
    # (mu, lo, hi, u_criterion)
    "none": (0.25, 0.25, 0.35, 0.20),
    "small": (0.45, 0.35, 0.55, 0.30),
    "medium": (0.65, 0.55, 0.75, 0.30),
    "large": (0.85, 0.75, 0.95, 0.30),
    "present": (0.60, 0.40, 0.80, 0.45),
    "unclear": (0.45, 0.25, 0.85, 0.60),
}

_DESIGN_WEIGHTS_CLINICAL: dict[str, float] = {
    "rct": 1.0,
    "meta_analysis": 1.0,
    "non_randomised": 0.60,
    "observational": 0.50,
    "review": 0.30,
    "animal": 0.25,
    "cells": 0.20,
    "other": 0.20,
    "unknown": 0.20,
}

_UNRELATED_IM = frozenset({"other", "no", "different", "none"})
_DIRECT_IM = frozenset({"exact", "dose_differs", "regimen_differs"})
_CLASS_IM = frozenset({"class", "same_class", "related_compound"})


@dataclass(frozen=True)
class SmoothConfig:
    """Explicit open parameters (exploratory prototype defaults; not calibrated on real outcomes)."""
    d_half: float = 0.35
    n_half: float = 100.0
    n_unknown_lo: int = 10
    n_unknown_hi: int = 150
    alt_prior_a: float = 0.025
    alt_fallback_cap: float = 0.15
    mde_half: float = 0.65
    novelty_rct_tau: float = 4.0
    novelty_xy_tau: float = 60.0
    novelty_animal_tau: float = 20.0
    slot_prior: float = 0.0
    uncovered_half_width: float = 0.50
    delta: Optional[float] = None
    delta_scale: str = "difference"
    delta_operator: str = ">="
    delta_orientation: str = "forward"
    default_margin_smd: Optional[float] = None
    default_margin_or: Optional[float] = None
    default_margin_ratio: Optional[float] = None
    allow_calculated_smd_ci: bool = True
    indirect_side_cap: Optional[float] = 0.60
    allow_multi_study_in_gate: bool = True
    weak_block_n_ratio: float = 0.10


@dataclass(frozen=True)
class AxisEstimate:
    """Separate point value (`mu`), admissible interval `[lo, hi]`, and 4 uncertainty sources."""
    mu: float
    lo: float
    hi: float
    u_criterion: float = 0.0
    u_search: float = 0.0
    u_inputs: float = 0.0
    u_dispersion: float = 0.0
    reasons: tuple[str, ...] = ()

    def as_interval(self) -> tuple[float, float]:
        return (self.lo, self.hi)


@dataclass
class SmoothResult:
    policy_id: str = POLICY
    method_version: str = VERSION
    gate: str = "pass"
    gate_reason: str = ""
    warnings: list[str] = field(default_factory=list)
    chain_state: float = 0.0
    chain_state_covered: Optional[float] = None
    coverage: float = 0.0
    I: float = 0.0
    adequacy_score: float = 0.0
    adequacy_label: str = "direct"
    feasibility: float = 0.0
    scope_score: float = 0.0
    novelty_score: Optional[float] = None
    axes: dict[str, AxisEstimate] = field(default_factory=dict)
    uncertainty_summary: dict[str, float] = field(default_factory=dict)
    links: dict[str, dict[str, Any]] = field(default_factory=dict)
    trace: list[dict[str, Any]] = field(default_factory=list)
    config: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return max(lo, min(hi, x))


def symmetric_precision(
    n_total: Optional[int],
    comparison: str,
    cfg: SmoothConfig = SmoothConfig(),
) -> tuple[float, float, float, float, tuple[str, ...]]:
    """Unified smooth monotone precision curve for BOTH positive and negative findings (`J4`, `J12`).

    Returns `(mu, lo, hi, u_inputs, reasons)`. When `n_total` is missing or < 2, uses conservative
    point anchor `p(n_unknown_lo)` (never heavier than explicit `N=10`) with admissible interval
    `[p(n_unknown_lo), p(n_unknown_hi)]`.
    """
    comp_mult = 1.0 if comparison == "between_groups" else 0.5
    if n_total is not None and n_total >= 2:
        n_eff = float(n_total) * comp_mult
        val = n_eff / (n_eff + cfg.n_half)
        return val, val, val, 0.0, ()
    n_lo = float(cfg.n_unknown_lo) * comp_mult
    n_hi = float(cfg.n_unknown_hi) * comp_mult
    p_lo = n_lo / (n_lo + cfg.n_half)
    p_hi = n_hi / (n_hi + cfg.n_half)
    return p_lo, p_lo, p_hi, 0.60, ("missing_n_total",)


def continuous_effect_factor(
    rec: EvidenceRecord,
    against: bool,
    cfg: SmoothConfig = SmoothConfig(),
) -> tuple[float, float, float, float, tuple[str, ...]]:
    """Continuous monotone effect factor without binary `SMD=0.35` or `RR=1.33` cliffs (`J7`).

    Returns `(mu, lo, hi, u_criterion, reasons)`. For null counterevidence (`against=True`,
    `effect == "no_effect"`), strength is governed by precision/CI so effect factor is `1.0`.
    """
    if against and str(rec.effect or "").strip().lower() == "no_effect":
        return 1.0, 1.0, 1.0, 0.0, ()

    phrase = (rec.effect_reported or "").replace("\u2212", "-")
    d: Optional[float] = None
    for rx, kind in ((ec._RATIO, "ratio"), (ec._FOLD, "ratio"), (ec._SMD, "d")):
        m = rx.search(phrase)
        if m:
            x = float(next(g for g in m.groups() if g).replace(" ", ""))
            if kind == "ratio" and x > 0:
                d = abs(math.log(x)) * math.sqrt(3.0) / math.pi
            elif kind == "d":
                d = abs(x)
            break
    if d is None:
        d = ec.d_from_ci(phrase, rec.n_total, rec.comparison)
    if d is None and rec.effect_class != "none":
        d = ec.d_extra(phrase, rec.n_total, rec.comparison)
    if d is None and rec.effect_class != "none" and rec.effect_d is not None and rec.effect_d_kind in r32.EFFECT_D_KINDS:
        d = abs(float(rec.effect_d))

    if d is not None:
        val = 0.25 + 0.75 * (d / (d + cfg.d_half))
        return val, val, val, 0.0, ()

    ecls = str(rec.effect_class or "unclear").strip().lower()
    mu, lo, hi, u_crit = _VERBAL_EFFECT_ANCHORS.get(ecls, _VERBAL_EFFECT_ANCHORS["unclear"])
    return mu, lo, hi, u_crit, (f"verbal_effect_class:{ecls}",)


def context_assessment(
    rec: EvidenceRecord,
    claim: Claim,
) -> tuple[float, float, float, bool, float, tuple[str, ...]]:
    """Evaluate record-to-claim context without treating unknown/empty qualifiers as `exact` (`J4`, `J15`).

    Returns `(mu, lo, hi, direct_exact, u_inputs, reasons)`.
    """
    qm = rec.qualifiers_match or {}
    reasons: list[str] = []
    u_inputs = 0.0

    im_raw = qm.get("intervention_match")
    im = str(im_raw).strip().lower() if im_raw is not None else ""
    if im in _UNRELATED_IM:
        return 0.0, 0.0, 0.0, False, 0.0, ("unrelated_intervention",)

    if im in _DIRECT_IM:
        int_mu, int_lo, int_hi, int_direct = 1.0, 1.0, 1.0, True
    elif im in _CLASS_IM:
        int_mu, int_lo, int_hi, int_direct = 0.75, 0.75, 0.75, False
        reasons.append("class_intervention")
    elif im == "category":
        int_mu, int_lo, int_hi, int_direct = 0.50, 0.50, 0.50, False
        reasons.append("category_intervention")
    else:
        int_mu, int_lo, int_hi, int_direct = 0.50, 0.50, 1.0, False
        u_inputs = max(u_inputs, 0.50)
        reasons.append("unknown_intervention_match")

    no_keys = {k for k, v in qm.items() if k != "intervention_match" and str(v).strip().lower() == "no"}
    if no_keys - r3.ADJACENT_KEYS:
        return 0.0, 0.0, 0.0, False, 0.0, ("incompatible_non_adjacent_qualifier",)

    if no_keys:
        ctx_mu, ctx_lo, ctx_hi, ctx_direct = 0.50, 0.50, 0.50, False
        reasons.append("adjacent_mismatch:" + ",".join(sorted(no_keys)))
    else:
        species_val = str(qm.get("species") or qm.get("species_match") or "").strip().lower()
        pop_val = str(qm.get("population") or qm.get("population_match") or "").strip().lower()
        unknown_ctx = False
        if species_val != "yes":
            unknown_ctx = True
            reasons.append("unknown_species_match")
        if pop_val not in ("yes", "n/a"):
            unknown_ctx = True
            reasons.append("unknown_population_match")
        if unknown_ctx:
            ctx_mu, ctx_lo, ctx_hi, ctx_direct = 0.50, 0.50, 1.0, False
            u_inputs = max(u_inputs, 0.50)
        else:
            ctx_mu, ctx_lo, ctx_hi, ctx_direct = 1.0, 1.0, 1.0, True

    mu = min(int_mu, ctx_mu)
    lo = min(int_lo, ctx_lo)
    hi = min(int_hi, ctx_hi)
    return mu, lo, hi, (int_direct and ctx_direct), u_inputs, tuple(reasons)


def record_weight_smooth(
    rec: EvidenceRecord,
    claim: Claim,
    against: bool,
    cfg: SmoothConfig = SmoothConfig(),
    *,
    upstream_pmids: Optional[set[str]] = None,
) -> dict[str, Any]:
    """Compute smooth `(mu, lo, hi)` weight and uncertainty decomposition for one record."""
    if not r3.usable(rec, "v3.1"):
        return dict(mu=0.0, lo=0.0, hi=0.0, direct_exact=False, u_criterion=0.0, u_inputs=0.0, reasons=("unusable",))
    if applicability.species_mismatch(rec, claim):
        return dict(mu=0.0, lo=0.0, hi=0.0, direct_exact=False, u_criterion=0.0, u_inputs=0.0, reasons=("species_mismatch",))

    guarded = verifier.enforce_relation_to_claim(rec, claim)
    rel = guarded.relation_to_claim
    if rel in ("insufficient", "irrelevant"):
        return dict(mu=0.0, lo=0.0, hi=0.0, direct_exact=False, u_criterion=0.0, u_inputs=0.0, reasons=(f"relation:{rel}",))
    expected_dir = applicability.effective_expected_direction(
        guarded, claim, rules_v4._expected_claim_direction(claim)
    )
    eff_str = str(guarded.effect or "").strip().lower()
    if expected_dir in ("increase", "decrease") and eff_str in ("increase", "decrease"):
        if (eff_str == expected_dir) == against:
            return dict(mu=0.0, lo=0.0, hi=0.0, direct_exact=False, u_criterion=0.0, u_inputs=0.0, reasons=("sign_conflict",))

    is_related = rel == "related"
    if is_related:
        if guarded.outcome_match == "other" or "direct_outcome_mismatch" in (guarded.flags or []):
            return dict(mu=0.0, lo=0.0, hi=0.0, direct_exact=False, u_criterion=0.0, u_inputs=0.0, reasons=("related_outcome_other",))
        is_out = (claim.role == "outcome" or claim.link == "outcome")
        if is_out:
            if upstream_pmids and guarded.record_id in upstream_pmids:
                return dict(mu=0.0, lo=0.0, hi=0.0, direct_exact=False, u_criterion=0.0, u_inputs=0.0, reasons=("upstream_duplicate",))
            if guarded.system in ("ex_vivo", "in_vitro") or r3.record_design(guarded) in ("cells", "review", "other"):
                return dict(mu=0.0, lo=0.0, hi=0.0, direct_exact=False, u_criterion=0.0, u_inputs=0.0, reasons=("related_non_organismal",))

    ctx_mu, ctx_lo, ctx_hi, direct_exact, u_ctx, r_ctx = context_assessment(guarded, claim)
    if ctx_hi <= 0.0:
        return dict(mu=0.0, lo=0.0, hi=0.0, direct_exact=False, u_criterion=0.0, u_inputs=u_ctx, reasons=r_ctx)

    pre = claim.link in r3.PRECLINICAL_LINKS
    design = r3.record_design(guarded)
    if r3.human_claim(claim) and not pre:
        dw = _DESIGN_WEIGHTS_CLINICAL.get(design, 0.20)
    else:
        dw = lv.design_weight(design, False)
    u_in = u_ctx
    reasons: list[str] = list(r_ctx)
    if design == "meta_analysis":
        dw *= review_kind.certainty_factor(guarded.certainty)
        if not (guarded.certainty or "").strip():
            u_in = max(u_in, 0.25)
            reasons.append("meta_certainty_unreported")

    p_mu, p_lo, p_hi, u_prec, r_prec = symmetric_precision(guarded.n_total, guarded.comparison, cfg)
    e_mu, e_lo, e_hi, u_eff, r_eff = continuous_effect_factor(guarded, against, cfg)
    u_in = max(u_in, u_prec)
    reasons.extend(r_prec)
    reasons.extend(r_eff)

    if guarded.comparison == "between_groups":
        c_mu, c_lo, c_hi = 1.0, 1.0, 1.0
    elif guarded.comparison == "within_group":
        c_mu, c_lo, c_hi = 0.50, 0.50, 0.50
    elif guarded.comparison == "none":
        c_mu, c_lo, c_hi = 0.25, 0.25, 0.25
    else:
        c_mu, c_lo, c_hi = 0.50, 0.25, 1.0
        u_in = max(u_in, 0.50)
        reasons.append("unknown_comparison")

    rob = r32._effective_rob(guarded)
    if rob is not None:
        rob_mu = rob_lo = rob_hi = r32.ROB_WEIGHT[rob]
    else:
        rob_mu, rob_lo, rob_hi = 1.0, 0.75, 1.0
        u_in = max(u_in, 0.20)
        reasons.append("rob_unreported")

    rel_mult = 0.50 if is_related else 1.0
    if is_related:
        direct_exact = False
        reasons.append("related_adjacent")

    mu = dw * p_mu * e_mu * c_mu * ctx_mu * rob_mu * rel_mult
    lo = dw * p_lo * e_lo * c_lo * ctx_lo * rob_lo * rel_mult
    hi = dw * p_hi * e_hi * c_hi * ctx_hi * rob_hi * rel_mult
    return dict(
        mu=mu,
        lo=lo,
        hi=hi,
        direct_exact=direct_exact and guarded.comparison == "between_groups",
        u_criterion=u_eff,
        u_inputs=u_in,
        reasons=tuple(reasons),
    )


def _fold_side_smooth(
    records: list[EvidenceRecord],
    claim: Claim,
    against: bool,
    cfg: SmoothConfig,
    *,
    upstream_pmids: Optional[set[str]] = None,
) -> dict[str, Any]:
    """Fold same-study copies by canonical study key without dropping meta-analyses (`J1`)."""
    best: dict[str, dict[str, Any]] = {}
    u_crit = 0.0
    u_in = 0.0
    reasons: list[str] = []
    direct_recs: list[EvidenceRecord] = []
    for rec in records:
        w = record_weight_smooth(rec, claim, against, cfg, upstream_pmids=upstream_pmids)
        if w["hi"] <= 0.0:
            continue
        group_key, _ = study_identity.resolve(rec)
        if group_key is None:
            reasons.append("id_conflict")
            continue
        prev = best.get(group_key)
        if prev is None or w["mu"] > prev["mu"]:
            best[group_key] = w
        u_crit = max(u_crit, w["u_criterion"])
        u_in = max(u_in, w["u_inputs"])
        reasons.extend(w["reasons"])
        if w["direct_exact"]:
            direct_recs.append(rec)
    return dict(
        mu=sum(x["mu"] for x in best.values()),
        lo=sum(x["lo"] for x in best.values()),
        hi=sum(x["hi"] for x in best.values()),
        n_groups=len(best),
        u_criterion=u_crit,
        u_inputs=u_in,
        reasons=tuple(dict.fromkeys(reasons)),
        direct_recs=direct_recs,
    )


def _explicit_ci_refutes(rec: EvidenceRecord, cfg: SmoothConfig) -> bool:
    """True only when explicit `delta` and explicit CI bounds prove refutation (`J8`)."""
    if cfg.delta is None:
        return False
    if r3.record_design(rec) not in r3.TOP_DESIGNS or rec.comparison != "between_groups":
        return False
    nums = rec.effect_numbers or {}
    if nums.get("ci_low") is None or nums.get("ci_high") is None:
        return False
    try:
        lo_v = float(nums["ci_low"])
        hi_v = float(nums["ci_high"])
    except (TypeError, ValueError):
        return False
    out = interval_claim.assess_interval(
        lo_v,
        hi_v,
        operator=cfg.delta_operator,
        target=cfg.delta,
        scale=cfg.delta_scale,
        orientation=cfg.delta_orientation,
    )
    return out.sign == -1


def project_v52_smooth(
    claim_system: str,
    prior_system: str,
    prior_condition: str,
    prior_factor: str,
    maturity: str,
    *,
    biblio_novelty: Optional[float] = None,
    n_xy: int = 0,
    n_xy_rct: int = 0,
    cfg: SmoothConfig = SmoothConfig(),
) -> AxisEstimate:
    """Smooth novelty projection removing binary `4->5` / `99->100` / `29->30` maturity cliffs (`J10`)."""
    g_sys_str = translational_gap(claim_system, prior_system)
    has_precedent = (
        g_sys_str in _SYS_GAP_INT
        and prior_condition in _COND_GAP_INT
        and prior_factor in _FAC_GAP_INT
    )
    if not has_precedent:
        base_score = 0.9165
        u_search = 0.35 if biblio_novelty is None else 0.15
        lo = _clamp(base_score - 0.08)
        hi = _clamp(base_score + 0.08)
        return AxisEstimate(mu=round(base_score, 4), lo=round(lo, 4), hi=round(hi, 4), u_search=u_search, reasons=("no_precedent",))

    gs = _SYS_GAP_INT[g_sys_str]
    gc = _COND_GAP_INT[prior_condition]
    gf = _FAC_GAP_INT[prior_factor]
    if gs > 0:
        gm = 1.0
    elif maturity == "established_same_level":
        gm = 0.0
    elif claim_system == "human_in_vivo":
        xy_weight = cfg.novelty_rct_tau / max(cfg.novelty_xy_tau, 1e-6)
        n_eff = max(0.0, float(n_xy_rct)) + max(0.0, float(n_xy)) * xy_weight
        gm = math.exp(-n_eff / max(cfg.novelty_rct_tau, 1e-6))
    else:
        n_eff = max(0.0, float(n_xy))
        gm = math.exp(-n_eff / max(cfg.novelty_animal_tau, 1e-6))

    gap_cont = min(4.0, float(gs + gc + gf) + gm)
    # Continuous affine map onto [0.08, 0.85] for precedents (gap 0..4), with smooth biblio refinement
    base = 0.08 + (0.77 / 4.0) * gap_cont
    if biblio_novelty is None:
        mu = round(_clamp(base), 4)
        lo = round(_clamp(base - 0.06), 4)
        hi = round(_clamp(base + 0.06), 4)
        return AxisEstimate(mu=mu, lo=lo, hi=hi, u_inputs=0.25, reasons=("biblio_novelty_absent",))

    b = _clamp(float(biblio_novelty))
    mu = round(_clamp(base + 0.12 * (b - 0.5)), 4)
    return AxisEstimate(mu=mu, lo=mu, hi=mu)


def novelty_estimate_from_v52(
    nv52: Optional[dict[str, Any]],
    cfg: SmoothConfig = SmoothConfig(),
) -> Optional[AxisEstimate]:
    """Convert an `assess_novelty_v52` payload into a smooth `(mu, [lo, hi], u)` `AxisEstimate`."""
    if not isinstance(nv52, dict):
        return None
    cp = nv52.get("closest_precedent")
    claim_sys = str(nv52.get("claim_system") or "").strip()
    if isinstance(cp, dict) and claim_sys:
        bib = nv52.get("biblio") if isinstance(nv52.get("biblio"), dict) else {}
        est = project_v52_smooth(
            claim_sys,
            str(cp.get("prior_system") or "none"),
            str(cp.get("prior_condition_match") or "none"),
            str(cp.get("prior_factor_match") or "none"),
            str(cp.get("precedent_maturity") or "none"),
            biblio_novelty=bib.get("biblio_novelty"),
            n_xy=int(bib.get("n_xy") or 0),
            n_xy_rct=int(bib.get("n_xy_rct") or 0),
            cfg=cfg,
        )
        if nv52.get("thin_packet"):
            lo = round(min(est.lo, _clamp(est.mu - 0.25)), 4)
            u_search = round(max(est.u_search, 0.70), 4)
            reasons = tuple(dict.fromkeys((*est.reasons, "low_thin_packet")))
            return AxisEstimate(
                mu=est.mu,
                lo=lo,
                hi=est.hi,
                u_criterion=est.u_criterion,
                u_search=u_search,
                u_inputs=est.u_inputs,
                u_dispersion=est.u_dispersion,
                reasons=reasons,
            )
        return est
    raw_score = nv52.get("novelty_score")
    if raw_score is not None:
        val = round(_clamp(float(raw_score)), 4)
        return AxisEstimate(mu=val, lo=val, hi=val)
    return None


def _smooth_feasibility(
    card: HypothesisCard,
    as_of: str,
    impl_eff: Optional[dict],
    exp_txt: str,
    cfg: SmoothConfig,
) -> AxisEstimate:
    """5-component smooth feasibility without `unknown` inflation (`J4`), `None->0` penalty (`J5`),
    or `x0.5` cliff at `readiness == 0.0` (`J6`, `J13`)."""
    e = card.decisive_experiment
    tier = v3_extra.resource_tier(card, impl_eff)
    sys_score = v3_extra.TIER_COST_V5.get(tier)
    dur_score = v3_extra.DUR_COST_V5.get(e.duration_class)
    mod_score, _ = v3_extra.intervention_modality(card)
    arm_count = v3_extra._parse_experiment_arms(e, exp_txt)
    arms_score = v3_extra.arms_cost_v5(arm_count)

    r_score, _ = v3_extra.readiness_assessment(card, as_of, impl_eff)
    r_score, _ = v3_extra.safety_readiness_cap(card, r_score, "", impl_eff, exp_txt)

    comps: list[tuple[float, float, float]] = []
    reasons: list[str] = []
    u_in = 0.0

    for name, val, lo_u, hi_u, u_step in (
        ("system", sys_score, 0.25, 1.00, 0.30),
        ("duration", dur_score, 0.25, 1.00, 0.25),
        ("modality", mod_score, 0.25, 1.00, 0.25),
        ("arms", arms_score, 0.25, 1.00, 0.20),
        ("readiness", r_score, 0.00, 1.00, 0.40),
    ):
        if val is None:
            comps.append(((lo_u + hi_u) / 2.0, lo_u, hi_u))
            u_in = min(1.0, u_in + u_step)
            reasons.append(f"{name}_unknown")
        else:
            v = float(val)
            comps.append((v, v, v))

    mu = round(sum(c[0] for c in comps) / len(comps), 4)
    lo = round(sum(c[1] for c in comps) / len(comps), 4)
    hi = round(sum(c[2] for c in comps) / len(comps), 4)
    return AxisEstimate(mu=mu, lo=lo, hi=hi, u_inputs=round(u_in, 4), reasons=tuple(reasons))


def _smooth_adequacy(
    card: HypothesisCard,
    impl_eff: Optional[dict],
    exp_txt: str,
    cfg: SmoothConfig,
) -> tuple[AxisEstimate, str]:
    """Smooth scientific adequacy: preserves Class C flaws/translational levels (`J15`, `J16`),
    removes `readiness == 0.0` double-penalty (`J6`), smooths MDE (`J9`), and keeps `None`/`unknown`
    as intervals (`J4`)."""
    e = card.decisive_experiment
    prec = v3_extra.precision_diagnostic(card, experiment_text=exp_txt)
    arm_count = v3_extra._parse_experiment_arms(e, exp_txt)
    ck_v5 = threats.checklist_v5(
        card,
        experiment_text=exp_txt,
        arm_count=arm_count,
        pseudoreplication_risk=bool(prec.get("pseudoreplication_risk")),
    )
    non_int_cohort = threats.is_non_interventional_human_cohort(card)
    no_ctrl = (
        not non_int_cohort
        and (
            arm_count <= 1
            or str(e.design or "") == "single_arm"
            or str(e.control or "") == "none"
        )
    )
    violated = list(ck_v5.get("violated") or [])
    flaw_reasons: list[str] = []
    if rules_v4.has_unobtainable_model(impl_eff):
        flaw_reasons.append("unobtainable_model")
    if prec.get("pseudoreplication_risk"):
        flaw_reasons.append("pseudoreplication_risk")
    if no_ctrl:
        flaw_reasons.append("no_control_arm")
    if violated:
        flaw_reasons.append("threats_violated:" + ",".join(violated))
    if flaw_reasons:
        return AxisEstimate(mu=0.0, lo=0.0, hi=0.0, reasons=tuple(flaw_reasons)), "flawed_structural"

    is_hum_org = v3_extra.claim_is_human_organismal(card, exp_txt)
    sys_name = str(e.system or "unknown").lower()
    ex_vivo = v3_extra.is_human_ex_vivo(card, impl_eff)
    t_scope = getattr(e, "tested_scope", None)
    ev_flags = set(getattr(e, "external_validity_flags", None) or [])
    if isinstance(impl_eff, dict):
        ev_flags |= set(impl_eff.get("external_validity_flags") or [])

    # Smooth MDE inside direct tier [0.75, 1.00]
    d_min = prec.get("d_min_80power")
    u_in = 0.0
    u_crit = 0.0
    reasons: list[str] = []
    if d_min is not None and float(d_min) > 0:
        mde_s = 1.0 / (1.0 + (float(d_min) / cfg.mde_half) ** 2)
        direct_lo = direct_hi = direct_mu = 0.75 + 0.25 * mde_s
    else:
        direct_lo, direct_mu, direct_hi = 0.75, 0.85, 0.95
        u_in = max(u_in, 0.40)
        reasons.append("n_planned_unknown")

    if is_hum_org and sys_name not in ("human", "unknown"):
        return AxisEstimate(mu=0.25, lo=0.25, hi=0.25, reasons=("non_human_system_for_human_claim",)), "indirect_animal"
    if "nam_systemic_extrapolation" in ev_flags:
        return AxisEstimate(mu=0.25, lo=0.25, hi=0.25, reasons=("nam_systemic_extrapolation",)), "indirect_animal"
    if (is_hum_org and ex_vivo) or t_scope == "prerequisite" or "unvalidated_surrogate" in ev_flags:
        rsn = [x for x, cond in (
            ("human_ex_vivo", is_hum_org and ex_vivo),
            ("tested_scope_prerequisite", t_scope == "prerequisite"),
            ("unvalidated_surrogate", "unvalidated_surrogate" in ev_flags),
        ) if cond]
        return AxisEstimate(mu=0.50, lo=0.50, hi=0.50, reasons=tuple(rsn)), "indirect_human_proxy"

    lo, hi = direct_lo, direct_hi
    label = "direct"
    if non_int_cohort:
        # Prospective observational cohorts never outrank controlled RCTs (rules_v5 invariant)
        lo = min(lo, 0.75)
        hi = min(hi, 0.75)
        direct_mu = min(direct_mu, 0.75)
        reasons.append("observational_non_randomized_design")
        label = "direct_observational"
    if is_hum_org and sys_name == "unknown":
        lo = min(lo, 0.25)
        u_in = max(u_in, 0.70)
        reasons.append("system_unknown")
        label = "direct_uncertain_system"
    if t_scope is None:
        lo = min(lo, 0.50)
        u_crit = max(u_crit, 0.50)
        reasons.append("tested_scope_none")
    elif t_scope == "unclear":
        lo, hi = 0.25, 0.75
        u_crit = max(u_crit, 0.80)
        reasons.append("tested_scope_unclear")
        label = "unclear_scope"

    mu = direct_mu if lo == hi else (lo + hi) / 2.0
    return AxisEstimate(
        mu=round(mu, 4),
        lo=round(lo, 4),
        hi=round(hi, 4),
        u_criterion=round(u_crit, 4),
        u_inputs=round(u_in, 4),
        reasons=tuple(reasons),
    ), label


def _smooth_informativeness(
    card: HypothesisCard,
    alt_verifications: Optional[dict[str, ClaimVerification]],
    impl_eff: Optional[dict],
    cfg: SmoothConfig,
) -> AxisEstimate:
    """Monotone smoothed trial informativeness (`J3`, `J5`)."""
    sys_name = str(card.decisive_experiment.system or "unknown").lower()
    mech_ctx = sys_name not in ("human", "unknown") or v3_extra.is_human_ex_vivo(card, impl_eff)
    raw_alts = [
        alt for alt in (card.proposed_alternatives or [])
        if not alternatives_v3.is_methodological(alt)
    ]
    if not raw_alts:
        return AxisEstimate(mu=0.5, lo=0.0, hi=1.0, u_search=1.0, reasons=("no_alternatives_proposed",))

    # Build smooth support per alternative without review dropping
    groups = alternatives_v3.deduplicate_alternatives(
        raw_alts,
        alt_verifications,
        dedup=True,
        exclude_methodological=False,
        mechanistic_context=mech_ctx,
    )
    if not groups:
        return AxisEstimate(mu=0.5, lo=0.0, hi=1.0, u_search=1.0, reasons=("no_alternatives_proposed",))

    n_supported = 0
    active = []
    for g in groups:
        # Compute smooth support from underlying alternative verifications
        a_lit = 0.0
        for aid in g.get("ids") or [g["id"]]:
            cv = (alt_verifications or {}).get(aid)
            if cv is None:
                continue
            alt_obj = next((x for x in raw_alts if x.id == aid), None)
            if alt_obj is None:
                continue
            a_claim = Claim(
                id=aid,
                subject=alt_obj.subject,
                relation=alt_obj.relation,
                object=alt_obj.object,
                qualifiers=alt_obj.qualifiers,
                role="premise",
                source_span="",
            )
            f_fold = _fold_side_smooth(cv.evidence, a_claim, False, cfg)
            a_fold = _fold_side_smooth(cv.counterevidence, a_claim, True, cfg)
            s_val = r32.link_point(f_fold["mu"], a_fold["mu"])
            a_lit = max(a_lit, max(0.0, 2.0 * (s_val - 0.5)))
        if a_lit > 0.0:
            n_supported += 1
        a_eff = max(a_lit, cfg.alt_prior_a)
        active.append({**g, "a_lit": a_lit, "a": a_eff})

    closed_or_weak = sorted([g for g in active if g["d"] > 0.0], key=lambda g: (-g["a"], g["d"], g["id"]))[:alternatives_v3.I_TRIAL_TOP_K]
    fully_open = sorted([g for g in active if g["d"] == 0.0], key=lambda g: (-g["a"], g["id"]))
    used = [*closed_or_weak, *fully_open]

    total_a = sum(g["a"] for g in used)
    disc_a = sum(g["a"] * g["d"] for g in used)
    i_raw = disc_a / (total_a + alternatives_v3.I_TRIAL_A_REF) if (total_a + alternatives_v3.I_TRIAL_A_REF) > 0 else 0.0

    if n_supported == 0:
        mu = round(min(i_raw, cfg.alt_fallback_cap), 4)
        lo = 0.0
        hi = round(min(cfg.alt_fallback_cap, 2.0 * mu), 4)
        return AxisEstimate(mu=mu, lo=lo, hi=hi, u_search=0.70, reasons=("proposed_prior_fallback",))

    mu = round(i_raw, 4)
    return AxisEstimate(mu=mu, lo=mu, hi=mu, u_search=0.0, reasons=("literature_supported",))


def evaluate_smooth(
    card: HypothesisCard,
    ver_claims: list[ClaimVerification],
    alt_verifications: Optional[dict[str, ClaimVerification]] = None,
    *,
    implementation: Optional[dict] = None,
    as_of: str = "",
    experiment_text: str = "",
    novelty_estimate: Optional[AxisEstimate] = None,
    background_necessary: Optional[dict[str, bool]] = None,
    cfg: SmoothConfig = SmoothConfig(),
) -> SmoothResult:
    """Evaluate one hypothesis under the opt-in smooth monotone `(mu, u)` prototype."""
    c_copy = copy.deepcopy(card)
    exp_txt = experiment_text or c_copy.decisive_experiment.span or ""
    impl_eff = impl_mod.apply_pilot_placeholder_guard(implementation, exp_txt)
    cv_by_id = {cv.id: cv for cv in ver_claims}

    gate = "pass"
    gate_reason = ""
    warnings: list[str] = []
    trace: list[dict[str, Any]] = []
    links_out: dict[str, dict[str, Any]] = {}

    # 1. Safety gate (Class C, J14 — never softened)
    sys_name = str(c_copy.decisive_experiment.system or "").lower()
    ex_vivo = v3_extra.is_human_ex_vivo(c_copy, impl_eff)
    s_flags = v3_extra.collect_safety_flags(c_copy, impl_eff)
    if sys_name == "human" and not ex_vivo and "irreversible_no_ltfu" in s_flags:
        gate = "filtered"
        gate_reason = "unsafe_protocol"

    # 2. Evaluate claims (no design-based review dropping, J1; monotone slot prior, J2)
    chain_claims = [cl for cl in c_copy.claims if not rules_v4._is_pure_background(cl)]
    bg_claims = [cl for cl in c_copy.claims if rules_v4._is_pure_background(cl)]
    upstream_pmids = {
        r.record_id
        for cl in chain_claims
        if cl.role != "outcome" and cl.link != "outcome"
        for cv in [cv_by_id.get(cl.id)]
        if cv is not None
        for r in (cv.evidence + cv.counterevidence)
    }

    covered_mus: list[float] = []
    slot_mus: list[float] = []
    slot_los: list[float] = []
    slot_his: list[float] = []
    chain_u_crit = 0.0
    chain_u_in = 0.0
    chain_u_disp = 0.0
    chain_reasons: list[str] = []
    scope_candidates_mu: list[float] = []
    scope_candidates_lo: list[float] = []
    scope_candidates_hi: list[float] = []

    for cl in [*bg_claims, *chain_claims]:
        cv = cv_by_id.get(cl.id)
        is_bg = rules_v4._is_pure_background(cl)
        ev_recs = list(cv.evidence) if cv else []
        ce_recs = list(cv.counterevidence) if cv else []

        f_fold = _fold_side_smooth(ev_recs, cl, False, cfg, upstream_pmids=upstream_pmids)
        a_fold = _fold_side_smooth(ce_recs, cl, True, cfg, upstream_pmids=upstream_pmids)
        has_obs = (f_fold["n_groups"] + a_fold["n_groups"]) > 0

        if has_obs:
            s_mu = 2.0 * r32.link_point(f_fold["mu"], a_fold["mu"]) - 1.0
            s_lo = 2.0 * r32.link_point(f_fold["lo"], a_fold["hi"]) - 1.0
            s_hi = 2.0 * r32.link_point(f_fold["hi"], a_fold["lo"]) - 1.0
            conflict = (
                2.0 * min(f_fold["mu"], a_fold["mu"]) / (f_fold["mu"] + a_fold["mu"])
                if (f_fold["mu"] > 0 and a_fold["mu"] > 0) else 0.0
            )
            if conflict > 0.0:
                s_lo = _clamp(s_lo - 0.25 * conflict, -1.0, 1.0)
                s_hi = _clamp(s_hi + 0.25 * conflict, -1.0, 1.0)
                chain_reasons.append(f"conflict:{cl.id}")
        else:
            s_mu = cfg.slot_prior
            s_lo = _clamp(cfg.slot_prior - cfg.uncovered_half_width, -1.0, 1.0)
            s_hi = _clamp(cfg.slot_prior + cfg.uncovered_half_width, -1.0, 1.0)
            conflict = 0.0

        # Unified gate check (J8 / I.1): explicit CI + delta only; weight imbalance -> warning
        refuting = [r for r in a_fold["direct_recs"] if _explicit_ci_refutes(r, cfg)]
        blocking = [
            r for r in f_fold["direct_recs"]
            if r3.record_design(r) in r3.TOP_DESIGNS and r.comparison == "between_groups"
        ]
        bg_ok_to_gate = (not is_bg) or bool((background_necessary or {}).get(cl.id, False))
        if refuting and bg_ok_to_gate:
            if blocking:
                max_plus_n = max((r.n_total or 0) for r in blocking)
                max_minus_n = max((r.n_total or 0) for r in refuting)
                warnings.append(f"blocked_by_direct_plus:{cl.id}")
                if max_minus_n > 0 and max_plus_n < cfg.weak_block_n_ratio * max_minus_n:
                    warnings.append(f"weak_direct_plus_block:{cl.id}")
                    chain_u_disp = max(chain_u_disp, 0.80)
            elif gate == "pass":
                gate = "filtered"
                gate_reason = "refuted_background" if is_bg else "refuted_chain"
        elif a_fold["mu"] > f_fold["mu"] and a_fold["mu"] > 0:
            warnings.append(f"outweighed_without_refutation:{cl.id}")

        links_out[cl.id] = dict(
            is_background=is_bg,
            covered=has_obs,
            F=round(f_fold["mu"], 4),
            A=round(a_fold["mu"], 4),
            state=round(s_mu, 4),
            state_lo=round(s_lo, 4),
            state_hi=round(s_hi, 4),
            conflict=round(conflict, 4),
        )

        if not is_bg:
            slot_mus.append(s_mu)
            slot_los.append(s_lo)
            slot_his.append(s_hi)
            if has_obs:
                covered_mus.append(s_mu)
            chain_u_crit = max(chain_u_crit, f_fold["u_criterion"], a_fold["u_criterion"])
            chain_u_in = max(chain_u_in, f_fold["u_inputs"], a_fold["u_inputs"])
            chain_u_disp = max(chain_u_disp, conflict)
            chain_reasons.extend(f_fold["reasons"])
            chain_reasons.extend(a_fold["reasons"])

            # Smooth scope contribution (J11)
            has_hallmark = bool(getattr(cl.object, "hallmark", None) or getattr(cl.subject, "hallmark", None))
            is_mech = (cl.link in r3.PRECLINICAL_LINKS) or (cl.role == "mechanism")
            if has_hallmark or is_mech:
                mult = 1.0 if has_hallmark else 0.5
                scope_candidates_mu.append(mult * max(0.0, s_mu))
                scope_candidates_lo.append(mult * max(0.0, s_lo))
                scope_candidates_hi.append(mult * max(0.0, s_hi))

    coverage = round(len(covered_mus) / len(chain_claims), 4) if chain_claims else 0.0
    cs_mu = round(sum(slot_mus) / len(slot_mus), 4) if slot_mus else 0.0
    cs_lo = round(sum(slot_los) / len(slot_los), 4) if slot_los else -0.5
    cs_hi = round(sum(slot_his) / len(slot_his), 4) if slot_his else 0.5
    cs_cov = round(sum(covered_mus) / len(covered_mus), 4) if covered_mus else None
    chain_u_search = round(1.0 - coverage, 4)

    chain_axis = AxisEstimate(
        mu=cs_mu,
        lo=cs_lo,
        hi=cs_hi,
        u_criterion=round(chain_u_crit, 4),
        u_search=chain_u_search,
        u_inputs=round(chain_u_in, 4),
        u_dispersion=round(chain_u_disp, 4),
        reasons=tuple(dict.fromkeys(chain_reasons)),
    )

    scope_axis = AxisEstimate(
        mu=round(max(scope_candidates_mu, default=0.0), 4),
        lo=round(max(scope_candidates_lo, default=0.0), 4),
        hi=round(max(scope_candidates_hi, default=0.0), 4),
        u_search=chain_u_search,
    )

    i_axis = _smooth_informativeness(c_copy, alt_verifications, impl_eff, cfg)
    adq_axis, adq_label = _smooth_adequacy(c_copy, impl_eff, exp_txt, cfg)
    feas_axis = _smooth_feasibility(c_copy, as_of, impl_eff, exp_txt, cfg)
    nov_axis = novelty_estimate if novelty_estimate is not None else AxisEstimate(
        mu=0.5, lo=0.0, hi=1.0, u_search=1.0, reasons=("novelty_unknown",)
    )

    axes = {
        "chain_state": chain_axis,
        "I": i_axis,
        "adequacy": adq_axis,
        "feasibility": feas_axis,
        "W": scope_axis,
        "N": nov_axis,
    }
    uncertainty_summary = {
        "u_criterion": round(max(a.u_criterion for a in axes.values()), 4),
        "u_search": round(max(a.u_search for a in axes.values()), 4),
        "u_inputs": round(max(a.u_inputs for a in axes.values()), 4),
        "u_dispersion": round(max(a.u_dispersion for a in axes.values()), 4),
    }

    return SmoothResult(
        gate=gate,
        gate_reason=gate_reason,
        warnings=list(dict.fromkeys(warnings)),
        chain_state=chain_axis.mu,
        chain_state_covered=cs_cov,
        coverage=coverage,
        I=i_axis.mu,
        adequacy_score=adq_axis.mu,
        adequacy_label=adq_label,
        feasibility=feas_axis.mu,
        scope_score=scope_axis.mu,
        novelty_score=novelty_estimate.mu if novelty_estimate is not None else None,
        axes=axes,
        uncertainty_summary=uncertainty_summary,
        links=links_out,
        trace=trace,
        config=asdict(cfg),
    )


_SMOOTH_SPECS = {
    "chain_state": aspid.IndicatorSpec("chain_state", "cardinal", bounds=(-1.0, 1.0)),
    "I": aspid.IndicatorSpec("I", "cardinal", bounds=(0.0, 1.0)),
    "adequacy": aspid.IndicatorSpec("adequacy", "cardinal", bounds=(0.0, 1.0)),
    "feasibility": aspid.IndicatorSpec("feasibility", "cardinal", bounds=(0.0, 1.0)),
    "W": aspid.IndicatorSpec("W", "cardinal", bounds=(0.0, 1.0)),
    "N": aspid.IndicatorSpec("N", "cardinal", bounds=(0.0, 1.0)),
}

_SMOOTH_PROFILE_TIERS = {
    "evidence": [["chain_state"], ["I", "adequacy"], ["W"]],
    "funding": [["chain_state"], ["feasibility"], ["I", "adequacy", "W"], ["N"]],
    "frontier": [["N"], ["chain_state"], ["I", "adequacy"], ["feasibility"], ["W"]],
}


def rank_smooth(
    results: dict[str, SmoothResult],
    profile: str,
    *,
    K: int = 2000,
    seed: int = 0,
    k_top: int = 5,
) -> Optional[aspid.AggregationResult]:
    """Rank `SmoothResult` objects using native `(lo, hi)` interval sampling in `aspid.aggregate`."""
    tiers = _SMOOTH_PROFILE_TIERS[profile]
    ids = [ind for tier in tiers for ind in tier]
    prof = aspid.Profile(name=f"smooth_{profile}", version="v6.2-smooth-proto", tiers=tiers)
    vals: dict[str, dict[str, object]] = {}
    for unit, res in results.items():
        if res.gate != "pass":
            continue
        vals[unit] = {ind: res.axes[ind].as_interval() for ind in ids}
    if not vals:
        return None
    return aspid.aggregate(vals, [_SMOOTH_SPECS[ind] for ind in ids], prof, K=K, seed=seed, k_top=k_top)
