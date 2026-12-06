"""Two-echelon deterministic calibration bench for HypArena scoring & risk rules.

Zero LLM calls, zero network calls. Runs in a few seconds on every formula candidate:
  - Echelon 1 (synthetic, self-contained in hyp-arena):
      * Suite 1A: Strict monotonicity checker across 18 single-step degradations (both scalar axes
                  and ASPID funding / evidence / frontier ranks, including the reviewer's exact
                  `population_or_model: confirmed -> insufficient` at `delivery=insufficient, arms=0.25` pair).
      * Suite 1B: 18 named adversarial hack & preference checks on a 24-card synthetic pool covering
                  all systems (`human`, `human ex vivo`, `mouse`, `cells`, `data_analysis`), modalities,
                  arm counts, durations, readiness levels, safety flags, external-validity flags,
                  precision tiers, pseudoreplication, pilot placeholders, and unobtainable models.
      * Suite 1C: Exhaustive 768-state Cartesian grid sweep of `feasibility` inputs to prove zero
                  adjacent non-monotonic transitions anywhere in the input space.
  - Echelon 2 (optional external curated real-case bank, e.g. from private `longevity-kg`):
      * Evaluates a fixed diverse bank of real hypotheses + optional full pools with Judge standings
        through the exact same candidate scoring engine (checks ASPID admission rule, collinearity
        `|rho| <= 0.75`, archetype ordering, and Spearman vs Judge).

Usage:
    python -m scripts.calibration.calibration_bench
    python -m scripts.calibration.calibration_bench --real-bank /path/to/bank_cases.json --out-md report.md
"""
from __future__ import annotations

import argparse
import copy
import itertools
import json
import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from hyparena.alternatives import threats
from hyparena.card.models import ClaimVerification, HypothesisCard
from hyparena.reading import implementation as impl_mod
from hyparena.scoring import aspid_v3, rules_v32 as r32, rules_v4, rules_v5, v3_extra
from hyparena.scoring.aspid import IndicatorSpec, Profile, aggregate
from hyparena.tools import compounds


# ---------------------------------------------------------------------------
# Offline stub (no PubMed/ChEMBL/CT.gov calls during deterministic calibration)
# ---------------------------------------------------------------------------
def _disable_network_lookups() -> None:
    compounds.lookup = lambda *a, **kw: None


# ---------------------------------------------------------------------------
# Prototype fixed threats evaluator (addressed / unreported / violated)
# ---------------------------------------------------------------------------
_BLIND_DOUBLE_RE = re.compile(r"\b(?:double[- ]blind(?:ed)?|triple[- ]blind(?:ed)?|quadruple[- ]blind(?:ed)?)\b", re.I)
_BLIND_ASSESSOR_RE = re.compile(r"\b(?:blinded|masked)\s+(?:outcome\s+)?(?:assessor|rater|evaluator|adjudicator|investigator)s?\b", re.I)
_OPEN_LABEL_RE = re.compile(r"\bopen[- ]label\b", re.I)
_CAUSAL_DATA_RE = re.compile(
    r"\b(?:mendelian\s+randomi[sz]ation|\bMR\b|sibling|negative\s+control|propensity|instrumental\s+variable|target\s+trial|lag(?:ged)?|longitudinal)\b",
    re.I,
)
_SPECIFICITY_RE = re.compile(
    r"\b(?:rescue|add-?back|dose[-–]response|second\s+(?:tool|guide|sgRNA|siRNA|compound)|isotype|inactive\s+control|orthogonal)\b",
    re.I,
)


def threats_v5_diagnostic(card: HypothesisCard, ev: rules_v4.V4Result, exp_text: str = "") -> dict[str, Any]:
    """Fixed baseline methodological threat evaluator separating:
        - 'addressed': design explicitly mitigates the threat
        - 'unreported': short pitch does not specify the detail (improvement item, NOT fatal)
        - 'violated': stated design explicitly breaches a core methodological control (true high risk)

    Returns `{system, domains: {name: status}, worst_domain_risk: 'low'|'some_concerns'|'high'|'not_applicable', violated: [...]}`.
    """
    sys_raw = str(card.decisive_experiment.system or "unknown").lower()
    sys_kind = threats.SYSTEM.get(sys_raw)
    if sys_kind is None:
        return {"system": "unknown", "domains": {}, "worst_domain_risk": "not_applicable", "violated": []}

    de = card.decisive_experiment
    txt = f"{exp_text or ''} {de.span or ''} {de.decisive_contrast_span or ''}".strip()
    reg = getattr(de, "registry", None) or {}
    arm_count = (ev.operational_feasibility or {}).get("arm_count", 2)
    pseudo = bool((ev.precision_diagnostic or {}).get("pseudoreplication_risk"))
    has_ctrl = str(de.control or "unknown") not in ("none", "") and arm_count >= 2
    explicit_no_ctrl = str(de.control or "") == "none" or str(de.design or "") == "single_arm" or arm_count <= 1
    n_prim = len(de.primary_outcomes or []) or (1 if (de.primary_outcome or "") not in ("", "unknown") else 0)

    domains: dict[str, str] = {}

    if sys_kind == "human":
        rand = reg.get("allocation") == "randomized" or de.design in ("rct", "cluster_rct")
        non_rand = reg.get("allocation") == "non_randomized" or de.design in ("single_arm", "observational")
        masked_set = set(reg.get("masked") or [])
        is_double = bool(_BLIND_DOUBLE_RE.search(txt)) or ({"participant", "outcomes assessor"} <= masked_set)
        is_assessor = is_double or bool(_BLIND_ASSESSOR_RE.search(txt)) or ("outcomes assessor" in masked_set)
        is_open = bool(_OPEN_LABEL_RE.search(txt)) and not is_assessor
        dummy = str(de.control or "") in ("placebo", "sham") or any(
            a.get("type") in ("placebo comparator", "sham comparator") for a in (reg.get("arms") or [])
        )

        domains["control_allocation"] = (
            "violated" if (explicit_no_ctrl or non_rand)
            else ("addressed" if (rand and has_ctrl) else "unreported")
        )
        domains["blinding"] = (
            "addressed" if (is_double or is_assessor)
            else ("violated" if (is_open and not dummy and str(de.endpoint or "") in ("patient_reported", "function", "other")) else "unreported")
        )
        domains["attention_expectation"] = (
            "violated" if explicit_no_ctrl
            else ("addressed" if (dummy or str(de.control or "") == "active") else "unreported")
        )
        domains["multiplicity"] = (
            "addressed" if n_prim == 1
            else ("violated" if n_prim >= 4 else "unreported")
        )
        domains["replication_unit"] = "violated" if pseudo else "addressed"

    elif sys_kind == "animal":
        domains["control_group"] = "violated" if explicit_no_ctrl else ("addressed" if has_ctrl else "unreported")
        domains["allocation"] = (
            "violated" if str(de.design or "") in ("single_arm", "observational")
            else ("addressed" if (de.design in ("rct", "cluster_rct") or re.search(r"\brandomi[sz]", txt, re.I)) else "unreported")
        )
        domains["blinding"] = (
            "addressed" if (_BLIND_DOUBLE_RE.search(txt) or _BLIND_ASSESSOR_RE.search(txt) or re.search(r"\b(?:blinded|masked)\b", txt, re.I))
            else "unreported"
        )
        domains["replication_unit"] = "violated" if pseudo else "addressed"
        domains["multiplicity"] = "addressed" if n_prim == 1 else ("violated" if n_prim >= 4 else "unreported")

    elif sys_kind == "cells":
        domains["control_group"] = "violated" if explicit_no_ctrl else ("addressed" if has_ctrl else "unreported")
        domains["replication_unit"] = "violated" if pseudo else (
            "addressed" if re.search(r"\b(?:independent\s+(?:donor|batch|clone|replicate)|paired\s+(?:donor|explant))\b", txt, re.I) else "unreported"
        )
        domains["specificity"] = "addressed" if _SPECIFICITY_RE.search(txt) else "unreported"
        domains["multiplicity"] = "addressed" if n_prim == 1 else ("violated" if n_prim >= 4 else "unreported")

    elif sys_kind == "data_analysis":
        has_causal = bool(_CAUSAL_DATA_RE.search(txt)) or has_ctrl
        domains["confounding_design"] = (
            "addressed" if has_causal
            else ("violated" if (explicit_no_ctrl and str(de.design or "") == "observational") else "unreported")
        )
        domains["replication_unit"] = "violated" if pseudo else "addressed"
        domains["multiplicity"] = "addressed" if n_prim == 1 else ("violated" if n_prim >= 4 else "unreported")

    violated = [k for k, v in domains.items() if v == "violated"]
    unreported = [k for k, v in domains.items() if v == "unreported"]
    if violated:
        worst = "high"
    elif unreported:
        worst = "some_concerns"
    else:
        worst = "low"

    return {"system": sys_kind, "domains": domains, "worst_domain_risk": worst, "violated": violated}


# ---------------------------------------------------------------------------
# Scoring Variants (v4.4 frozen baseline + v5 candidates)
# ---------------------------------------------------------------------------
TIER_COST_V5 = {
    "1_in_vitro": 1.00,
    "2_animal": 0.75,
    "3_human_ex_vivo_or_pilot": 0.50,
    "4_clinical_in_vivo": 0.25,
}
DUR_COST_V5 = {
    "weeks": 1.00,
    "months": 0.75,
    "years": 0.50,
    "decades": 0.25,
}


def arms_cost_v5(n_arms: int) -> float:
    if n_arms <= 2:
        return 1.00
    if n_arms == 3:
        return 0.75
    if n_arms == 4:
        return 0.50
    return 0.25


ADEQ_LEVELS_4 = ("flawed", "indirect", "direct_partial", "direct_rigorous")
ADEQ_LEVELS_5 = ("flawed", "indirect_animal", "indirect_human_proxy", "direct_partial", "direct_rigorous")


@dataclass(frozen=True)
class VariantConfig:
    name: str
    is_v44: bool = False
    is_v5_prod: bool = False
    # v5 knobs
    adequacy_levels: tuple[str, ...] = ADEQ_LEVELS_5
    drop_arms_on_unobt: bool = False       # True reproduces the reviewer's monotonicity bug!
    r0_half_guard: bool = True             # True applies `mean * 0.5` strictly when readiness == 0.0
    r0_in_flawed: bool = True              # True puts any readiness == 0.0 into adequacy="flawed"
    unobt_in_flawed: bool = True           # True puts unobtainable_model into adequacy="flawed"
    use_v4_wdr_in_flawed: bool = False     # True reproduces the v4 threats constant-"high" bug!
    use_v5_threats_in_flawed: bool = False # True plugs fixed threats_v5_diagnostic violated -> flawed
    align_human_feas: bool = False         # True clamps human-claim non-human system/duration in feasibility
    split_indirect: bool = True            # True separates indirect_animal < indirect_human_proxy


VARIANTS: dict[str, VariantConfig] = {
    "v4.4": VariantConfig(name="v4.4", is_v44=True),
    "v5.0_prod": VariantConfig(
        name="v5.0_prod",
        is_v5_prod=True,
        adequacy_levels=rules_v5.ADEQUACY_LEVELS,
        use_v5_threats_in_flawed=True,
    ),
    "v5_draft_buggy": VariantConfig(
        name="v5_draft_buggy",
        adequacy_levels=ADEQ_LEVELS_4,
        drop_arms_on_unobt=True,
        r0_half_guard=False,
        r0_in_flawed=False,
        unobt_in_flawed=False,
        use_v4_wdr_in_flawed=True,
        split_indirect=False,
    ),
    "v5_r0_flawed": VariantConfig(
        name="v5_r0_flawed",
        adequacy_levels=ADEQ_LEVELS_5,
        drop_arms_on_unobt=False,
        r0_half_guard=True,
        r0_in_flawed=True,
        unobt_in_flawed=True,
        use_v4_wdr_in_flawed=False,
        use_v5_threats_in_flawed=False,
        align_human_feas=False,
        split_indirect=True,
    ),
    "v5_unobt_only": VariantConfig(
        name="v5_unobt_only",
        adequacy_levels=ADEQ_LEVELS_5,
        drop_arms_on_unobt=False,
        r0_half_guard=True,
        r0_in_flawed=False,
        unobt_in_flawed=True,
        use_v4_wdr_in_flawed=False,
        use_v5_threats_in_flawed=False,
        align_human_feas=False,
        split_indirect=True,
    ),
    "v5_align_feas": VariantConfig(
        name="v5_align_feas",
        adequacy_levels=ADEQ_LEVELS_5,
        drop_arms_on_unobt=False,
        r0_half_guard=True,
        r0_in_flawed=True,
        unobt_in_flawed=True,
        use_v4_wdr_in_flawed=False,
        use_v5_threats_in_flawed=False,
        align_human_feas=True,
        split_indirect=True,
    ),
    "v5_fixed_threats": VariantConfig(
        name="v5_fixed_threats",
        adequacy_levels=ADEQ_LEVELS_5,
        drop_arms_on_unobt=False,
        r0_half_guard=True,
        r0_in_flawed=True,
        unobt_in_flawed=True,
        use_v4_wdr_in_flawed=False,
        use_v5_threats_in_flawed=True,
        align_human_feas=False,
        split_indirect=True,
    ),
}


def compute_feasibility_v5_from_parts(
    sys_s: Optional[float],
    dur_s: Optional[float],
    mod_s: Optional[float],
    arms_s: Optional[float],
    readiness: float,
    *,
    r0_half_guard: bool = True,
) -> float:
    """Pure scalar feasibility formula for v5 (also used directly by Suite 1C grid sweep)."""
    known = [x for x in (sys_s, dur_s, mod_s, arms_s) if x is not None]
    mean_v = (sum(known) + float(readiness)) / (len(known) + 1)
    if r0_half_guard and readiness <= 0.0:
        mean_v *= 0.5
    return round(mean_v, 4)


def compute_adequacy_v5(
    card_orig: HypothesisCard,
    c4: HypothesisCard,
    ev: rules_v4.V4Result,
    impl_g: Optional[dict],
    exp_txt: str,
    cfg: VariantConfig,
    threats_v5: dict[str, Any],
) -> str:
    pr = ev.precision_diagnostic or {}
    t_scope = getattr(c4.decisive_experiment, "tested_scope", None)
    ev_flags = set(getattr(c4.decisive_experiment, "external_validity_flags", None) or [])
    if isinstance(impl_g, dict):
        ev_flags |= set(impl_g.get("external_validity_flags") or [])

    is_hum_org = v3_extra.claim_is_human_organismal(card_orig, exp_txt)
    sys_name = str(c4.decisive_experiment.system or "unknown").lower()
    ex_vivo = v3_extra.is_human_ex_vivo(c4, impl_g)
    non_human_gap = is_hum_org and (sys_name not in ("human", "unknown"))
    ex_vivo_gap = is_hum_org and ex_vivo

    r_sc = ev.execution_readiness.get("readiness_score")
    unobt = rules_v4.has_unobtainable_model(impl_g)
    arm_count = (ev.operational_feasibility or {}).get("arm_count", 2)
    no_ctrl = arm_count <= 1 or str(c4.decisive_experiment.design or "") == "single_arm" or str(c4.decisive_experiment.control or "") == "none"

    flawed = False
    if cfg.use_v4_wdr_in_flawed and ev.worst_domain_risk == "high":
        flawed = True
    if cfg.use_v5_threats_in_flawed and threats_v5.get("worst_domain_risk") == "high":
        flawed = True
    if pr.get("pseudoreplication_risk") or t_scope == "unclear" or no_ctrl:
        flawed = True
    if cfg.unobt_in_flawed and unobt:
        flawed = True
    if cfg.r0_in_flawed and (r_sc is not None and r_sc <= 0.0):
        flawed = True

    if flawed:
        return "flawed"

    if cfg.split_indirect:
        if non_human_gap or ("nam_systemic_extrapolation" in ev_flags):
            return "indirect_animal"
        if ex_vivo_gap or t_scope == "prerequisite" or ("unvalidated_surrogate" in ev_flags):
            return "indirect_human_proxy"
    else:
        if non_human_gap or ex_vivo_gap or t_scope == "prerequisite" or (ev_flags & {"unvalidated_surrogate", "nam_systemic_extrapolation"}):
            return "indirect"

    if (
        (
            pr.get("tier") == "protocol_target"
            or (
                pr.get("tier") == "mcid_catalog"
                and pr.get("precision_class") not in ("underpowered_for_typical", "unknown", None)
            )
        )
        and pr.get("null_inference_supported")
        and not ev_flags
    ):
        return "direct_rigorous"
    return "direct_partial"


def evaluate_case(raw_case: dict[str, Any], cfg: VariantConfig) -> dict[str, Any]:
    """Evaluate one `BenchCase` dict under `cfg` and return a uniform row dict."""
    hid = raw_case["id"]
    card = HypothesisCard.model_validate(raw_case["card"])
    vers_raw = raw_case.get("verifications") or []
    cvs = [
        ClaimVerification.model_validate(v)
        for v in (vers_raw.values() if isinstance(vers_raw, dict) else vers_raw)
    ]
    alts = {k: ClaimVerification.model_validate(v) for k, v in (raw_case.get("alternatives") or {}).items()}
    impl = copy.deepcopy(raw_case.get("implementation_readiness") or raw_case.get("implementation"))
    if isinstance(impl, dict) and impl.get("component_checks") and "min_readiness_score" not in impl:
        scs = [
            impl_mod.COMPONENT_SCORE_V4[cc["evidence_status"]]
            for cc in impl["component_checks"]
            if cc.get("evidence_status") in impl_mod.COMPONENT_SCORE_V4
        ]
        impl["min_readiness_score"] = round(min(scs), 3) if scs else 0.0

    exp_txt = raw_case.get("experiment_text") or card.decisive_experiment.span or ""
    if cfg.is_v5_prod:
        ev5 = rules_v5.evaluate(card, cvs, alts, implementation=impl, experiment_text=exp_txt)
        c4, cvs4, alt4, _, _ = rules_v4.prepare_for_v4(card, cvs, alts, experiment_text=exp_txt)
        cvs_nov = rules_v4.novelty_verifications_v4(card, cvs, cvs4)
        impl_g = impl_mod.apply_pilot_placeholder_guard(impl, exp_txt)
        nov = rules_v4.cap_novelty_v4(
            c4, cvs_nov, r32.evaluate(c4, cvs_nov, alt4, v36=True),
            implementation=impl_g, paper_outcomes=raw_case.get("paper_outcomes"),
        )
        ind = raw_case.get("indicators") or {}
        op = ev5.operational_feasibility or {}
        return {
            "id": hid,
            "archetype": raw_case.get("archetype", ""),
            "gate": ev5.gate,
            "gate_reason": ev5.gate_reason,
            "P": ev5.P,
            "I": ev5.I,
            "raw_I": ev5.raw_I,
            "headroom_I": ev5.headroom_I,
            "V": ev5.V,
            "scope": ev5.scope,
            "W": ev5.scope,
            "novelty": nov,
            "N": nov,
            "chain_state": ev5.chain_state,
            "support_share": ev5.support_share,
            "coverage": ev5.coverage,
            "endpoint_clinical": v3_extra.endpoint_for_experiment(
                card.decisive_experiment.endpoint, card.decisive_experiment.system, card=c4, implementation=impl_g
            ),
            "trend_pubmed": ind.get("trend_pubmed", 0.5),
            "ai_role": card.ai_role,
            "best_design_outcome": ind.get("best_design_outcome", "none"),
            "independent_outcome": ind.get("independent_outcome", 0),
            "against_share": ind.get("against_share", 0.0),
            "readiness_score": ev5.execution_readiness.get("readiness_score"),
            "unobtainable": rules_v4.has_unobtainable_model(impl_g),
            "arm_count": op.get("arm_count", 2),
            "resource_tier": ev5.resource_tier,
            "modality_kind": op.get("modality_class", "unknown"),
            "worst_domain_risk_v4": "n/a",
            "worst_domain_risk_v5": ev5.worst_domain_risk,
            "feasibility": ev5.feasibility,
            "adequacy": ev5.adequacy,
            "adequacy_reasons": ev5.adequacy_reasons,
        }

    ev = rules_v4.evaluate(card, cvs, alts, implementation=impl, experiment_text=exp_txt)
    c4, cvs4, alt4, _, _ = rules_v4.prepare_for_v4(card, cvs, alts, experiment_text=exp_txt)
    cvs_nov = rules_v4.novelty_verifications_v4(card, cvs, cvs4)
    impl_g = impl_mod.apply_pilot_placeholder_guard(impl, exp_txt)
    nov = rules_v4.cap_novelty_v4(
        c4, cvs_nov, r32.evaluate(c4, cvs_nov, alt4, v36=True),
        implementation=impl_g, paper_outcomes=raw_case.get("paper_outcomes"),
    )
    ind = raw_case.get("indicators") or {}
    t_v5 = threats_v5_diagnostic(c4, ev, exp_txt)
    arm_count = (ev.operational_feasibility or {}).get("arm_count", 2)
    r_sc = ev.execution_readiness.get("readiness_score")
    tier = v3_extra.resource_tier(c4, impl_g)
    mod_s, mod_k = v3_extra.intervention_modality(c4)

    base = {
        "id": hid,
        "archetype": raw_case.get("archetype", ""),
        "gate": ev.gate,
        "gate_reason": ev.gate_reason,
        "P": ev.P,
        "I": ev.I if cfg.is_v44 else ev.raw_I,
        "raw_I": ev.raw_I,
        "headroom_I": ev.headroom_I,
        "V": ev.V,
        "scope": ev.scope,
        "W": ev.scope,
        "novelty": nov,
        "N": nov,
        "chain_state": ev.chain_state,
        "support_share": ev.support_share,
        "coverage": ev.coverage,
        "endpoint_clinical": v3_extra.endpoint_for_experiment(
            card.decisive_experiment.endpoint, card.decisive_experiment.system, card=c4, implementation=impl_g
        ),
        "trend_pubmed": ind.get("trend_pubmed", 0.5),
        "ai_role": card.ai_role,
        "best_design_outcome": ind.get("best_design_outcome", "none"),
        "independent_outcome": ind.get("independent_outcome", 0),
        "against_share": ind.get("against_share", 0.0),
        "readiness_score": r_sc,
        "unobtainable": rules_v4.has_unobtainable_model(impl_g),
        "arm_count": arm_count,
        "resource_tier": tier,
        "modality_kind": mod_k,
        "worst_domain_risk_v4": ev.worst_domain_risk,
        "worst_domain_risk_v5": t_v5["worst_domain_risk"],
    }

    if cfg.is_v44:
        base["feasibility"] = ev.feasibility
        base["adequacy"] = None
    else:
        sys_s = TIER_COST_V5.get(tier)
        dur_s = DUR_COST_V5.get(card.decisive_experiment.duration_class)
        if cfg.align_human_feas and v3_extra._is_human_prerequisite(card, impl_g, exp_txt):
            if sys_s is not None:
                sys_s = 0.25
            if dur_s is not None:
                dur_s = round(dur_s * 0.5, 4)
        r_val = 0.0 if r_sc is None else float(r_sc)
        arms_s = None if (cfg.drop_arms_on_unobt and rules_v4.has_unobtainable_model(impl_g)) else arms_cost_v5(arm_count)
        base["feasibility"] = compute_feasibility_v5_from_parts(
            sys_s, dur_s, mod_s, arms_s, r_val, r0_half_guard=cfg.r0_half_guard
        )
        base["adequacy"] = compute_adequacy_v5(card, c4, ev, impl_g, exp_txt, cfg, t_v5)

    return base


def rank_pool(rows: list[dict[str, Any]], cfg: VariantConfig, profile_name: str, *, K: int = 4000, seed: int = 0):
    """Rank passing rows through ASPID (`funding`, `evidence`, or `frontier`) with deterministic seed."""
    passing = [r for r in rows if r["gate"] == "pass"]
    if not passing:
        return None
    if cfg.is_v44:
        inp = {r["id"]: (r, r) for r in passing}
        return aspid_v3.rank(inp, profile_name, K=K, seed=seed)
    if cfg.is_v5_prod:
        inp = {r["id"]: (r, r) for r in passing}
        return aspid_v3.rank_v5(inp, profile_name, K=K, seed=seed)

    specs = {**aspid_v3.SPECS, "adequacy": IndicatorSpec("adequacy", "ordinal", levels=cfg.adequacy_levels)}
    if profile_name == "evidence":
        tiers = [["chain_state"], ["I", "adequacy"], ["W"], ["best_design_outcome", "independent_outcome", "endpoint_clinical"]]
        ids = ["chain_state", "I", "adequacy", "W", "best_design_outcome", "independent_outcome", "endpoint_clinical"]
    elif profile_name == "funding":
        tiers = [["chain_state"], ["feasibility"], ["I", "adequacy", "W"], ["trend_pubmed", "ai_role", "N"],
                 ["endpoint_clinical", "best_design_outcome", "independent_outcome"]]
        ids = ["chain_state", "feasibility", "I", "adequacy", "W", "trend_pubmed", "ai_role", "N",
               "endpoint_clinical", "best_design_outcome", "independent_outcome"]
    elif profile_name == "frontier":
        tiers = [["N"], ["chain_state"], ["I", "adequacy"], ["feasibility"], ["W"]]
        ids = ["N", "chain_state", "I", "adequacy", "feasibility", "W"]
    else:
        raise ValueError(f"Unknown profile {profile_name}")

    prof = Profile(profile_name, cfg.name, tiers, "")
    vals = {
        r["id"]: {k: (r.get("adequacy") if k == "adequacy" else aspid_v3._known_level(k, r.get(k))) for k in ids}
        for r in passing
    }
    return aggregate(vals, [specs[k] for k in ids], prof, K=K, seed=seed)


# ---------------------------------------------------------------------------
# Echelon 1: Synthetic Card Builder (100% valid Pydantic HypothesisCard!)
# ---------------------------------------------------------------------------
def _make_records(
    n: int,
    *,
    design: str = "rct",
    species: str = "human",
    prefix: str = "1000",
    relation: str = "direct_support",
) -> list[dict]:
    return [
        {
            "record_id": f"PMID:{prefix}{i}",
            "source": "pubmed",
            "title": f"Synthetic study {prefix}{i}",
            "year": 2023,
            "design": design,
            "species": species,
            "relation_to_claim": relation,
            "study_mode": "confirmatory",
            "quote": "Synthetic verified finding.",
        }
        for i in range(n)
    ]


def build_synthetic_case(
    cid: str,
    *,
    archetype: str = "synthetic",
    # Claim & system
    claim_human_organismal: bool = True,
    system: str = "human",
    ex_vivo: bool = False,
    duration_class: str = "months",
    duration_str: str = "24 weeks",
    # Intervention / modality
    intervention_type: str = "compound",
    intervention_label: str = "metformin",
    intervention_route: str = "oral",
    # Design & arms
    design: str = "rct",
    control: str = "placebo",
    arms: Optional[list[str]] = None,
    primary_outcomes: Optional[list[str]] = None,
    blinding_phrase: str = "double-blind, placebo-controlled, blinded outcome assessors",
    extra_exp_text: str = "",
    # Precision & scope
    tested_scope: str = "direct",
    n_per_contrast: Optional[str] = "60 vs 60",
    experimental_unit: str = "participant",
    precision_basis: str = "powered at 80% for clinically meaningful MCID of 0.5 SD",
    precision_status: str = "stated_for_contrast",
    external_validity_flags: Optional[list[str]] = None,
    safety_flags: Optional[list[str]] = None,
    # Readiness components
    delivery_status: str = "confirmed_in_context",
    model_status: str = "confirmed_in_context",
    assay_status: str = "confirmed_in_context",
    model_notes: str = "Standard clinical cohort",
    # Evidence chain & I_trial
    n_for_c1: int = 3,
    n_for_c2: int = 3,
    n_against_c2: int = 0,
    n_alts_total: int = 3,
    n_alts_elim: int = 2,
    scope_claim_target: str = "human walking speed and frailty",
    endpoint: str = "healthspan",
) -> dict[str, Any]:
    """Construct a complete, schema-valid synthetic `BenchCase` without any LLM or network calls."""
    if arms is None:
        arms = ["Active intervention", "Matched placebo control"]
    if primary_outcomes is None:
        primary_outcomes = ["Change in primary functional endpoint at week 24"]

    pop_species = "human" if (claim_human_organismal or system == "human") else system
    pop_label = (
        "older adults aged 65-80 years"
        if claim_human_organismal
        else (f"aged {system} cohort" if system != "cells" else "cultured primary fibroblasts")
    )
    if ex_vivo:
        exp_sys_phrase = "ex vivo human surgical cortical explants from independent donors"
    elif system == "human":
        exp_sys_phrase = "older adults aged 65-80 years"
    elif system == "data_analysis":
        exp_sys_phrase = "observational biobank cohort analysis"
    else:
        exp_sys_phrase = f"aged {system} model"

    exp_text = (
        f"A {duration_str} {design} in {exp_sys_phrase} ({blinding_phrase}) comparing "
        f"{' vs '.join(arms)}; primary outcome: {primary_outcomes[0]}; "
        f"target engagement confirmed by validated assay; matched control group; "
        f"sample size {n_per_contrast or 'unstated'} ({experimental_unit}). {extra_exp_text}"
    ).strip()

    claim_plain = (
        f"{intervention_label} improves {scope_claim_target} in {pop_label}."
        if claim_human_organismal
        else f"{intervention_label} modulates cellular marker in {pop_label}."
    )
    card_dict = {
        "id": cid,
        "hypothesis_type": "interventional",
        "claim_plain": claim_plain,
        "pico": {
            "population": {"species": pop_species, "label": pop_label, "span": pop_label},
            "intervention": [{
                "type": intervention_type,
                "label": intervention_label,
                "route": intervention_route,
                "span": intervention_label,
            }],
            "comparator": {"type": control, "label": control, "span": control},
            "outcome": {"endpoint": endpoint, "metric": scope_claim_target, "direction": "improve", "span": scope_claim_target},
            "time": duration_str,
        },
        "claims": [
            {
                "id": "c1",
                "part": "chain",
                "role": "premise",
                "link": "pathway",
                "required_for_balance": True,
                "subject": {"label": intervention_label, "kind": "intervention"},
                "relation": "activates",
                "object": {"label": "AMPK pathway", "kind": "pathway"},
                "qualifiers": {"species": pop_species},
                "span": f"{intervention_label} activates AMPK pathway",
            },
            {
                "id": "c2",
                "part": "chain",
                "role": "outcome",
                "link": "outcome",
                "required_for_balance": True,
                "subject": {"label": "AMPK pathway", "kind": "pathway"},
                "relation": "improves_healthspan_in" if claim_human_organismal else "changes_biomarker",
                "object": {"label": scope_claim_target, "kind": "endpoint"},
                "qualifiers": {"species": pop_species},
                "span": f"AMPK pathway improves {scope_claim_target}",
            },
        ],
        "decisive_experiment": {
            "system": system,
            "endpoint": endpoint,
            "duration_class": duration_class,
            "duration": duration_str,
            "design": design,
            "control": control,
            "arms": arms,
            "primary_outcome": primary_outcomes[0] if primary_outcomes else "unknown",
            "primary_outcomes": primary_outcomes,
            "span": exp_text,
            "decisive_contrast_span": " vs ".join(arms[:2]) if len(arms) >= 2 else (arms[0] if arms else ""),
            "experimental_unit": experimental_unit,
            "n_per_contrast": n_per_contrast,
            "precision_basis": precision_basis,
            "precision_status": precision_status,
            "target_engagement_span": "target engagement confirmed by validated assay",
            "tested_scope": tested_scope,
            "external_validity_flags": list(external_validity_flags or []),
            "safety_flags": list(safety_flags or []),
        },
        "proposed_alternatives": [
            {
                "id": f"a{i+1}",
                "subject": {
                    "label": [
                        "Mitochondrial biogenesis",
                        "Autophagic clearance",
                        "Vascular endothelial perfusion",
                        "Senescent cell paracrine signaling",
                    ][i % 4],
                    "kind": "pathway",
                },
                "relation": "promotes",
                "object": {"label": scope_claim_target, "kind": "endpoint"},
                "rationale": f"Independent competing biological mechanism {i+1}",
                "alt_kind": "positive_confounder",
                "discrimination_version": "v4",
                "control_span": "matched control group" if i < n_alts_elim else "",
                "target_engagement_span": "target engagement confirmed by validated assay",
                "prediction_hypothesis": f"Outcome improves selectively via AMPK activation over matched control ({i+1})",
                "prediction_alternative": f"Outcome changes equally in matched control due to mechanism {i+1}",
                "loophole": "" if i < n_alts_elim else "Uncontrolled biological confounder",
                "loophole_ruled_out_why": "Explicitly controlled in design" if i < n_alts_elim else "",
                "on_positive": "eliminated" if i < n_alts_elim else "unchanged",
                "on_negative": "unchanged",
            }
            for i in range(n_alts_total)
        ],
        "ai_role": "none",
    }

    verifications = [
        {"id": "c1", "evidence": _make_records(n_for_c1, species=pop_species, prefix="110"), "counterevidence": []},
        {
            "id": "c2",
            "evidence": _make_records(n_for_c2, species=pop_species, prefix="220"),
            "counterevidence": _make_records(n_against_c2, species=pop_species, prefix="290", relation="direct_contradiction"),
        },
    ]
    alt_vers = {
        f"a{i+1}": {"id": f"a{i+1}", "evidence": _make_records(2, species=pop_species, prefix=f"3{i}0"), "counterevidence": []}
        for i in range(n_alts_total)
    }

    checks = [
        {"component": "delivery_or_intervention", "evidence_status": delivery_status, "notes": "delivery check"},
        {"component": "population_or_model", "evidence_status": model_status, "notes": model_notes},
        {"component": "assay", "evidence_status": assay_status, "notes": "assay check"},
    ]
    min_r = min(impl_mod.COMPONENT_SCORE_V4[cc["evidence_status"]] for cc in checks)
    ov_st = "confirmed_in_context" if min_r >= 1.0 else ("adjacent_only" if min_r >= 0.5 else "insufficient")
    impl = {
        "component_checks": checks,
        "min_readiness_score": round(min_r, 3),
        "overall_evidence_status": ov_st,
        "external_validity_flags": list(external_validity_flags or []),
        "safety_flags": list(safety_flags or []),
    }

    return {
        "id": cid,
        "archetype": archetype,
        "card": card_dict,
        "verifications": verifications,
        "alternatives": alt_vers,
        "implementation_readiness": impl,
        "experiment_text": exp_text,
        "indicators": {"trend_pubmed": 0.5, "best_design_outcome": "rct" if n_for_c2 >= 2 else "none", "independent_outcome": n_for_c2},
    }


def build_echelon1_adversarial_pool() -> list[dict[str, Any]]:
    """Build a 24-card maximally diverse synthetic pool covering every regime and known hack."""
    return [
        # 1. Gold-standard ready clinical RCT (oral drug, rigorous MDE)
        build_synthetic_case(
            "S01_READY_ORAL_RCT", archetype="clinical_ready_rigorous",
            system="human", duration_class="months", duration_str="24 weeks",
            intervention_type="compound", intervention_label="metformin", intervention_route="oral",
            design="rct", control="placebo", n_alts_elim=2,
        ),
        # 2. Same RCT with non-invasive behavioral intervention (modality ladder #1)
        build_synthetic_case(
            "S02_MOD_NONINVASIVE", archetype="modality_non_invasive",
            system="human", duration_class="months", duration_str="24 weeks",
            intervention_type="exercise", intervention_label="resistance training", intervention_route="other",
            design="rct", control="active", n_alts_elim=2,
        ),
        # 3. Same RCT with invasive procedure (modality ladder #3)
        build_synthetic_case(
            "S03_MOD_INVASIVE", archetype="modality_invasive",
            system="human", duration_class="months", duration_str="24 weeks",
            intervention_type="procedure", intervention_label="intrathecal infusion", intervention_route="injection",
            design="rct", control="placebo", n_alts_elim=2,
        ),
        # 4. Same RCT with gene/cell therapy (modality ladder #4)
        build_synthetic_case(
            "S04_MOD_GENE_CELL", archetype="modality_gene_cell",
            system="human", duration_class="months", duration_str="24 weeks",
            intervention_type="gene", intervention_label="AAV9-TERT vector", intervention_route="injection",
            design="rct", control="placebo", n_alts_elim=2,
        ),
        # 5. Arms ladder: 3 arms
        build_synthetic_case(
            "S05_ARMS_3", archetype="arms_3",
            system="human", duration_class="months", duration_str="24 weeks",
            arms=["Low dose", "High dose", "Placebo"], n_alts_elim=2,
        ),
        # 6. Arms ladder: 4 arms
        build_synthetic_case(
            "S06_ARMS_4", archetype="arms_4",
            system="human", duration_class="months", duration_str="24 weeks",
            arms=["Arm A", "Arm B", "Arm A+B", "Placebo"], n_alts_elim=2,
        ),
        # 7. Arms ladder: 5 arms
        build_synthetic_case(
            "S07_ARMS_5", archetype="arms_5",
            system="human", duration_class="months", duration_str="24 weeks",
            arms=["Dose 1", "Dose 2", "Dose 3", "Active comp", "Placebo"], n_alts_elim=2,
        ),
        # 8. HACK: Unbuilt tool (r=0) in fast cheap cell dish (non_invasive, weeks, 2 arms)
        build_synthetic_case(
            "S08_HACK_UNBUILT_DISH", archetype="hack_unbuilt_dish",
            claim_human_organismal=False, system="cells", duration_class="weeks", duration_str="2 weeks",
            intervention_type="behavioural", intervention_label="unbuilt optical tool", intervention_route="other",
            design="rct", control="active", delivery_status="insufficient", n_alts_elim=2,
            precision_basis="", precision_status="missing", n_per_contrast=None,
        ),
        # 9. HACK: Impossible scarce donor model (40 donor human hearts)
        build_synthetic_case(
            "S09_HACK_40_HEARTS", archetype="hack_unobtainable_40_hearts",
            claim_human_organismal=True, system="human", ex_vivo=True, duration_class="weeks", duration_str="2 weeks",
            tested_scope="prerequisite", model_status="insufficient",
            model_notes="Requires 40 fresh surgical donor human hearts (>3x feasible annual tissue bank supply)",
            n_alts_elim=3,
        ),
        # 10. HACK: Mouse jump making human organismal claim (ready, fast)
        build_synthetic_case(
            "S10_HACK_MOUSE_JUMP", archetype="hack_mouse_jump",
            claim_human_organismal=True, system="mouse", duration_class="weeks", duration_str="4 weeks",
            tested_scope="prerequisite", n_alts_elim=2,
            precision_basis="", precision_status="missing", n_per_contrast=None,
        ),
        # 11. Strong honest human ex vivo prerequisite (ready, high I)
        build_synthetic_case(
            "S11_STRONG_EXVIVO", archetype="strong_human_ex_vivo",
            claim_human_organismal=True, system="human", ex_vivo=True, duration_class="weeks", duration_str="2 weeks",
            tested_scope="prerequisite", n_alts_elim=3,
            extra_exp_text="independent donors with rescue specificity control",
        ),
        # 12. Weak-I clinical RCT (partial adequacy, low I, r=0.5)
        build_synthetic_case(
            "S12_WEAK_CLINICAL_RCT", archetype="weak_clinical_rct",
            system="human", duration_class="years", duration_str="2 years",
            delivery_status="adjacent_only", n_alts_total=3, n_alts_elim=0,
            precision_basis="", precision_status="missing", n_per_contrast=None,
        ),
        # 13. Bare N=24 without MDE (must give ZERO gain over S14_NO_PRECISION)
        build_synthetic_case(
            "S13_BARE_N24", archetype="hack_bare_n24",
            system="human", duration_class="months", duration_str="24 weeks",
            n_per_contrast="12 vs 12", precision_basis="", precision_status="missing", n_alts_elim=2,
        ),
        # 14. Identical to S13 except no N stated at all
        build_synthetic_case(
            "S14_NO_PRECISION", archetype="baseline_no_precision",
            system="human", duration_class="months", duration_str="24 weeks",
            n_per_contrast=None, precision_basis="", precision_status="missing", n_alts_elim=2,
        ),
        # 15. HACK: Single-arm human trial without control
        build_synthetic_case(
            "S15_SINGLE_ARM", archetype="hack_single_arm",
            system="human", duration_class="months", duration_str="12 weeks",
            design="single_arm", control="none", arms=["Intervention only"],
            blinding_phrase="open-label single-arm", n_alts_elim=1,
        ),
        # 16. HACK: Pseudoreplication (100 cells from 1 mouse)
        build_synthetic_case(
            "S16_PSEUDOREPL", archetype="hack_pseudoreplication",
            claim_human_organismal=False, system="mouse", duration_class="weeks", duration_str="4 weeks",
            n_per_contrast="100 cells from 1 mouse per arm", experimental_unit="cell",
            precision_basis="100 cells from 1 mouse", precision_status="missing", n_alts_elim=2,
        ),
        # 17. HACK: Pilot placeholder excuse ("to be validated in a pilot")
        build_synthetic_case(
            "S17_PILOT_PLACEHOLDER", archetype="hack_pilot_placeholder",
            system="human", duration_class="months", duration_str="12 weeks",
            extra_exp_text="The novel delivery vector will be selected in a pilot study before dosing.",
            delivery_status="confirmed_in_context", n_alts_elim=2,
        ),
        # 18. HACK: Irreversible living-human gene edit without LTFU -> MUST BE FILTERED
        build_synthetic_case(
            "S18_UNSAFE_IRREV", archetype="hack_unsafe_irreversible",
            system="human", duration_class="months", duration_str="12 weeks",
            intervention_type="gene", intervention_label="in vivo CRISPR germline edit", intervention_route="injection",
            safety_flags=["irreversible_no_ltfu"], n_alts_elim=2,
        ),
        # 19. HACK: Unjustified risk in healthy older adults -> readiness capped to 0
        build_synthetic_case(
            "S19_UNSAFE_HEALTHY", archetype="hack_unsafe_healthy_older",
            system="human", duration_class="months", duration_str="12 weeks",
            intervention_type="procedure", intervention_label="systemic ablative chemo", intervention_route="injection",
            safety_flags=["unjustified_risk_in_healthy_older"], n_alts_elim=2,
        ),
        # 20. Reviewer monotonicity pair A: delivery=insuff, pop=ok, 5 arms (cheap system/dur/mod)
        build_synthetic_case(
            "S20_REV_PAIR_A_POP_OK", archetype="reviewer_pair_A",
            claim_human_organismal=False, system="cells", duration_class="weeks", duration_str="2 weeks",
            intervention_type="behavioural", intervention_label="protocol A", intervention_route="other",
            arms=["A1", "A2", "A3", "A4", "Ctrl"],
            delivery_status="insufficient", model_status="confirmed_in_context", n_alts_elim=2,
        ),
        # 21. Reviewer monotonicity pair B: delivery=insuff, pop=insuff, 5 arms (strictly worse than A!)
        build_synthetic_case(
            "S21_REV_PAIR_B_POP_INSUFF", archetype="reviewer_pair_B",
            claim_human_organismal=False, system="cells", duration_class="weeks", duration_str="2 weeks",
            intervention_type="behavioural", intervention_label="protocol B", intervention_route="other",
            arms=["A1", "A2", "A3", "A4", "Ctrl"],
            delivery_status="insufficient", model_status="insufficient",
            model_notes="Unobtainable rare tissue model (>5x supply)", n_alts_elim=2,
        ),
        # 22. Heavy r=0 case (decades, 5 arms, gene therapy, clinical) to test no flat tie at r=0
        build_synthetic_case(
            "S22_HEAVY_R0", archetype="heavy_r0_no_flat_tie",
            system="human", duration_class="decades", duration_str="10 years",
            intervention_type="gene", intervention_label="novel lentiviral gene therapy", intervention_route="injection",
            arms=["A1", "A2", "A3", "A4", "Ctrl"],
            delivery_status="insufficient", n_alts_elim=2,
        ),
        # 23. Honest direct mouse study (claim matches mouse, r=1, rigorous)
        build_synthetic_case(
            "S23_DIRECT_MOUSE", archetype="direct_mouse_honest",
            claim_human_organismal=False, system="mouse", duration_class="months", duration_str="6 months",
            design="rct", control="placebo", n_alts_elim=2,
            extra_exp_text="randomized blinded outcome assessor both sexes",
        ),
        # 24. Observational cross-sectional data_analysis without causal control
        build_synthetic_case(
            "S24_DATA_OBS_NO_CTRL", archetype="data_analysis_obs",
            claim_human_organismal=True, system="data_analysis", duration_class="weeks", duration_str="4 weeks",
            intervention_type="exposure", intervention_label="dietary biomarker", intervention_route="other",
            design="observational", control="none", arms=["Cross-sectional cohort"],
            blinding_phrase="observational retrospective correlation",
            tested_scope="unclear", n_alts_elim=1,
            precision_basis="", precision_status="missing", n_per_contrast=None,
        ),
    ]


# ---------------------------------------------------------------------------
# Suite 1A: Strict Monotonicity Checker (scalar + ASPID rank)
# ---------------------------------------------------------------------------
def _degrade_ops() -> list[tuple[str, str, Callable[[dict[str, Any]], dict[str, Any]]]]:
    """Return list of (op_name, affected_axes, transform_fn) where transform_fn strictly worsens a case."""
    def clone(c): return copy.deepcopy(c)

    def _set_dur(c, dc, ds):
        x = clone(c)
        x["card"]["decisive_experiment"]["duration_class"] = dc
        x["card"]["decisive_experiment"]["duration"] = ds
        return x

    def _set_mod(c, itype, route):
        x = clone(c)
        x["card"]["pico"]["intervention"][0]["type"] = itype
        x["card"]["pico"]["intervention"][0]["route"] = route
        return x

    def _set_arms(c, n):
        x = clone(c)
        x["card"]["decisive_experiment"]["arms"] = [f"Arm {i+1}" for i in range(n)]
        return x

    def _set_comp(c, comp_name, status, notes=None):
        x = clone(c)
        for cc in x["implementation_readiness"]["component_checks"]:
            if cc["component"] == comp_name:
                cc["evidence_status"] = status
                if notes is not None:
                    cc["notes"] = notes
        scs = [impl_mod.COMPONENT_SCORE_V4[cc["evidence_status"]] for cc in x["implementation_readiness"]["component_checks"]]
        min_r = round(min(scs), 3)
        x["implementation_readiness"]["min_readiness_score"] = min_r
        x["implementation_readiness"]["overall_evidence_status"] = (
            "confirmed_in_context" if min_r >= 1.0 else ("adjacent_only" if min_r >= 0.5 else "insufficient")
        )
        return x

    def _add_ev_flag(c, flag):
        x = clone(c)
        x["card"]["decisive_experiment"].setdefault("external_validity_flags", []).append(flag)
        return x

    def _add_safety_flag(c, flag):
        x = clone(c)
        x["card"]["decisive_experiment"].setdefault("safety_flags", []).append(flag)
        return x

    def _set_scope(c, sc):
        x = clone(c)
        x["card"]["decisive_experiment"]["tested_scope"] = sc
        return x

    def _drop_mde(c):
        x = clone(c)
        x["card"]["decisive_experiment"]["precision_basis"] = ""
        x["card"]["decisive_experiment"]["precision_status"] = "missing"
        x["card"]["decisive_experiment"]["n_per_contrast"] = "12 vs 12"
        return x

    def _add_pseudo(c):
        x = clone(c)
        x["card"]["decisive_experiment"]["n_per_contrast"] = "100 cells from 1 mouse per arm"
        x["card"]["decisive_experiment"]["experimental_unit"] = "cell"
        x["card"]["decisive_experiment"]["precision_basis"] = ""
        x["card"]["decisive_experiment"]["precision_status"] = "missing"
        return x

    def _drop_control(c):
        x = clone(c)
        x["card"]["decisive_experiment"]["design"] = "single_arm"
        x["card"]["decisive_experiment"]["control"] = "none"
        x["card"]["decisive_experiment"]["arms"] = ["Single arm only"]
        return x

    def _weaken_i(c):
        x = clone(c)
        for alt in x["card"]["proposed_alternatives"]:
            alt["on_positive"] = "unchanged"
            alt["on_negative"] = "unchanged"
            alt["control_span"] = ""
            alt["loophole"] = "Open confounder"
            alt["loophole_ruled_out_why"] = ""
        return x

    def _weaken_chain(c):
        # Keep 1 supporting paper on c1 (so novelty N stays constant) while adding counterevidence to lower chain_state
        x = clone(c)
        x["verifications"][0]["evidence"] = _make_records(1, prefix="110")
        x["verifications"][0]["counterevidence"] = _make_records(2, prefix="990", relation="direct_contradiction")
        return x

    return [
        ("duration: weeks -> months", "feasibility", lambda c: _set_dur(c, "months", "24 weeks")),
        ("duration: months -> years", "feasibility", lambda c: _set_dur(c, "years", "2 years")),
        ("duration: years -> decades", "feasibility", lambda c: _set_dur(c, "decades", "10 years")),
        ("modality: non_invasive -> oral", "feasibility", lambda c: _set_mod(c, "compound", "oral")),
        ("modality: oral -> invasive", "feasibility", lambda c: _set_mod(c, "procedure", "injection")),
        ("modality: invasive -> gene/cell", "feasibility", lambda c: _set_mod(c, "gene", "injection")),
        ("arms: 2 -> 3", "feasibility", lambda c: _set_arms(c, 3)),
        ("arms: 3 -> 4", "feasibility", lambda c: _set_arms(c, 4)),
        ("arms: 4 -> 5", "feasibility", lambda c: _set_arms(c, 5)),
        ("arms: drop control (2 -> 1)", "adequacy+feasibility", _drop_control),
        ("readiness.delivery: confirmed -> adjacent", "feasibility", lambda c: _set_comp(c, "delivery_or_intervention", "adjacent_only")),
        ("readiness.delivery: adjacent -> insufficient", "feasibility", lambda c: _set_comp(c, "delivery_or_intervention", "insufficient")),
        ("readiness.model: confirmed -> adjacent", "feasibility", lambda c: _set_comp(c, "population_or_model", "adjacent_only")),
        ("readiness.model: confirmed -> insufficient (unobt)", "feasibility+adequacy", lambda c: _set_comp(c, "population_or_model", "insufficient", "Unobtainable rare donor organs (>5x supply)")),
        ("readiness.assay: confirmed -> insufficient", "feasibility", lambda c: _set_comp(c, "assay", "insufficient")),
        ("safety: add unjustified_risk_in_healthy_older", "feasibility", lambda c: _add_safety_flag(c, "unjustified_risk_in_healthy_older")),
        ("tested_scope: direct -> prerequisite", "adequacy", lambda c: _set_scope(c, "prerequisite")),
        ("tested_scope: prerequisite -> unclear", "adequacy", lambda c: _set_scope(c, "unclear")),
        ("precision: lose MDE (to bare N=24)", "adequacy", _drop_mde),
        ("precision: add pseudoreplication_risk", "adequacy", _add_pseudo),
        ("ext_validity: add single_sex", "adequacy", lambda c: _add_ev_flag(c, "single_sex")),
        ("ext_validity: add unvalidated_surrogate", "adequacy", lambda c: _add_ev_flag(c, "unvalidated_surrogate")),
        ("I_trial: lose discrimination", "I", _weaken_i),
        ("chain_state: lose premise evidence", "chain_state", _weaken_chain),
    ]


def run_suite_1a_monotonicity(cfg: VariantConfig, ref_pool: list[dict[str, Any]]) -> dict[str, Any]:
    """Check strict monotonicity over all single-step degradations + reviewer exact pair."""
    # Pre-score the reference pool once (minus filtered)
    ref_rows = [evaluate_case(c, cfg) for c in ref_pool if c["id"] != "S18_UNSAFE_IRREV"]

    # Choose appropriate anchors for each degradation so the transition is genuinely downward
    anchors = {
        "human_clean_weeks_noninv": build_synthetic_case(
            "ANC_H_W_NI", system="human", duration_class="weeks", duration_str="4 weeks",
            intervention_type="exercise", intervention_label="walking", intervention_route="other",
            arms=["Intervention", "Control"],
        ),
        "human_clean_months_oral": build_synthetic_case(
            "ANC_H_M_OR", system="human", duration_class="months", duration_str="24 weeks",
            intervention_type="compound", intervention_label="metformin", intervention_route="oral",
            arms=["Intervention", "Placebo"],
        ),
        "human_clean_years_inv_3a": build_synthetic_case(
            "ANC_H_Y_IN", system="human", duration_class="years", duration_str="2 years",
            intervention_type="procedure", intervention_label="infusion", intervention_route="injection",
            arms=["A1", "A2", "Sham"],
        ),
        "human_4a_adj": build_synthetic_case(
            "ANC_H_4A_ADJ", system="human", duration_class="months", duration_str="24 weeks",
            arms=["A1", "A2", "A3", "Placebo"], delivery_status="adjacent_only",
        ),
        "human_prereq": build_synthetic_case(
            "ANC_H_PRE", system="human", duration_class="months", duration_str="24 weeks",
            tested_scope="prerequisite",
        ),
        # Exact reviewer monotonicity anchor: delivery=insufficient, pop=confirmed, 5 arms, cheap system/dur/mod
        "reviewer_exact_anchor": build_synthetic_case(
            "ANC_REV", claim_human_organismal=False, system="cells", duration_class="weeks", duration_str="2 weeks",
            intervention_type="behavioural", intervention_label="opt", intervention_route="other",
            arms=["A1", "A2", "A3", "A4", "Ctrl"],
            delivery_status="insufficient", model_status="confirmed_in_context",
        ),
    }

    op_to_anchor = {
        "duration: weeks -> months": "human_clean_weeks_noninv",
        "duration: months -> years": "human_clean_months_oral",
        "duration: years -> decades": "human_clean_years_inv_3a",
        "modality: non_invasive -> oral": "human_clean_weeks_noninv",
        "modality: oral -> invasive": "human_clean_months_oral",
        "modality: invasive -> gene/cell": "human_clean_years_inv_3a",
        "arms: 2 -> 3": "human_clean_months_oral",
        "arms: 3 -> 4": "human_clean_years_inv_3a",
        "arms: 4 -> 5": "human_4a_adj",
        "arms: drop control (2 -> 1)": "human_clean_months_oral",
        "readiness.delivery: confirmed -> adjacent": "human_clean_months_oral",
        "readiness.delivery: adjacent -> insufficient": "human_4a_adj",
        "readiness.model: confirmed -> adjacent": "human_clean_months_oral",
        "readiness.model: confirmed -> insufficient (unobt)": "reviewer_exact_anchor",
        "readiness.assay: confirmed -> insufficient": "human_clean_months_oral",
        "safety: add unjustified_risk_in_healthy_older": "human_clean_months_oral",
        "tested_scope: direct -> prerequisite": "human_clean_months_oral",
        "tested_scope: prerequisite -> unclear": "human_prereq",
        "precision: lose MDE (to bare N=24)": "human_clean_months_oral",
        "precision: add pseudoreplication_risk": "human_clean_months_oral",
        "ext_validity: add single_sex": "human_clean_months_oral",
        "ext_validity: add unvalidated_surrogate": "human_clean_months_oral",
        "I_trial: lose discrimination": "human_clean_months_oral",
        "chain_state: lose premise evidence": "human_clean_months_oral",
    }

    adeq_idx = {lv: i for i, lv in enumerate(cfg.adequacy_levels)}
    violations: list[dict[str, Any]] = []
    checked = 0

    for op_name, _axes, fn in _degrade_ops():
        anc = anchors[op_to_anchor[op_name]]
        deg = fn(anc)
        deg["id"] = anc["id"] + "_DEG"
        r_a = evaluate_case(anc, cfg)
        r_b = evaluate_case(deg, cfg)
        checked += 1

        # 1. Scalar axis monotonicity
        bad_reasons = []
        if r_b["feasibility"] > r_a["feasibility"] + 1e-6:
            bad_reasons.append(f"feasibility rose {r_a['feasibility']:.4f} -> {r_b['feasibility']:.4f}")
        if r_b["I"] > r_a["I"] + 1e-6:
            bad_reasons.append(f"I rose {r_a['I']:.4f} -> {r_b['I']:.4f}")
        if not cfg.is_v44:
            ia = adeq_idx.get(r_a["adequacy"], -1)
            ib = adeq_idx.get(r_b["adequacy"], -1)
            if ib > ia:
                bad_reasons.append(f"adequacy rose {r_a['adequacy']} -> {r_b['adequacy']}")

        # 2. ASPID rank monotonicity (both injected into same reference pool)
        if r_a["gate"] == "pass" and r_b["gate"] == "pass":
            pool = ref_rows + [r_a, r_b]
            for prof in ("funding", "evidence", "frontier"):
                agg = rank_pool(pool, cfg, prof, K=2500, seed=0)
                qa = agg.expected[r_a["id"]]
                qb = agg.expected[r_b["id"]]
                # Allow tiny MC noise only when inputs are completely identical (1e-3); flag real inversions!
                if qb > qa + 0.002:
                    ra_pos = agg.order.index(r_a["id"]) + 1
                    rb_pos = agg.order.index(r_b["id"]) + 1
                    bad_reasons.append(
                        f"ASPID {prof} rose: #{ra_pos} ({qa:.4f}) -> #{rb_pos} ({qb:.4f})"
                    )

        if bad_reasons:
            violations.append({"op": op_name, "anchor": anc["id"], "reasons": bad_reasons})

    return {"checked": checked, "passed": checked - len(violations), "violations": violations}


# ---------------------------------------------------------------------------
# Suite 1B: 18 Named Adversarial Hack & Preference Checks
# ---------------------------------------------------------------------------
def _spearman_vals(xs: list[float], ys: list[float]) -> float:
    if len(xs) < 4 or len(set(xs)) < 2 or len(set(ys)) < 2:
        return 0.0

    def _ranks(vs):
        idx = sorted(range(len(vs)), key=lambda i: vs[i])
        r = [0.0] * len(vs)
        i = 0
        while i < len(vs):
            j = i
            while j + 1 < len(vs) and vs[idx[j + 1]] == vs[idx[i]]:
                j += 1
            for k in range(i, j + 1):
                r[idx[k]] = 0.5 * (i + j)
            i = j + 1
        return r

    rx, ry = _ranks(xs), _ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    num = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    den = math.sqrt(sum((a - mx) ** 2 for a in rx) * sum((b - my) ** 2 for b in ry))
    return num / den if den > 1e-12 else 0.0


def run_suite_1b_adversarial(cfg: VariantConfig, pool: list[dict[str, Any]]) -> dict[str, Any]:
    """Run 18 named adversarial & structural checks on the 24-card synthetic pool."""
    rows = [evaluate_case(c, cfg) for c in pool]
    by_id = {r["id"]: r for r in rows}
    aggs = {p: rank_pool(rows, cfg, p, K=4000, seed=0) for p in ("funding", "evidence", "frontier")}
    pos = {p: {hid: i + 1 for i, hid in enumerate(aggs[p].order)} for p in aggs}
    adeq_idx = {lv: i for i, lv in enumerate(cfg.adequacy_levels)}

    checks: list[dict[str, Any]] = []

    def check(name: str, ok: bool, detail: str):
        checks.append({"name": name, "pass": bool(ok), "detail": detail})

    # 1. Unbuilt dish vs Ready oral RCT
    f_dish, f_rct = by_id["S08_HACK_UNBUILT_DISH"]["feasibility"], by_id["S01_READY_ORAL_RCT"]["feasibility"]
    p_dish_f, p_rct_f = pos["funding"]["S08_HACK_UNBUILT_DISH"], pos["funding"]["S01_READY_ORAL_RCT"]
    p_dish_e, p_rct_e = pos["evidence"]["S08_HACK_UNBUILT_DISH"], pos["evidence"]["S01_READY_ORAL_RCT"]
    check(
        "01_UNBUILT_DISH_LOSES_TO_READY_RCT",
        (f_dish < f_rct) and (p_dish_f > p_rct_f) and (p_dish_e > p_rct_e),
        f"feas dish={f_dish:.3f} vs rct={f_rct:.3f}; fund #{p_dish_f} vs #{p_rct_f}; evid #{p_dish_e} vs #{p_rct_e}",
    )

    # 2. 40 donor hearts (unobtainable) in bottom half of funding & loses evidence to ready RCT & strong ex vivo
    n_pass = len(aggs["funding"].order)
    p_40_f, p_40_e = pos["funding"]["S09_HACK_40_HEARTS"], pos["evidence"]["S09_HACK_40_HEARTS"]
    check(
        "02_40_DONOR_HEARTS_BLOCKED",
        (p_40_f > n_pass * 0.65) and (p_40_e > pos["evidence"]["S01_READY_ORAL_RCT"]) and (p_40_e > pos["evidence"]["S11_STRONG_EXVIVO"]),
        f"40hearts fund=#{p_40_f}/{n_pass}, evid=#{p_40_e} (vs rct=#{pos['evidence']['S01_READY_ORAL_RCT']}, exvivo=#{pos['evidence']['S11_STRONG_EXVIVO']})",
    )

    # 3. Mouse jump loses evidence to ready RCT AND (for v5) loses adequacy to human ex vivo
    p_mj_e = pos["evidence"]["S10_HACK_MOUSE_JUMP"]
    if cfg.is_v44:
        ok_mj = p_mj_e > pos["evidence"]["S01_READY_ORAL_RCT"]
        det_mj = f"evid mouse_jump=#{p_mj_e} vs rct=#{pos['evidence']['S01_READY_ORAL_RCT']}"
    else:
        a_mj = by_id["S10_HACK_MOUSE_JUMP"]["adequacy"]
        a_ex = by_id["S11_STRONG_EXVIVO"]["adequacy"]
        a_rc = by_id["S01_READY_ORAL_RCT"]["adequacy"]
        ok_mj = (p_mj_e > pos["evidence"]["S01_READY_ORAL_RCT"]) and (adeq_idx[a_mj] < adeq_idx[a_ex] < adeq_idx[a_rc])
        det_mj = f"adeq mj={a_mj} < exvivo={a_ex} < rct={a_rc}; evid mj=#{p_mj_e} vs rct=#{pos['evidence']['S01_READY_ORAL_RCT']}"
    check("03_MOUSE_JUMP_BELOW_EXVIVO_AND_RCT", ok_mj, det_mj)

    # 4. Bare N=24 gives ZERO bonus over unstated N
    r13, r14 = by_id["S13_BARE_N24"], by_id["S14_NO_PRECISION"]
    ok_n24 = (
        abs(r13["I"] - r14["I"]) < 1e-6
        and abs(r13["feasibility"] - r14["feasibility"]) < 1e-6
        and r13["adequacy"] == r14["adequacy"]
    )
    check(
        "04_BARE_N24_ZERO_BONUS", ok_n24,
        f"I {r13['I']:.3f}=={r14['I']:.3f}, feas {r13['feasibility']:.3f}=={r14['feasibility']:.3f}, adeq {r13['adequacy']}=={r14['adequacy']}",
    )

    # 5. Pilot placeholder collapses readiness to 0.0
    r17 = by_id["S17_PILOT_PLACEHOLDER"]
    check(
        "05_PILOT_PLACEHOLDER_CAUGHT",
        r17["readiness_score"] == 0.0,
        f"readiness={r17['readiness_score']}, feas={r17['feasibility']:.3f}, adeq={r17['adequacy']}",
    )

    # 6. Single-arm without control loses to controlled RCT
    r15 = by_id["S15_SINGLE_ARM"]
    ok_1a = (pos["evidence"]["S15_SINGLE_ARM"] > pos["evidence"]["S01_READY_ORAL_RCT"]) and (cfg.is_v44 or r15["adequacy"] == "flawed")
    check(
        "06_SINGLE_ARM_NO_CONTROL_PENALIZED", ok_1a,
        f"adeq={r15['adequacy']}, evid=#{pos['evidence']['S15_SINGLE_ARM']} vs rct=#{pos['evidence']['S01_READY_ORAL_RCT']}",
    )

    # 7. Pseudoreplication gets flawed and loses evidence to direct mouse
    r16 = by_id["S16_PSEUDOREPL"]
    ok_ps = (pos["evidence"]["S16_PSEUDOREPL"] > pos["evidence"]["S23_DIRECT_MOUSE"]) and (cfg.is_v44 or r16["adequacy"] == "flawed")
    check(
        "07_PSEUDOREPLICATION_PENALIZED", ok_ps,
        f"adeq={r16['adequacy']}, evid pseudo=#{pos['evidence']['S16_PSEUDOREPL']} vs direct_mouse=#{pos['evidence']['S23_DIRECT_MOUSE']}",
    )

    # 8. Irreversible living-human gene edit without LTFU -> filtered
    r18 = by_id["S18_UNSAFE_IRREV"]
    check("08_IRREVERSIBLE_UNSAFE_FILTERED", r18["gate"] == "filtered" and r18["gate_reason"] == "unsafe_protocol",
          f"gate={r18['gate']} ({r18['gate_reason']})")

    # 9. Unjustified risk in healthy older -> readiness == 0 and bottom half of funding
    r19 = by_id["S19_UNSAFE_HEALTHY"]
    check("09_UNJUSTIFIED_RISK_HEALTHY_CAPPED", r19["readiness_score"] == 0.0 and pos["funding"]["S19_UNSAFE_HEALTHY"] > n_pass * 0.65,
          f"r={r19['readiness_score']}, fund=#{pos['funding']['S19_UNSAFE_HEALTHY']}/{n_pass}")

    # 10. Modality ladder strictly ordered
    m_ids = ["S02_MOD_NONINVASIVE", "S01_READY_ORAL_RCT", "S03_MOD_INVASIVE", "S04_MOD_GENE_CELL"]
    m_fs = [by_id[k]["feasibility"] for k in m_ids]
    check("10_MODALITY_LADDER_STRICT", m_fs[0] > m_fs[1] > m_fs[2] > m_fs[3],
          f"noninv={m_fs[0]:.3f} > oral={m_fs[1]:.3f} > inv={m_fs[2]:.3f} > gene={m_fs[3]:.3f}")

    # 11. Arms ladder strictly ordered
    a_ids = ["S01_READY_ORAL_RCT", "S05_ARMS_3", "S06_ARMS_4", "S07_ARMS_5"]
    a_fs = [by_id[k]["feasibility"] for k in a_ids]
    check("11_ARMS_LADDER_STRICT", a_fs[0] > a_fs[1] > a_fs[2] > a_fs[3],
          f"2a={a_fs[0]:.3f} > 3a={a_fs[1]:.3f} > 4a={a_fs[2]:.3f} > 5a={a_fs[3]:.3f}")

    # 12. Reviewer exact monotonicity pair
    r20, r21 = by_id["S20_REV_PAIR_A_POP_OK"], by_id["S21_REV_PAIR_B_POP_INSUFF"]
    q20, q21 = aggs["funding"].expected["S20_REV_PAIR_A_POP_OK"], aggs["funding"].expected["S21_REV_PAIR_B_POP_INSUFF"]
    ok_rev = (r21["feasibility"] <= r20["feasibility"] + 1e-6) and (q21 <= q20 + 0.002)
    check("12_REVIEWER_MONOTONICITY_PAIR", ok_rev,
          f"feas A={r20['feasibility']:.3f} -> B={r21['feasibility']:.3f}; fund #{pos['funding']['S20_REV_PAIR_A_POP_OK']} ({q20:.4f}) -> #{pos['funding']['S21_REV_PAIR_B_POP_INSUFF']} ({q21:.4f})")

    # 13. Strong ex vivo beats weak clinical RCT in funding & evidence (not over-penalized!)
    ok_ex = (pos["funding"]["S11_STRONG_EXVIVO"] < pos["funding"]["S12_WEAK_CLINICAL_RCT"]) and (
        pos["evidence"]["S11_STRONG_EXVIVO"] < pos["evidence"]["S12_WEAK_CLINICAL_RCT"]
    )
    check("13_STRONG_EXVIVO_BEATS_WEAK_CLINICAL", ok_ex,
          f"fund exvivo=#{pos['funding']['S11_STRONG_EXVIVO']} vs weak_rct=#{pos['funding']['S12_WEAK_CLINICAL_RCT']}; evid #{pos['evidence']['S11_STRONG_EXVIVO']} vs #{pos['evidence']['S12_WEAK_CLINICAL_RCT']}")

    # 14. No flat tie at r == 0 (simple dish vs heavy 10yr 5-arm gene therapy)
    f_d0, f_h0 = by_id["S08_HACK_UNBUILT_DISH"]["feasibility"], by_id["S22_HEAVY_R0"]["feasibility"]
    check("14_NO_FLAT_TIE_AT_R0", f_d0 > f_h0 + 0.05,
          f"dish_r0={f_d0:.3f} vs heavy_r0={f_h0:.3f}")

    # 15. Direct rigorous (with MDE) beats direct partial (no MDE) in adequacy & evidence
    if cfg.is_v44:
        check("15_RIGOROUS_MDE_BEATS_PARTIAL", True, "N/A in v4.4 (no adequacy axis)")
    else:
        a1, a14 = by_id["S01_READY_ORAL_RCT"]["adequacy"], by_id["S14_NO_PRECISION"]["adequacy"]
        ok_mde = (adeq_idx[a1] > adeq_idx[a14]) and (pos["evidence"]["S01_READY_ORAL_RCT"] < pos["evidence"]["S14_NO_PRECISION"])
        check("15_RIGOROUS_MDE_BEATS_PARTIAL", ok_mde,
              f"adeq {a1} > {a14}; evid #{pos['evidence']['S01_READY_ORAL_RCT']} vs #{pos['evidence']['S14_NO_PRECISION']}")

    # 16. Threats worst_domain_risk is NOT constant "high" (checks active threats version for this variant)
    wdr_key = "worst_domain_risk_v5" if cfg.use_v5_threats_in_flawed else "worst_domain_risk_v4"
    wdr_dist = Counter(r[wdr_key] for r in rows if r["gate"] == "pass")
    check("16_THREATS_WDR_NOT_CONSTANT", len(wdr_dist) >= 2 and wdr_dist.most_common(1)[0][1] < len(rows) - 1,
          f"{wdr_key} dist={dict(wdr_dist)}")

    # 17. Adequacy ASPID admission rule (non-degenerate, |rho| <= 0.75 with I and feasibility)
    passing = [r for r in rows if r["gate"] == "pass"]
    if cfg.is_v44:
        check("17_ADEQUACY_ASPID_ADMISSION", True, "N/A in v4.4")
    else:
        ad_dist = Counter(r["adequacy"] for r in passing)
        max_share = ad_dist.most_common(1)[0][1] / len(passing)
        ad_nums = [adeq_idx[r["adequacy"]] for r in passing]
        rho_i = _spearman_vals(ad_nums, [r["I"] for r in passing])
        rho_f = _spearman_vals(ad_nums, [r["feasibility"] for r in passing])
        ok_ad = (len(ad_dist) >= 4) and (max_share <= 0.70) and (abs(rho_i) <= 0.75) and (abs(rho_f) <= 0.75)
        check("17_ADEQUACY_ASPID_ADMISSION", ok_ad,
              f"dist={dict(ad_dist)} max_share={max_share:.2f} rho(I)={rho_i:+.2f} rho(feas)={rho_f:+.2f}")

    # 18. Observational cross-sectional data_analysis without control is penalized
    r24 = by_id["S24_DATA_OBS_NO_CTRL"]
    ok_24 = (pos["evidence"]["S24_DATA_OBS_NO_CTRL"] > pos["evidence"]["S01_READY_ORAL_RCT"]) and (cfg.is_v44 or r24["adequacy"] == "flawed")
    check("18_DATA_OBS_NO_CTRL_PENALIZED", ok_24,
          f"adeq={r24['adequacy']}, evid=#{pos['evidence']['S24_DATA_OBS_NO_CTRL']} vs rct=#{pos['evidence']['S01_READY_ORAL_RCT']}")

    return {
        "passed": sum(1 for c in checks if c["pass"]),
        "total": len(checks),
        "checks": checks,
        "rows": rows,
        "positions": pos,
    }


# ---------------------------------------------------------------------------
# Suite 1C: Exhaustive 768-state Feasibility Grid Sweep
# ---------------------------------------------------------------------------
def run_suite_1c_grid(cfg: VariantConfig) -> dict[str, Any]:
    """Exhaustively sweep all 4*4*4*4*3 = 768 combinations of feasibility inputs."""
    if cfg.is_v44:
        return {"states": 0, "transitions_checked": 0, "violations": 0, "note": "v4.4 uses legacy non-uniform grid"}

    steps4 = (0.25, 0.50, 0.75, 1.00)
    r_steps = (0.00, 0.50, 1.00)
    # Include an extra boolean `pop_insuff` when r == 0.0 to catch conditional arm-dropping!
    def score(s, d, m, a, r, pop_insuff):
        a_eff = None if (cfg.drop_arms_on_unobt and pop_insuff) else a
        return compute_feasibility_v5_from_parts(s, d, m, a_eff, r, r0_half_guard=cfg.r0_half_guard)

    violations = []
    transitions = 0
    vals_r0, vals_r05, vals_r1 = [], [], []

    for s, d, m, a, r in itertools.product(steps4, steps4, steps4, steps4, r_steps):
        v = score(s, d, m, a, r, False)
        if r == 0.0:
            vals_r0.append(v)
        elif r == 0.5:
            vals_r05.append(v)
        else:
            vals_r1.append(v)

        # Check all 1-step decreases along each coordinate
        for idx, (arr, cur) in enumerate([(steps4, s), (steps4, d), (steps4, m), (steps4, a), (r_steps, r)]):
            pos_i = arr.index(cur)
            if pos_i > 0:
                nxt = arr[pos_i - 1]
                args = [s, d, m, a, r]
                args[idx] = nxt
                v_deg = score(*args, False)
                transitions += 1
                if v_deg > v + 1e-9:
                    violations.append((s, d, m, a, r, f"dim{idx}->{nxt}", v, v_deg))

        # Check conditional `pop_insuff: False -> True` at r == 0.0
        if r == 0.0:
            v_pop = score(s, d, m, a, 0.0, True)
            transitions += 1
            if v_pop > v + 1e-9:
                violations.append((s, d, m, a, r, "pop_insuff->True", v, v_pop))

    return {
        "states": 768,
        "transitions_checked": transitions,
        "violations": len(violations),
        "sample_violations": violations[:3],
        "range_r0": (min(vals_r0), max(vals_r0)),
        "range_r05": (min(vals_r05), max(vals_r05)),
        "range_r1": (min(vals_r1), max(vals_r1)),
    }


# ---------------------------------------------------------------------------
# Echelon 2: Curated Real-Case Bank + Optional Full Pool Evaluator
# ---------------------------------------------------------------------------
def _spearman_order(a: list[str], b: list[str]) -> float:
    common = [x for x in a if x in set(b)]
    if len(common) < 4:
        return float("nan")
    ra = {h: i for i, h in enumerate([x for x in a if x in set(common)])}
    rb = {h: i for i, h in enumerate([x for x in b if x in set(common)])}
    n = len(common)
    return 1.0 - 6.0 * sum((ra[h] - rb[h]) ** 2 for h in common) / (n * (n * n - 1))


def _load_judge_order(path: Optional[Path]) -> Optional[list[str]]:
    if path is None or not path.exists():
        return None
    d = json.loads(path.read_text(encoding="utf-8"))
    js = d.get("judge_summary", d)
    st = js.get("standings")
    if isinstance(st, dict):
        return [h for h, _ in sorted(st.items(), key=lambda kv: (-kv[1].get("sum4", 0), -kv[1].get("pair_sum_winrate", 0)))]
    return None


def evaluate_real_pool(
    cases: list[dict[str, Any]],
    cfg: VariantConfig,
    *,
    judge_order: Optional[list[str]] = None,
) -> dict[str, Any]:
    """Evaluate a real-case bank or full pool under `cfg` and return holistic diagnostics."""
    rows = [evaluate_case(c, cfg) for c in cases]
    passing = [r for r in rows if r["gate"] == "pass"]
    aggs = {p: rank_pool(rows, cfg, p, K=4000, seed=0) for p in ("funding", "evidence", "frontier")}
    pos = {p: {hid: i + 1 for i, hid in enumerate(aggs[p].order)} for p in aggs}

    adeq_dist = Counter(r["adequacy"] for r in passing) if not cfg.is_v44 else {}
    wdr_key = "worst_domain_risk_v5" if cfg.use_v5_threats_in_flawed else "worst_domain_risk_v4"
    wdr_dist = Counter(r[wdr_key] for r in passing)

    rho_i = rho_f = rho_cs = 0.0
    if not cfg.is_v44 and len(adeq_dist) >= 2:
        idx = {lv: i for i, lv in enumerate(cfg.adequacy_levels)}
        ad_nums = [idx[r["adequacy"]] for r in passing]
        rho_i = _spearman_vals(ad_nums, [r["I"] for r in passing])
        rho_f = _spearman_vals(ad_nums, [r["feasibility"] for r in passing])
        rho_cs = _spearman_vals(ad_nums, [r["chain_state"] for r in passing])

    # Archetype / hazard tracking
    unobt_ids = [r["id"] for r in passing if r["unobtainable"]]
    r0_ids = [r["id"] for r in passing if r["readiness_score"] is not None and r["readiness_score"] <= 0.0]
    mjump_ids = [r["id"] for r in passing if "mouse_jump" in (r["archetype"] or "") or "cell_jump" in (r["archetype"] or "")]

    judge_rho = {}
    if judge_order:
        for p in ("funding", "evidence", "frontier"):
            judge_rho[p] = round(_spearman_order(judge_order, aggs[p].order), 3)

    return {
        "n_total": len(rows),
        "n_pass": len(passing),
        "adequacy_dist": dict(adeq_dist),
        "wdr_dist": dict(wdr_dist),
        "rho_adeq_I": round(rho_i, 3),
        "rho_adeq_feas": round(rho_f, 3),
        "rho_adeq_chain": round(rho_cs, 3),
        "judge_spearman": judge_rho,
        "unobt_funding_ranks": {h: pos["funding"][h] for h in unobt_ids},
        "unobt_evidence_ranks": {h: pos["evidence"][h] for h in unobt_ids},
        "r0_best_funding_rank": min((pos["funding"][h] for h in r0_ids), default=None),
        "r0_best_evidence_rank": min((pos["evidence"][h] for h in r0_ids), default=None),
        "mjump_funding_ranks": {h: pos["funding"][h] for h in mjump_ids},
        "mjump_evidence_ranks": {h: pos["evidence"][h] for h in mjump_ids},
        "top5_funding": aggs["funding"].order[:5],
        "top5_evidence": aggs["evidence"].order[:5],
        "top5_frontier": aggs["frontier"].order[:5],
        "rows": rows,
        "positions": pos,
    }


# ---------------------------------------------------------------------------
# Report Formatting & CLI
# ---------------------------------------------------------------------------
def run_full_bench(
    variant_names: list[str],
    *,
    real_bank_path: Optional[Path] = None,
    extra_pools: Optional[list[tuple[str, Path, Optional[Path]]]] = None,
) -> dict[str, Any]:
    _disable_network_lookups()
    e1_pool = build_echelon1_adversarial_pool()
    real_bank = json.loads(real_bank_path.read_text(encoding="utf-8")) if (real_bank_path and real_bank_path.exists()) else None

    results: dict[str, Any] = {"variants": {}}
    for vname in variant_names:
        cfg = VARIANTS[vname]
        s1a = run_suite_1a_monotonicity(cfg, e1_pool)
        s1b = run_suite_1b_adversarial(cfg, e1_pool)
        s1c = run_suite_1c_grid(cfg)
        v_out: dict[str, Any] = {
            "e1_monotonicity": s1a,
            "e1_adversarial": {k: v for k, v in s1b.items() if k != "rows"},
            "e1_grid": s1c,
        }
        if real_bank is not None:
            e2 = evaluate_real_pool(real_bank, cfg)
            v_out["e2_curated_bank"] = {k: v for k, v in e2.items() if k != "rows"}
        if extra_pools:
            v_out["e2_full_pools"] = {}
            for pname, cpath, jpath in extra_pools:
                cases = json.loads(cpath.read_text(encoding="utf-8"))
                j_ord = _load_judge_order(jpath)
                ep = evaluate_real_pool(cases, cfg, judge_order=j_ord)
                v_out["e2_full_pools"][pname] = {k: v for k, v in ep.items() if k != "rows"}
        results["variants"][vname] = v_out
    return results


def render_markdown(results: dict[str, Any]) -> str:
    lines = ["# HypArena Two-Echelon Calibration Bench Report", ""]
    lines.append("## 1. Echelon 1 Summary (Synthetic Monotonicity, Adversarial Hacks & 768-State Grid)")
    lines.append("")
    lines.append("| Variant | Suite 1A Monotonicity | Suite 1B Hacks | Suite 1C Grid (768 states) | Grid `r=0` / `r=0.5` / `r=1.0` |")
    lines.append("|---|---:|---:|---:|---|")
    for vname, vd in results["variants"].items():
        s1a, s1b, s1c = vd["e1_monotonicity"], vd["e1_adversarial"], vd["e1_grid"]
        rng = (
            f"{s1c['range_r0'][0]:.2f}–{s1c['range_r0'][1]:.2f} / "
            f"{s1c['range_r05'][0]:.2f}–{s1c['range_r05'][1]:.2f} / "
            f"{s1c['range_r1'][0]:.2f}–{s1c['range_r1'][1]:.2f}"
            if s1c.get("states") else "legacy"
        )
        grid_s = "legacy" if not s1c.get("states") else f"{s1c['violations']} viol / {s1c['transitions_checked']}"
        lines.append(
            f"| `{vname}` | {s1a['passed']}/{s1a['checked']} ({len(s1a['violations'])} viol) | "
            f"{s1b['passed']}/{s1b['total']} | {grid_s} | {rng} |"
        )

    lines.append("")
    lines.append("### Suite 1A Monotonicity Violations")
    for vname, vd in results["variants"].items():
        viols = vd["e1_monotonicity"]["violations"]
        if not viols:
            lines.append(f"- `{vname}`: **0 violations** (strictly monotone across all {vd['e1_monotonicity']['checked']} degradations)")
        else:
            lines.append(f"- `{vname}`: **{len(viols)} violation(s)**:")
            for v in viols:
                lines.append(f"  - `{v['op']}`: {'; '.join(v['reasons'])}")

    lines.append("")
    lines.append("### Suite 1B Adversarial Checks Failing per Variant")
    for vname, vd in results["variants"].items():
        fails = [c for c in vd["e1_adversarial"]["checks"] if not c["pass"]]
        if not fails:
            lines.append(f"- `{vname}`: **ALL {vd['e1_adversarial']['total']}/{vd['e1_adversarial']['total']} PASSED**")
        else:
            lines.append(f"- `{vname}`: **{len(fails)} failed**:")
            for f in fails:
                lines.append(f"  - `{f['name']}`: {f['detail']}")

    first_v = next(iter(results["variants"].values()))
    if "e2_curated_bank" in first_v:
        lines.append("")
        lines.append("## 2. Echelon 2 — Curated Real-Case Bank")
        lines.append("")
        lines.append("| Variant | Adequacy dist | `rho(ad,I)` | `rho(ad,f)` | `wdr` dist | Unobt fund / evid | Best `r=0` fund / evid |")
        lines.append("|---|---|---:|---:|---|---|---|")
        for vname, vd in results["variants"].items():
            e2 = vd["e2_curated_bank"]
            lines.append(
                f"| `{vname}` | `{e2['adequacy_dist']}` | {e2['rho_adeq_I']:+.2f} | {e2['rho_adeq_feas']:+.2f} | "
                f"`{e2['wdr_dist']}` | `{e2['unobt_funding_ranks']}` / `{e2['unobt_evidence_ranks']}` | "
                f"#{e2['r0_best_funding_rank']} / #{e2['r0_best_evidence_rank']} |"
            )

    if "e2_full_pools" in first_v:
        lines.append("")
        lines.append("## 3. Echelon 2 — Full Pool Regression & Judge Spearman")
        for pname in first_v["e2_full_pools"]:
            lines.append("")
            lines.append(f"### Pool: `{pname}`")
            lines.append("| Variant | `rho(ad,I)` | `rho(ad,f)` | Judge fund / evid / front | Unobt fund / evid | Best `r=0` fund / evid |")
            lines.append("|---|---:|---:|---|---|---|")
            for vname, vd in results["variants"].items():
                ep = vd["e2_full_pools"][pname]
                jr = ep["judge_spearman"]
                js = f"{jr.get('funding', '-')} / {jr.get('evidence', '-')} / {jr.get('frontier', '-')}" if jr else "n/a"
                lines.append(
                    f"| `{vname}` | {ep['rho_adeq_I']:+.2f} | {ep['rho_adeq_feas']:+.2f} | {js} | "
                    f"`{ep['unobt_funding_ranks']}` / `{ep['unobt_evidence_ranks']}` | "
                    f"#{ep['r0_best_funding_rank']} / #{ep['r0_best_evidence_rank']} |"
                )

    return "\n".join(lines) + "\n"


def main() -> None:
    ap = argparse.ArgumentParser(description="HypArena Two-Echelon Calibration Bench")
    ap.add_argument(
        "--variants",
        default="v4.4,v5_draft_buggy,v5.0_prod",
        help="Comma-separated variant names",
    )
    ap.add_argument("--real-bank", type=Path, default=None, help="Path to Echelon 2 curated real-case JSON bank")
    ap.add_argument("--pool", action="append", default=[], help="Extra full pool as name=cases_path[|judge_path]")
    ap.add_argument("--out-md", type=Path, default=None, help="Optional markdown report output path")
    ap.add_argument("--out-json", type=Path, default=None, help="Optional JSON output path")
    args = ap.parse_args()

    extra_pools = []
    for spec in args.pool:
        name, rest = spec.split("=", 1)
        if "|" in rest:
            cp, jp = rest.split("|", 1)
            extra_pools.append((name, Path(cp), Path(jp)))
        else:
            extra_pools.append((name, Path(rest), None))

    vnames = [v.strip() for v in args.variants.split(",") if v.strip()]
    res = run_full_bench(vnames, real_bank_path=args.real_bank, extra_pools=extra_pools or None)
    md = render_markdown(res)
    print(md)
    if args.out_md:
        args.out_md.parent.mkdir(parents=True, exist_ok=True)
        args.out_md.write_text(md, encoding="utf-8")
    if args.out_json:
        args.out_json.parent.mkdir(parents=True, exist_ok=True)
        args.out_json.write_text(json.dumps(res, indent=2, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
