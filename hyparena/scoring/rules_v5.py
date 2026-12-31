"""Method v6.0 deterministic scoring engine (built on the Method v5 adequacy/feasibility/I architecture).

Decouples experiment quality into three clean, orthogonal, strictly monotone axes:
  1. `I` (`I_trial`, `[0, 1]`): pure smoothed deduplicated discrimination of literature-supported
     competing alternatives — zero external manual multipliers. When substantive alternatives are
     proposed without direct supporting PMIDs, a capped weak fallback prior (`a = 0.025` per unique
     group, hard cap `I_trial <= 0.15`, strictly below even a single weakly supported paper) still
     evaluates discrimination (`i_basis = "proposed_prior_fallback"`).
  2. `adequacy` (5-level ordinal ASPID axis):
       `flawed < indirect_animal < indirect_human_proxy < direct_partial < direct_rigorous`
     combining readiness-to-run / structural validity (`readiness == 0`, `unobtainable_model`,
     `pseudoreplication_risk`, `tested_scope == "unclear"`, missing control arm, or explicit
     `violated` methodological controls in `threats.checklist_v5`), translational match, MDE/null
     inference power (`precision_diagnostic`), and `external_validity_flags`.
  3. `feasibility` (`[0, 1]`): single uniform 0.25-step strictly monotone score over
     `(system, duration, modality, arms, readiness)` — all 5 components always kept in the
     denominator (eliminating the conditional arm-drop monotonicity bug) with a single
     extreme-case guard (`× 0.5`) strictly when `readiness == 0.0`.
"""
from __future__ import annotations

import copy
from dataclasses import asdict, dataclass, field
from typing import Optional

from hyparena import METHOD_V5_VERSION
from hyparena.alternatives import alternatives_v3, threats
from hyparena.card.models import ClaimVerification, HypothesisCard
from hyparena.reading import implementation as impl_mod
from hyparena.scoring import applicability, evidence_report, participants, rules_v32 as r32, rules_v4, study_identity, v3_extra

ADEQUACY_LEVELS = ("flawed", "indirect_animal", "indirect_human_proxy", "direct_partial", "direct_rigorous")


@dataclass
class V5Result:
    method_version: str = METHOD_V5_VERSION
    gate: str = "pass"
    gate_reason: str = ""
    P: float = 0.0
    P_lo: float = 0.0
    P_hi: float = 0.0
    I: float = 0.0                # Pure smoothed deduplicated I_trial (no external multipliers)
    raw_I: float = 0.0
    headroom_I: float = 0.0
    V: float = 0.0
    scope: str = "local"
    adequacy: str = "direct_partial"
    adequacy_reasons: list[str] = field(default_factory=list)
    chain_state: float = 0.0
    support_share: float = 0.0
    coverage: float = 0.0
    coverage_counts: dict = field(default_factory=dict)
    weakest: Optional[str] = None
    links: dict = field(default_factory=dict)
    chain_summary: dict = field(default_factory=dict)
    checklist: dict = field(default_factory=dict)
    worst_domain_risk: str = "unknown"
    resource_tier: str = "unknown"
    feasibility: float = 0.0
    execution_readiness: dict = field(default_factory=dict)
    routed_contradicting_alt_pmids: dict = field(default_factory=dict)
    trial_informativeness: dict = field(default_factory=dict)
    precision_diagnostic: dict = field(default_factory=dict)
    operational_feasibility: dict = field(default_factory=dict)
    i_unassessed: bool = False
    reviews_deduplicated: int = 0

    def as_dict(self) -> dict:
        return asdict(self)


@dataclass
class IdentityResult(V5Result):
    """Extra metadata belongs only to the opt-in candidate."""
    policy_id: str = study_identity.POLICY
    identity_trace: list[dict] = field(default_factory=list)


@dataclass
class ApplicabilityResult(IdentityResult):
    chain_state_covered: float | None = None
    applicability_trace: list[dict] = field(default_factory=list)


@dataclass
class ParticipantResult(IdentityResult):
    participant_trace: list[dict] = field(default_factory=list)
    available_choices: list[tuple[str, str]] = field(default_factory=list)
    separate_unknown: bool = False
    choice: tuple[str, str] | None = None


def deduplicate_reviews_with_primary(
    ver_claims: list[ClaimVerification],
) -> tuple[list[ClaimVerification], int]:
    """Prevent double-counting of secondary summaries alongside primary studies without dropping
    stronger evidence:
      - Narrative/systematic `review` records are dropped whenever ANY primary study exists on the link.
      - Pooled `meta_analysis` records are dropped ONLY when at least one primary `rct` exists on the link
        (an `animal`, `cells`, `observational`, or `non_randomised` paper must not erase an RCT meta-analysis).
      - Links with only reviews/meta-analyses stay untouched.
    """
    out: list[ClaimVerification] = []
    dropped = 0
    for cv in ver_claims:
        cv_copy = copy.deepcopy(cv)
        dropped += rules_v4.remove_overlapping_reviews(cv_copy)
        out.append(cv_copy)
    return out, dropped


def assess_adequacy_v5(
    card_orig: HypothesisCard,
    c4: HypothesisCard,
    prec: dict,
    feas_v5: dict,
    impl_eff: Optional[dict],
    threats_v5: dict,
    exp_txt: str = "",
) -> tuple[str, list[str]]:
    """Deterministic 5-tier ordinal adequacy assignment with explicit reason codes."""
    return _adequacy_for_target(c4, prec, feas_v5, impl_eff, threats_v5,
                                is_hum_org=v3_extra.claim_is_human_organismal(card_orig, exp_txt))


def _adequacy_for_target(c4, prec, feas_v5, impl_eff, threats_v5, *, is_hum_org: bool) -> tuple[str, list[str]]:
    """One grading rule for the usual calculation and the isolated P1 target check."""
    if type(is_hum_org) is not bool:
        raise TypeError("an unresolved target cannot be graded")
    reasons: list[str] = []
    t_scope = getattr(c4.decisive_experiment, "tested_scope", None)
    ev_flags = set(getattr(c4.decisive_experiment, "external_validity_flags", None) or [])
    if isinstance(impl_eff, dict):
        ev_flags |= set(impl_eff.get("external_validity_flags") or [])

    sys_name = str(c4.decisive_experiment.system or "unknown").lower()
    ex_vivo = v3_extra.is_human_ex_vivo(c4, impl_eff)
    non_human_gap = is_hum_org and (sys_name not in ("human", "unknown"))
    ex_vivo_gap = is_hum_org and ex_vivo

    r_sc = feas_v5.get("readiness_score")
    unobt = rules_v4.has_unobtainable_model(impl_eff)
    arm_count = int(feas_v5.get("arm_count", 2))
    non_int_cohort = threats.is_non_interventional_human_cohort(c4)
    no_ctrl = (
        not non_int_cohort
        and (
            arm_count <= 1
            or str(c4.decisive_experiment.design or "") == "single_arm"
            or str(c4.decisive_experiment.control or "") == "none"
        )
    )
    pseudo = bool((prec or {}).get("pseudoreplication_risk"))
    violated = list((threats_v5 or {}).get("violated") or [])

    if unobt:
        reasons.append("unobtainable_model")
    if r_sc is not None and r_sc <= 0.0:
        reasons.append("readiness_zero")
    if pseudo:
        reasons.append("pseudoreplication_risk")
    if t_scope == "unclear":
        reasons.append("tested_scope_unclear")
    if no_ctrl:
        reasons.append("no_control_arm")
    if violated:
        reasons.append(f"threats_violated:{','.join(violated)}")

    if reasons:
        return "flawed", reasons

    if non_human_gap:
        reasons.append("non_human_system_for_human_claim")
    if "nam_systemic_extrapolation" in ev_flags:
        reasons.append("nam_systemic_extrapolation")
    if reasons:
        return "indirect_animal", reasons

    if ex_vivo_gap:
        reasons.append("human_ex_vivo_for_human_claim")
    if t_scope == "prerequisite":
        reasons.append("tested_scope_prerequisite")
    if "unvalidated_surrogate" in ev_flags:
        reasons.append("unvalidated_surrogate")
    if reasons:
        return "indirect_human_proxy", reasons

    tier = (prec or {}).get("tier")
    p_cls = (prec or {}).get("precision_class")
    null_ok = bool((prec or {}).get("null_inference_supported"))
    mde_rigorous = (
        (tier == "protocol_target" and null_ok)
        or (tier == "mcid_catalog" and null_ok and p_cls not in ("underpowered_for_typical", "unknown", None))
    )
    if non_int_cohort:
        reasons.append("observational_non_randomized_design")
    if not mde_rigorous:
        reasons.append("missing_mde_or_underpowered")
    if ev_flags:
        reasons.append(f"external_validity:{','.join(sorted(ev_flags))}")
    if reasons:
        return "direct_partial", reasons

    return "direct_rigorous", ["direct_controlled_powered"]


def evaluate(
    card: HypothesisCard,
    ver_claims: list[ClaimVerification],
    alt_verifications: Optional[dict[str, ClaimVerification]] = None,
    *,
    implementation: Optional[dict] = None,
    as_of: str = "",
    experiment_text: str = "",
    policy_id: str = "legacy",
    participant_plan: dict | None = None,
    separate_unknown: bool = False,
    choice: tuple[str, str] | None = None,
    search_log: dict | None = None,
    **v62_kwargs,
) -> V5Result:
    """Legacy by default. Opt-in policies: `identity_only`, `participants`, `v62a`, and `v62_candidate`."""
    if policy_id == "v62_candidate":
        if separate_unknown or choice is not None or search_log is not None:
            raise ValueError("separate_unknown, choice and search_log are not used by v62_candidate")
        from hyparena.scoring import v62_candidate
        return v62_candidate.evaluate_candidate(
            card,
            ver_claims,
            alt_verifications,
            implementation=implementation,
            as_of=as_of,
            experiment_text=experiment_text,
            participant_plan=participant_plan,
            **v62_kwargs,
        )
    if v62_kwargs:
        raise TypeError(f"Unexpected keyword arguments for policy {policy_id!r}: {sorted(v62_kwargs)}")
    checks = applicability.Checks() if policy_id == applicability.POLICY else None
    raw_claims = ver_claims
    if search_log is not None and checks is None:
        raise ValueError("Search diagnostics require policy_id='v62a'")
    if checks is not None:
        # Alternative verification paths use IDs, not dictionary insertion indices.
        alt_verifications = dict(sorted((alt_verifications or {}).items()))
        log = evidence_report.SearchLog.validate_python(search_log if search_log is not None else {})
        if log.keys() - {cl.id for cl in card.claims}:
            raise ValueError("Search log refers to an unknown claim")
        if len({cv.id for cv in ver_claims}) != len(ver_claims):
            raise ValueError("Combine repeated verification IDs before reporting")
    reduction = None
    if policy_id == participants.POLICY:
        if separate_unknown and choice is not None:
            raise ValueError("Change only one participant assumption at a time")
        if len({cv.id for cv in ver_claims}) != len(ver_claims):
            raise ValueError("Combine repeated verification IDs before participant reduction")
        reduction = participants.Reduction({} if participant_plan is None else participant_plan,
                                            separate=separate_unknown, choice=choice)
    elif participant_plan is not None or separate_unknown or choice is not None:
        raise ValueError("Participant inputs require the participants policy")
    if policy_id in (study_identity.POLICY, participants.POLICY, applicability.POLICY):
        ver_claims, alt_verifications, trace = study_identity.prepare(ver_claims, alt_verifications)
    elif policy_id != "legacy":
        raise ValueError(f"Unknown scoring policy: {policy_id}")
    exp_txt_for_guard = experiment_text or card.decisive_experiment.span or ""
    impl_eff = impl_mod.apply_pilot_placeholder_guard(implementation, exp_txt_for_guard)

    c4, cvs4, alt_ver4, routed_pmids, bg_refuted = rules_v4.prepare_for_v4(
        card,
        ver_claims,
        alt_verifications,
        experiment_text=experiment_text,
        use_precision_diagnostic_for_null=True,
        reduction=reduction,
        checks=checks,
    )
    if reduction is None:
        cvs4_dedup, reviews_dedup = deduplicate_reviews_with_primary(cvs4)
    else:
        if choice is not None and choice not in reduction.choices:
            raise ValueError("Choice not available for this claim")
        cvs4_dedup, reviews_dedup = cvs4, reduction.dropped_reviews
    slots = [] if checks is not None else None
    base = r32.evaluate(c4, cvs4_dedup, alt_ver4, v36=True, slot_trace=slots)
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
    i_unassessed = bool(trial_info["I_trial"] is None)
    raw_i = float(trial_info["I_trial"]) if trial_info["I_trial"] is not None else 0.0

    orig_card_copy = copy.deepcopy(card)
    cross_species_human = v3_extra.claim_is_human_organismal(card, experiment_text) and sys_name not in ("human", "unknown")
    for cl in orig_card_copy.claims:
        if not rules_v4._is_pure_background(cl):
            if "novel_contribution" in r32._claim_roles(cl):
                cl.required_for_balance = True
            if cross_species_human and (cl.role == "outcome" or cl.link == "outcome"):
                cl.required_for_balance = True
    chain_sum = r32.diagnostic_chain_summary(orig_card_copy, cvs4_dedup, res=base)
    if bg_refuted:
        chain_sum["background_gate"]["gate_ok"] = False

    feas_diag = v3_extra.feasibility_diagnostic(c4, as_of, impl_eff)
    raw_r_sc = feas_diag["execution_readiness"]["readiness_score"]
    raw_r_rsn = feas_diag["execution_readiness"]["readiness_reason"]
    op_feas = v3_extra.feasibility_v5(
        c4,
        as_of,
        impl_eff,
        experiment_text=exp_txt_for_guard,
        offline_readiness=(raw_r_sc, raw_r_rsn),
    )
    feas_diag["execution_readiness"]["readiness_score"] = op_feas["readiness_score"]
    feas_diag["execution_readiness"]["readiness_reason"] = op_feas["readiness_reason"]

    prec = op_feas["precision"]
    ck_v5 = threats.checklist_v5(
        c4,
        experiment_text=exp_txt_for_guard,
        arm_count=op_feas["arm_count"],
        pseudoreplication_risk=bool(prec.get("pseudoreplication_risk")),
    )
    adequacy, adeq_reasons = assess_adequacy_v5(
        card, c4, prec, op_feas, impl_eff, ck_v5, exp_txt=exp_txt_for_guard
    )

    result = V5Result(
        method_version=METHOD_V5_VERSION,
        gate=gate,
        gate_reason=gate_reason,
        P=base.P,
        P_lo=base.P_lo,
        P_hi=base.P_hi,
        I=raw_i,
        raw_I=raw_i,
        headroom_I=base.headroom_I,
        V=round(base.P * raw_i, 6) if gate == "pass" else 0.0,
        scope=base.scope,
        adequacy=adequacy,
        adequacy_reasons=adeq_reasons,
        chain_state=base.chain_state,
        support_share=base.support_share,
        coverage=base.coverage,
        coverage_counts=base.coverage_counts,
        weakest=base.weakest,
        links=base.links,
        chain_summary=chain_sum,
        checklist=ck_v5,
        worst_domain_risk=ck_v5.get("worst_domain_risk", "unknown"),
        resource_tier=op_feas["resource_tier"],
        feasibility=op_feas["score"],
        execution_readiness=feas_diag["execution_readiness"],
        routed_contradicting_alt_pmids=routed_pmids,
        trial_informativeness=trial_info,
        precision_diagnostic=prec,
        operational_feasibility=op_feas,
        i_unassessed=i_unassessed,
        reviews_deduplicated=reviews_dedup,
    )
    if reduction is not None:
        result.method_version = participants.VERSION
        return ParticipantResult(**vars(result), policy_id=policy_id, identity_trace=trace,
                                 participant_trace=reduction.trace, available_choices=sorted(reduction.choices),
                                 separate_unknown=separate_unknown, choice=choice)
    if checks is not None:
        report = evidence_report.by_claim(c4, raw_claims, cvs4_dedup, checks, trace, log)
        evidence_report.attach(result.chain_summary, report, bg_refuted)
        result.chain_summary["balance_slots"] = slots
        covered = [sl["state"] for sl in slots if sl["state"] is not None]
        result.method_version = applicability.VERSION
        result.reviews_deduplicated += checks.dropped_reviews
        return ApplicabilityResult(**vars(result), policy_id=policy_id, identity_trace=trace,
                                   chain_state_covered=round(sum(covered) / len(covered), 4) if covered else None,
                                   applicability_trace=checks.trace)
    if policy_id == study_identity.POLICY:
        result.method_version = study_identity.VERSION
        return IdentityResult(**vars(result), identity_trace=trace)
    return result


def participant_scenarios(
    card: HypothesisCard,
    ver_claims: list[ClaimVerification],
    alt_verifications: Optional[dict[str, ClaimVerification]] = None,
    *,
    participant_plan: dict,
    implementation: Optional[dict] = None,
    as_of: str = "",
    experiment_text: str = "",
) -> list[ParticipantResult]:
    """Recompute the main policy, possible independence and each local choice from raw inputs."""
    def score(**scenario):
        return evaluate(card, ver_claims, alt_verifications, policy_id=participants.POLICY,
                        participant_plan=participant_plan, implementation=implementation,
                        as_of=as_of, experiment_text=experiment_text, **scenario)

    main = score()
    return [main, score(separate_unknown=True), *(score(choice=key) for key in main.available_choices)]
