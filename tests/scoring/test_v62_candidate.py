"""Tests for the unified opt-in Layer 1 + Layer 2 v6.2 candidate (`v62_candidate.py`)."""
from __future__ import annotations

from pathlib import Path
import re

import pytest

from hyparena.card.models import (
    Claim,
    ClaimVerification,
    DecisiveExperiment,
    Entity,
    EvidenceRecord,
    HypothesisCard,
    ProposedAlternative,
)
from hyparena.normalization.group_topology import Statement
from hyparena.scoring import rules_v5, smooth_v62, v62_candidate


def _card(claims: list[Claim] | None = None, **exp_kw) -> HypothesisCard:
    default_claims = claims or [
        Claim(
            id="c1",
            subject=Entity(label="DrugX", type="intervention"),
            relation="suppresses",
            object=Entity(label="EndpointY", type="outcome", hallmark="cellular_senescence"),
            role="outcome",
            link="outcome",
            part="chain",
        )
    ]
    exp_defaults = dict(
        design="rct",
        system="human",
        control="placebo",
        arm_count=2,
        n_planned=200,
        duration_class="months",
        tested_scope="direct",
    )
    exp_defaults.update(exp_kw)
    return HypothesisCard(
        id="H_CAND",
        title="Candidate test card",
        hypothesis_type="interventional",
        claim_plain="DrugX reduces EndpointY in older adults",
        claims=default_claims,
        decisive_experiment=DecisiveExperiment(**exp_defaults),
    )


def _rec(
    pmid: str,
    *,
    effect: str = "decrease",
    relation: str = "direct_support",
    design: str = "rct",
    n_total: int | None = 120,
    effect_reported: str = "SMD = -0.50",
    effect_class: str = "medium",
    trial: str = "",
    reports_trial: str = "",
    qualifiers_match: dict[str, str] | None = None,
    outcome_match: str = "same",
    comparison: str = "between_groups",
    fields: dict | None = None,
) -> EvidenceRecord:
    qm = qualifiers_match if qualifiers_match is not None else {
        "intervention_match": "exact",
        "species": "yes",
        "population": "yes",
        "comparator": "yes",
    }
    return EvidenceRecord(
        source="PubMed",
        record_id=pmid,
        design=design,
        n_total=n_total,
        effect=effect,
        effect_class=effect_class,
        effect_reported=effect_reported,
        relation_to_claim=relation,
        qualifiers_match=qm,
        outcome_match=outcome_match,
        comparison=comparison,
        cohort_or_trial_id=trial,
        reports_trial=reports_trial,
        quote=f"Study {pmid} reported {effect_reported}.",
        fields=fields or {},
    )


def test_pairwise_abc_bridge_keeps_disjoint_a_and_c_and_propagates_overlap_interval():
    """G.2 / K1: disjoint(A, C), unknown(A, B), unknown(B, C).

    Conservative lower bound MUST keep BOTH A and C (max-weight disjoint clique),
    optimistic upper bound adds B too, and confirmed overlap NEVER sums.
    """
    card = _card()
    a = _rec("PMID:1001", trial="NCT00000001", n_total=100)
    b = _rec("PMID:1002", trial="NCT00000002", n_total=100)
    c = _rec("PMID:1003", trial="NCT00000003", n_total=100)
    cv = ClaimVerification(id="c1", evidence=[a, b, c])

    # Only A and C are confirmed disjoint; B has unknown relation to both
    res_bridge = v62_candidate.evaluate_candidate(
        card,
        [cv],
        statements=[Statement("PMID:1001", "PMID:1003", "disjoint", "protocol_table")],
    )
    w_single = smooth_v62.record_weight_smooth(a, card.claims[0], False)
    link = res_bridge.links["c1"]
    assert link["F_lo"] == pytest.approx(2.0 * w_single["lo"], abs=1e-3)
    assert link["F_hi"] == pytest.approx(3.0 * w_single["hi"], abs=1e-3)
    assert link["F"] == pytest.approx(2.5 * w_single["mu"], abs=1e-3)
    assert link["u_overlap"] > 0.0
    assert res_bridge.axes["chain_state"].u_dispersion >= link["u_overlap"]

    # If B is confirmed overlapping with A (and disjoint from C), F_hi drops from 3*w to 2*w
    res_overlap = v62_candidate.evaluate_candidate(
        card,
        [cv],
        participant_plan={
            "PMID:1001": dict(source_ref="t1", observation="o1", blocks=["G1"]),
            "PMID:1002": dict(source_ref="t2", observation="o2", blocks=["G1"]),
            "PMID:1003": dict(source_ref="t3", observation="o3", blocks=["G2"]),
        },
    )
    link_ov = res_overlap.links["c1"]
    assert link_ov["F_lo"] == pytest.approx(2.0 * w_single["lo"], abs=1e-3)
    assert link_ov["F"] == pytest.approx(2.0 * w_single["mu"], abs=1e-3)
    assert link_ov["F_hi"] == pytest.approx(2.0 * w_single["hi"], abs=1e-3)
    assert link_ov["u_overlap"] == 0.0


def test_two_registrations_stay_one_unit_and_deduplicate_second_report():
    """I.1: A record citing two NCTs is one unit linked to both studies, not quarantined."""
    card = _card()
    r1 = _rec("PMID:2001", trial="NCT00000010", reports_trial="NCT00000020", n_total=120)
    r2 = _rec("PMID:2002", trial="NCT00000020", n_total=120)
    res_one = v62_candidate.evaluate_candidate(card, [ClaimVerification(id="c1", evidence=[r1])])
    assert res_one.coverage == 1.0
    assert res_one.layer1_summary["n_multi_study_units"] == 1
    assert res_one.links["c1"]["F"] > 0.0

    # With r2 sharing NCT00000020 and confirmed overlap via plan, never double-counted
    plan = {
        "PMID:2001": dict(source_ref="t1", observation="o1", blocks=["S1", "S2"]),
        "PMID:2002": dict(source_ref="t2", observation="o2", blocks=["S2"]),
    }
    res_two = v62_candidate.evaluate_candidate(
        card, [ClaimVerification(id="c1", evidence=[r1, r2])], participant_plan=plan
    )
    assert res_two.links["c1"]["F_hi"] == pytest.approx(res_one.links["c1"]["F_hi"], abs=1e-3)


def test_vote_gaps_and_unrecovered_fields_flow_to_u_inputs_without_halting_ranking():
    """Layer 1 field_state gaps widen [lo, hi] and u_inputs instead of defaulting to exact."""
    card = _card()
    complete = _rec("PMID:3001", trial="NCT00000031", n_total=120)
    missing_pop = _rec(
        "PMID:3001",
        trial="NCT00000031",
        n_total=120,
        qualifiers_match={"intervention_match": "exact", "species": "yes", "comparator": "yes"},
    )
    res_full = v62_candidate.evaluate_candidate(card, [ClaimVerification(id="c1", evidence=[complete])])
    res_gap = v62_candidate.evaluate_candidate(
        card,
        [ClaimVerification(id="c1", evidence=[missing_pop])],
        readings={
            "c1": {
                "PMID:3001": dict(
                    fields={
                        "intervention": dict(state="given"),
                        "outcome": dict(state="given"),
                        "species": dict(state="given"),
                        "comparator": dict(state="given"),
                        "population": dict(state="missing"),
                    },
                    available=("fulltext",),
                    attempts=(dict(field="population", source_ref="fulltext", outcome="no_information"),),
                )
            }
        },
        criticality={"c1": {"population": dict(state="not_essential", source_ref="protocol")}},
    )
    assert res_gap.coverage == 1.0
    assert res_gap.axes["chain_state"].u_inputs >= 0.45
    assert (res_gap.axes["chain_state"].hi - res_gap.axes["chain_state"].lo) > (
        res_full.axes["chain_state"].hi - res_full.axes["chain_state"].lo
    )
    assert any("gap:population" in r for r in res_gap.axes["chain_state"].reasons)


def test_exclusion_gate_and_safety_gate_integration():
    """Layer 1 exclusion.evaluate governs hard refutation; unsafe_protocol stays independent."""
    card = _card()
    null_rct = _rec(
        "PMID:4001",
        effect="no_effect",
        relation="direct_contradiction",
        effect_reported="SMD = 0.02 (95% CI -0.10 to 0.14)",
        effect_class="none",
        trial="NCT00000041",
        n_total=250,
    )
    plus_rct = _rec(
        "PMID:4002",
        effect="decrease",
        relation="direct_support",
        effect_reported="SMD = -0.50",
        effect_class="medium",
        trial="NCT00000042",
        n_total=120,
    )
    margin = {"c1": dict(operator=">=", value="0.30", measure="smd", source_ref="protocol")}
    est = {"PMID:4001": dict(lower="-0.10", upper="0.14", orientation="forward", measure="smd", source_ref="table2")}
    readings_minus = {
        "c1": {
            "PMID:4001": dict(
                fields={k: dict(state="given") for k in ("intervention", "outcome", "species", "population", "comparator")}
            )
        }
    }

    # 1. Without margin/estimate: never excludes by weight/N alone; emits warning
    res_no_margin = v62_candidate.evaluate_candidate(
        card, [ClaimVerification(id="c1", counterevidence=[null_rct])], readings=readings_minus
    )
    assert res_no_margin.gate == "pass"
    assert any("outweighed_without_refutation:c1" in w for w in res_no_margin.warnings)

    # 2. With explicit margin + CI excluding target: Layer 1 exclusion fires hard gate
    res_excl = v62_candidate.evaluate_candidate(
        card,
        [ClaimVerification(id="c1", counterevidence=[null_rct])],
        readings=readings_minus,
        margins=margin,
        estimates=est,
    )
    assert res_excl.gate == "filtered"
    assert res_excl.gate_reason == "refuted_chain"

    # 3. Direct positive blocks exclusion cleanly with warning
    readings_both = {
        "c1": {
            "PMID:4001": readings_minus["c1"]["PMID:4001"],
            "PMID:4002": readings_minus["c1"]["PMID:4001"],
        }
    }
    res_blocked = v62_candidate.evaluate_candidate(
        card,
        [ClaimVerification(id="c1", evidence=[plus_rct], counterevidence=[null_rct])],
        participant_plan={
            "PMID:4001": dict(source_ref="t1", observation="o1", blocks=["G1"]),
            "PMID:4002": dict(source_ref="t2", observation="o2", blocks=["G2"]),
        },
        readings=readings_both,
        margins=margin,
        estimates=est,
    )
    assert res_blocked.gate == "pass"
    assert any("blocked_by_direct_plus:c1" in w for w in res_blocked.warnings)

    from hyparena.reports.uncertainty_report import build_uncertainty_json, render_uncertainty_html
    payload = build_uncertainty_json({"H": res_blocked})
    entry = payload["hyps"]["H"]["layer1_summary"]["exclusion_claims"][0]
    assert entry["blocked"]
    assert entry["blocking"] == [{"path": "claims[0].evidence[0]", "n_total": 120}]
    assert entry["refuting"] == [{"path": "claims[0].counterevidence[0]", "n_total": 250}]
    html = render_uncertainty_html(payload)
    assert "N=120" in html and "N=250" in html
    assert "blocked_by_direct_plus" in html

    # 4. Unsafe protocol stays hard-filtered independently
    unsafe_card = _card()
    unsafe_card.decisive_experiment.safety_flags = ["irreversible_no_ltfu"]
    res_unsafe = v62_candidate.evaluate_candidate(unsafe_card, [ClaimVerification(id="c1", evidence=[plus_rct])])
    assert res_unsafe.gate == "filtered"
    assert res_unsafe.gate_reason == "unsafe_protocol"


def test_j1_monotonicity_without_plan_and_real_unannotated_ranking():
    """Adding a small positive RCT alongside a large meta-analysis never drops score, even unannotated."""
    card = _card()
    meta = _rec("PMID:5001", design="meta_analysis", n_total=2000, effect_reported="SMD = -0.50")
    small_rct = _rec("PMID:5002", design="rct", n_total=10, effect_reported="SMD = -0.50")
    # Also test a realistic unannotated card with missing N and missing population/species qualifiers
    sparse = _rec(
        "PMID:5003",
        design="rct",
        n_total=None,
        effect_reported="improved endpoint",
        effect_class="unclear",
        qualifiers_match={"intervention_match": "exact"},
    )

    r_meta = v62_candidate.evaluate_candidate(card, [ClaimVerification(id="c1", evidence=[meta])])
    r_both = v62_candidate.evaluate_candidate(card, [ClaimVerification(id="c1", evidence=[meta, small_rct])])
    r_sparse = v62_candidate.evaluate_candidate(card, [ClaimVerification(id="c1", evidence=[sparse])])

    assert r_both.chain_state >= r_meta.chain_state
    assert r_both.links["c1"]["F_lo"] >= r_meta.links["c1"]["F_lo"] - 1e-6
    assert r_both.links["c1"]["F_hi"] > r_meta.links["c1"]["F_hi"]

    # Sparse real-world card does not crash or collapse coverage to 0; widens u_inputs & ASPID spread
    assert r_sparse.gate == "pass"
    assert r_sparse.coverage == 1.0
    assert r_sparse.uncertainty_summary["u_inputs"] >= 0.50

    agg = v62_candidate.rank_candidate({"meta": r_meta, "both": r_both, "sparse": r_sparse}, "evidence", K=1000, seed=0)
    assert agg is not None
    assert agg.expected["both"] >= agg.expected["meta"]
    assert agg.std["sparse"] > agg.std["meta"]


def test_s9_indirect_accumulation_is_capped_moderately():
    """S9: Even 20 disjoint indirect (`related`) records cannot exceed `indirect_side_cap`."""
    card = _card()
    cfg = smooth_v62.SmoothConfig(indirect_side_cap=0.60)
    recs = [
        _rec(
            f"PMID:{6000 + i}",
            trial=f"NCT{60000000 + i}",
            relation="related",
            design="rct",
            n_total=300,
            effect_reported="SMD = -0.80",
            effect_class="large",
            qualifiers_match={"intervention_match": "class", "species": "yes", "population": "yes", "comparator": "yes"},
        )
        for i in range(20)
    ]
    plan = {
        r.record_id: dict(source_ref=f"t{i}", observation=f"o{i}", blocks=[f"G{i}"])
        for i, r in enumerate(recs)
    }
    res_1 = v62_candidate.evaluate_candidate(card, [ClaimVerification(id="c1", evidence=recs[:1])], participant_plan={recs[0].record_id: plan[recs[0].record_id]}, cfg=cfg)
    res_20 = v62_candidate.evaluate_candidate(card, [ClaimVerification(id="c1", evidence=recs)], participant_plan=plan, cfg=cfg)
    assert res_20.links["c1"]["F"] <= cfg.indirect_side_cap + 1e-4
    assert res_20.links["c1"]["F_hi"] <= cfg.indirect_side_cap + 1e-4
    assert res_20.links["c1"]["indirect_capped"] is True
    assert res_20.links["c1"]["F"] >= res_1.links["c1"]["F"]


def test_s2_shared_unit_flag_and_t15_leave_one_unit_out_sensitivity_across_claims_and_alternatives():
    """S2 + T15 + Layer 1 alternatives: same unit reused across c1, c2, and alt1 is flagged
    without reducing link weight, and leave-one-unit-out removes it from ALL paths at once."""
    c1 = Claim(
        id="c1",
        subject=Entity(label="DrugX", type="intervention"),
        relation="suppresses",
        object=Entity(label="MarkerM", type="biomarker"),
        role="mechanism",
        link="pathway",
        part="chain",
    )
    c2 = Claim(
        id="c2",
        subject=Entity(label="DrugX", type="intervention"),
        relation="suppresses",
        object=Entity(label="EndpointY", type="outcome", hallmark="cellular_senescence"),
        role="outcome",
        link="outcome",
        part="chain",
    )
    alt = ProposedAlternative(
        id="alt1",
        subject=Entity(label="AutophagyFlux", type="pathway"),
        relation="suppresses",
        object=Entity(label="EndpointY", type="outcome"),
        on_positive="eliminated",
        on_negative="unchanged",
    )
    card = _card(claims=[c1, c2])
    card.proposed_alternatives = [alt]

    # Same study record used on c1, c2, and alt1 (plus a second independent study on alt1 with unknown overlap)
    shared_rec = _rec("PMID:7001", trial="NCT00007001", n_total=150)
    alt_extra = _rec("PMID:7002", trial="NCT00007002", n_total=150)

    res = v62_candidate.evaluate_candidate(
        card,
        [
            ClaimVerification(id="c1", evidence=[shared_rec]),
            ClaimVerification(id="c2", evidence=[shared_rec]),
        ],
        alt_verifications={"alt1": ClaimVerification(id="alt1", evidence=[shared_rec, alt_extra])},
        include_sensitivity=True,
    )

    # S2: shared unit across c1 & c2 is explicitly flagged (both links still keep their weight)
    assert len(res.layer1_summary["shared_units_across_links"]) == 1
    assert any(w.startswith("shared_unit_across_links:") for w in res.warnings)
    assert res.links["c1"]["F"] > 0.0 and res.links["c2"]["F"] > 0.0

    # Layer 1 alternatives: unknown overlap between PMID:7001 and PMID:7002 on alt1 propagates into I interval & u_dispersion
    assert res.axes["I"].u_dispersion > 0.0
    assert res.axes["I"].hi > res.axes["I"].lo

    # T15 leave-one-unit-out: removing the shared unit drops BOTH c1 & c2 (coverage -> 0) AND shifts I simultaneously
    sens = res.sensitivity
    assert sens["n_units_tested"] == 2
    assert sens["single_unit_dependent"] is True
    shared_entry = next(x for x in sens["by_unit"] if "PMID:7001" in x["references"])
    assert shared_entry["n_paths_removed"] == 3
    assert set(shared_entry["claim_ids"]) == {"c1", "c2", "alt1"}
    assert shared_entry["coverage_after"] == 0.0
    assert shared_entry["delta_chain_state"] < 0.0
    assert shared_entry["delta_I"] != 0.0


def test_optional_default_margin_smd_fires_with_flag_without_touching_exclusion_defaults():
    """Configurable fallback `default_margin_smd` enables exclusion when margin is absent and flags it."""
    card = _card()
    null_rct = _rec(
        "PMID:8001",
        effect="no_effect",
        relation="direct_contradiction",
        effect_reported="SMD = 0.01 (95% CI -0.10 to 0.12)",
        effect_class="none",
        trial="NCT00008001",
        n_total=250,
    )
    est = {"PMID:8001": dict(lower="-0.10", upper="0.12", orientation="forward", measure="smd", source_ref="table2")}
    readings = {
        "c1": {
            "PMID:8001": dict(
                fields={k: dict(state="given") for k in ("intervention", "outcome", "species", "population", "comparator")}
            )
        }
    }

    # Default SmoothConfig has default_margin_smd=None -> does not exclude without explicit margin
    res_strict = v62_candidate.evaluate_candidate(
        card, [ClaimVerification(id="c1", counterevidence=[null_rct])], readings=readings, estimates=est
    )
    assert res_strict.gate == "pass"

    # With moderate fallback default_margin_smd=0.30 -> CI [-0.10, 0.12] excludes >= 0.30 and emits flag
    res_fb = v62_candidate.evaluate_candidate(
        card,
        [ClaimVerification(id="c1", counterevidence=[null_rct])],
        readings=readings,
        estimates=est,
        cfg=smooth_v62.SmoothConfig(default_margin_smd=0.30),
    )
    assert res_fb.gate == "filtered"
    assert res_fb.gate_reason == "refuted_chain"
    assert "default_margin_used:c1" in res_fb.warnings


def test_gate_3a_no_null_pooling_and_3c_asymmetric_gap_role_and_3b_multi_study():
    """31.12 gate rules: no pooling of weak nulls (3a), non-essential gap blocks but never excludes (3c),
    and configurable multi-NCT handling (3b, conservative False by default)."""
    card = _card()
    margin = {"c1": dict(operator=">=", value="0.30", measure="smd", source_ref="protocol")}
    all_given = {k: dict(state="given") for k in ("intervention", "outcome", "species", "population", "comparator")}

    # 3a: two disjoint non-excluding direct nulls -> never pooled to exclude
    n1 = _rec("PMID:9001", effect="no_effect", relation="direct_contradiction", effect_reported="SMD=0.02 (-0.33 to 0.37)",
              effect_class="none", trial="NCT00009001", n_total=60)
    n2 = _rec("PMID:9002", effect="no_effect", relation="direct_contradiction", effect_reported="SMD=-0.01 (-0.36 to 0.34)",
              effect_class="none", trial="NCT00009002", n_total=60)
    r_3a = v62_candidate.evaluate_candidate(
        card,
        [ClaimVerification(id="c1", counterevidence=[n1, n2])],
        participant_plan={
            "PMID:9001": dict(source_ref="t1", observation="o1", blocks=["G1"]),
            "PMID:9002": dict(source_ref="t2", observation="o2", blocks=["G2"]),
        },
        readings={"c1": {"PMID:9001": dict(fields=all_given), "PMID:9002": dict(fields=all_given)}},
        margins=margin,
        estimates={
            "PMID:9001": dict(lower="-0.33", upper="0.37", orientation="forward", measure="smd", source_ref="t1"),
            "PMID:9002": dict(lower="-0.36", upper="0.34", orientation="forward", measure="smd", source_ref="t2"),
        },
    )
    assert r_3a.gate == "pass"
    assert "null_pooling_disabled:c1" in r_3a.warnings
    assert "exclusion_undecided:c1" not in r_3a.warnings

    # 3c part 1: direct negative with confirmed non-essential population gap CANNOT exclude
    gap_reading = dict(
        fields={k: dict(state="given") for k in ("intervention", "outcome", "species", "comparator")}
        | {"population": dict(state="missing")},
        available=("fulltext",),
        attempts=(dict(field="population", source_ref="fulltext", outcome="no_information"),),
    )
    crit = {"c1": {"population": dict(state="not_essential", source_ref="protocol")}}
    minus_gap = _rec("PMID:9003", effect="no_effect", relation="direct_contradiction", effect_reported="SMD=0.01 (-0.10 to 0.12)",
                     effect_class="none", trial="NCT00009003", n_total=250,
                     qualifiers_match={"intervention_match": "exact", "species": "yes", "comparator": "yes"})
    r_3c_minus = v62_candidate.evaluate_candidate(
        card,
        [ClaimVerification(id="c1", counterevidence=[minus_gap])],
        readings={"c1": {"PMID:9003": gap_reading}},
        criticality=crit,
        margins=margin,
        estimates={"PMID:9003": dict(lower="-0.10", upper="0.12", orientation="forward", measure="smd", source_ref="t3")},
    )
    assert r_3c_minus.gate == "pass"
    assert "refutation_with_gap_not_excluded:c1" in r_3c_minus.warnings

    # 3c part 2: direct positive with confirmed non-essential population gap CAN block a full direct negative
    minus_full = _rec("PMID:9004", effect="no_effect", relation="direct_contradiction", effect_reported="SMD=0.01 (-0.10 to 0.12)",
                      effect_class="none", trial="NCT00009004", n_total=250)
    plus_gap = _rec("PMID:9005", effect="decrease", relation="direct_support", effect_reported="SMD=-0.50",
                    effect_class="medium", trial="NCT00009005", n_total=120,
                    qualifiers_match={"intervention_match": "exact", "species": "yes", "comparator": "yes"})
    r_3c_block = v62_candidate.evaluate_candidate(
        card,
        [ClaimVerification(id="c1", evidence=[plus_gap], counterevidence=[minus_full])],
        participant_plan={
            "PMID:9004": dict(source_ref="t4", observation="o4", blocks=["G4"]),
            "PMID:9005": dict(source_ref="t5", observation="o5", blocks=["G5"]),
        },
        readings={"c1": {"PMID:9004": dict(fields=all_given), "PMID:9005": gap_reading}},
        criticality=crit,
        margins=margin,
        estimates={"PMID:9004": dict(lower="-0.10", upper="0.12", orientation="forward", measure="smd", source_ref="t4")},
    )
    assert r_3c_block.gate == "pass"
    assert "blocked_by_direct_plus_with_gap:c1" in r_3c_block.warnings

    # 3b: multi-NCT record admitted in gate by default (True -> filtered) vs opt-out (False -> pass)
    multi = _rec("PMID:9006", effect="no_effect", relation="direct_contradiction", effect_reported="SMD=0.01 (-0.10 to 0.12)",
                 effect_class="none", trial="NCT00009006", reports_trial="NCT00009007", n_total=300)
    r_3b_default = v62_candidate.evaluate_candidate(
        card,
        [ClaimVerification(id="c1", counterevidence=[multi])],
        readings={"c1": {"PMID:9006": dict(fields=all_given)}},
        margins=margin,
        estimates={"PMID:9006": dict(lower="-0.10", upper="0.12", orientation="forward", measure="smd", source_ref="t6")},
    )
    assert r_3b_default.gate == "filtered"
    assert "multi_study_excluded:c1" in r_3b_default.warnings

    r_3b_strict = v62_candidate.evaluate_candidate(
        card,
        [ClaimVerification(id="c1", counterevidence=[multi])],
        readings={"c1": {"PMID:9006": dict(fields=all_given)}},
        margins=margin,
        estimates={"PMID:9006": dict(lower="-0.10", upper="0.12", orientation="forward", measure="smd", source_ref="t6")},
        cfg=smooth_v62.SmoothConfig(allow_multi_study_in_gate=False),
    )
    assert r_3b_strict.gate == "pass"
    assert "multi_study_not_excluded:c1" in r_3b_strict.warnings


def test_candidate_is_opt_in_via_rules_v5_and_isolated_from_legacy():
    from unittest.mock import patch

    card = _card()
    rec = _rec("PMID:9501", trial="NCT00009501", n_total=120)
    cv = ClaimVerification(id="c1", evidence=[rec])

    # Default legacy policy NEVER invokes v62_candidate
    with patch.object(v62_candidate, "evaluate_candidate", side_effect=AssertionError("must not run in legacy")):
        leg = rules_v5.evaluate(card, [cv])
    assert leg.gate == "pass"

    # Explicit opt-in policy_id="v62_candidate" dispatches cleanly and matches direct call
    via_v5 = rules_v5.evaluate(card, [cv], policy_id="v62_candidate")
    direct = v62_candidate.evaluate_candidate(card, [cv])
    assert isinstance(via_v5, v62_candidate.CandidateResult)
    assert via_v5.as_dict() == direct.as_dict()

    # Only the opt-in dispatch and pipeline may use the candidate.
    package = Path(v62_candidate.__file__).parents[1]
    users = [
        p.name
        for p in package.rglob("*.py")
        if p.name != "v62_candidate.py"
        and re.search(r"scoring\.v62_candidate|\bv62_candidate\b", p.read_text(encoding="utf-8"))
    ]
    assert sorted(users) == ["pipeline.py", "rules_v5.py"]


def test_decision_trace_reconciles_synthetic_grid_and_d6_copies():
    from dataclasses import replace
    from hyparena.scoring import combined
    from scripts.validation import combined_order_grid as grid

    step = grid.load()
    cases = grid.manifest(step)
    for name, case in cases.items():
        args, _ = grid.inputs(step, case)
        assembly = combined.assemble(*args)
        trace = v62_candidate._decision_trace(assembly)
        assert trace["balanced"], name
        assert trace["n_inputs"] == len(grid.rows_of(args)), name
        assert trace["n_inputs"] + trace["n_copies"] == sum(trace["counts"].values()), name
        assert all(row["unit"] for row in trace["rows"])
        assert [(r["path"], r["outcome"], r["reason"]) for r in trace["rows"]] == [
            (d.path, d.outcome, d.reason) for d in assembly.decisions
        ]

    args, _ = grid.inputs(step, cases["d6_beside_disjoint"])
    assembly = combined.assemble(*args)
    score = v62_candidate.evaluate_candidate(*args[:3], participant_plan=args[3], statements=args[4],
                                             precision=args[5], readings=args[6], criticality=args[7])
    trace = score.layer1_summary["decision_trace"]
    assert trace["n_copies"] == 1
    copy, = [r for r in trace["rows"] if r["parent_path"]]
    parent, = [r for r in trace["rows"] if r["path"] == copy["parent_path"]]
    assert copy["unit"] == parent["unit"] and copy["reference"] == parent["reference"]
    # Equal totals must not hide one lost row and one repeated decision.
    a, b, *rest = assembly.decisions
    broken = replace(assembly, decisions=(a, a, *rest))
    bad = v62_candidate._decision_trace(broken)
    assert not bad["balanced"] and bad["missing"] == [b.path] and bad["extra"] == [a.path]


def test_s2_shared_publication_across_links_detected_even_with_distinct_units():
    """S2: Two different quotes/results from the same PMID on c1 and c2 are distinct units
    without result_ref, yet must be surfaced in `shared_publications_across_links` and HTML."""
    from hyparena.reports import uncertainty_report

    c1 = Claim(
        id="c1",
        subject=Entity(label="DrugX", type="intervention"),
        relation="suppresses",
        object=Entity(label="MarkerM", type="biomarker"),
        role="mechanism",
        link="pathway",
        part="chain",
    )
    c2 = Claim(
        id="c2",
        subject=Entity(label="DrugX", type="intervention"),
        relation="suppresses",
        object=Entity(label="EndpointY", type="outcome", hallmark="cellular_senescence"),
        role="outcome",
        link="outcome",
        part="chain",
    )
    card = _card(claims=[c1, c2])
    rec1 = _rec("PMID:7701", trial="", n_total=120, effect_reported="SMD = 0.50")
    rec1.quote = "DrugX lowered MarkerM by 0.50 SD."
    rec2 = _rec("PMID:7701", trial="", n_total=120, effect_reported="SMD = 0.40")
    rec2.quote = "DrugX improved EndpointY by 0.40 SD."

    res = v62_candidate.evaluate_candidate(
        card,
        [
            ClaimVerification(id="c1", evidence=[rec1]),
            ClaimVerification(id="c2", evidence=[rec2]),
        ],
    )
    assert res.layer1_summary["shared_units_across_links"] == {}
    assert res.layer1_summary["shared_publications_across_links"] == {"PMID:7701": ["c1", "c2"]}
    assert "shared_publication_across_links:PMID:7701" in res.warnings
    payload = uncertainty_report.build_uncertainty_json({"H1": res})
    html = uncertainty_report.render_uncertainty_html(payload)
    assert 'data-flag="shared-publications"' in html
    assert "PMID:7701" in html


def test_novelty_estimate_from_v52_normal_and_thin_packet():
    """Smooth adapter converts assess_novelty_v52 dict into AxisEstimate and widens lo on thin_packet."""
    base_nv52 = {
        "claim_system": "human_in_vivo",
        "closest_precedent": {
            "prior_system": "animal_in_vivo",
            "prior_condition_match": "same_condition",
            "prior_factor_match": "exact_or_partial",
            "precedent_maturity": "early_same_level",
        },
        "biblio": {"biblio_novelty": 0.65, "n_xy": 12, "n_xy_rct": 1},
        "thin_packet": False,
    }
    est = smooth_v62.novelty_estimate_from_v52(base_nv52)
    assert est is not None
    assert 0.0 < est.mu < 1.0 and est.lo == est.mu == est.hi and est.u_search == 0.0

    thin_nv52 = {
        "claim_system": "human_in_vivo",
        "closest_precedent": {
            "prior_system": "none",
            "prior_condition_match": "none",
            "prior_factor_match": "none",
            "precedent_maturity": "none",
        },
        "biblio": None,
        "thin_packet": True,
    }
    est_thin = smooth_v62.novelty_estimate_from_v52(thin_nv52)
    assert est_thin is not None
    assert est_thin.lo < est_thin.mu and est_thin.u_search >= 0.70
    assert "low_thin_packet" in est_thin.reasons
    assert smooth_v62.novelty_estimate_from_v52(None) is None
