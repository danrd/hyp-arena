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


def test_candidate_is_strictly_isolated_from_production_policies():
    card = _card()
    with pytest.raises(ValueError, match="Unknown scoring policy"):
        rules_v5.evaluate(card, [], policy_id="v62_candidate")

    package = Path(v62_candidate.__file__).parents[1]
    users = [
        p.name
        for p in package.rglob("*.py")
        if p.name != "v62_candidate.py"
        and re.search(r"scoring\.v62_candidate|\bv62_candidate\b", p.read_text(encoding="utf-8"))
    ]
    assert users == []
