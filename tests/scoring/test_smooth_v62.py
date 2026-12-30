"""Verification suite for the opt-in smooth_v62_proto scoring prototype (J1-J16 & U1-U3).

Verifies Class A monotonicity/unknowns/double-penalty fixes, Class B smooth transitions,
Class C preserved boundaries, and `(mu, u)` interval propagation in ASPID without mutating legacy/v62a.
"""
from unittest.mock import patch

import pytest

from hyparena import prespec
from hyparena.card.models import ClaimVerification
from hyparena.scoring import rules_v5, smooth_v62, v3_extra
from hyparena.tools import compounds
from scripts.validation import score_jumps_grid as jg


@pytest.fixture(autouse=True)
def offline():
    with (
        patch.object(compounds, "lookup", return_value=None),
        patch.object(v3_extra, "readiness_assessment", return_value=(1.0, "invented")),
    ):
        yield


def _eval(card=None, cvs=None, alts=None, **kw):
    return smooth_v62.evaluate_smooth(card or jg.make_card(), cvs or [], alts or {}, **kw)


# ---- Class A: monotonicity, unknowns, and no double penalty ----

def test_j1_meta_analysis_is_never_dropped_by_primary_rct():
    meta_pos = jg.make_record(1, "+", 2000, design="meta_analysis", study_type="meta_analysis", certainty="high")
    rct_pos = jg.make_record(2, "+", 10, effect_class="small")
    r_meta = _eval(cvs=[ClaimVerification(id="c1", evidence=[meta_pos])])
    r_both = _eval(cvs=[ClaimVerification(id="c1", evidence=[meta_pos, rct_pos])])
    assert r_both.chain_state >= r_meta.chain_state > 0.0

    meta_neg = jg.make_record(3, "-", 2000, design="meta_analysis", study_type="meta_analysis", certainty="high")
    rct_neg = jg.make_record(4, "-", 20)
    r_mneg = _eval(cvs=[ClaimVerification(id="c1", counterevidence=[meta_neg])])
    r_bneg = _eval(cvs=[ClaimVerification(id="c1", counterevidence=[meta_neg, rct_neg])])
    assert r_bneg.chain_state <= r_mneg.chain_state < 0.0


@pytest.mark.parametrize("req", [False, True])
def test_j2_adding_positive_evidence_on_any_slot_strictly_increases_chain_state(req):
    card = jg.make_card([
        jg.make_claim("m1", "mechanism", "pathway", chain_role="mechanism", chain_roles=["mechanism"], obj="muscle protein", relation="other", required_for_balance=req),
        jg.make_claim("m2", "mechanism", "pathway", chain_role="mechanism", chain_roles=["mechanism"], obj="muscle mass", relation="other"),
        jg.make_claim("c1", "outcome", "outcome", primary=True, chain_role="outcome", chain_roles=["outcome"]),
    ])
    out = jg.make_record(1, "+", 300)
    weak = jg.make_record(2, "+", 20, design="cells", study_type="other", effect_class="small", comparison="within_group")
    strong = jg.make_record(3, "+", 300, design="animal", study_type="primary_experiment", species="human")

    s0 = _eval(card, [ClaimVerification(id="c1", evidence=[out])])
    s1 = _eval(card, [ClaimVerification(id="m1", evidence=[weak]), ClaimVerification(id="c1", evidence=[out])])
    s2 = _eval(card, [ClaimVerification(id="m1", evidence=[strong]), ClaimVerification(id="c1", evidence=[out])])
    s3 = _eval(card, [ClaimVerification(id="m1", evidence=[strong]), ClaimVerification(id="m2", evidence=[weak]), ClaimVerification(id="c1", evidence=[out])])
    s4 = _eval(card, [ClaimVerification(id="m1", evidence=[strong]), ClaimVerification(id="m2", evidence=[strong]), ClaimVerification(id="c1", evidence=[out])])

    assert s0.chain_state < s1.chain_state < s2.chain_state < s3.chain_state < s4.chain_state
    assert s0.axes["chain_state"].u_search > s2.axes["chain_state"].u_search > s4.axes["chain_state"].u_search == 0.0


def test_j3_adding_weak_real_literature_support_never_decreases_I():
    alts = [jg.make_alt("a0", "sleep"), jg.make_alt("a1", "appetite"), jg.make_alt("a2", "pain")]
    card = jg.make_card(alts=alts)
    out = [ClaimVerification(id="c1", evidence=[jg.make_record(1, "+", 300)])]
    weak_cells = jg.make_record(2, "+", 20, design="cells", study_type="other", effect_class="small", comparison="within_group")
    obs = jg.make_record(3, "+", 30, design="observational", study_type="observational", effect_class="small")
    rct = jg.make_record(4, "+", 300)

    r0 = _eval(card, out)
    r_cells = _eval(card, out, {"a0": ClaimVerification(id="a0", evidence=[weak_cells])})
    r_obs = _eval(card, out, {"a0": ClaimVerification(id="a0", evidence=[obs])})
    r_rct = _eval(card, out, {"a0": ClaimVerification(id="a0", evidence=[rct])})

    assert 0.0 < r0.I <= 0.15
    assert r0.I <= r_cells.I < r_obs.I < r_rct.I


def test_j4_unknown_qualifiers_never_grant_exact_or_trigger_gate():
    cfg = smooth_v62.SmoothConfig(delta=0.4)
    exact_null = jg.make_record(1, "-", 200, effect_numbers={"ci_low": "-0.2", "ci_high": "0.2"})
    for qm in ({}, {"population": "unknown"}, {"species": "unknown", "population": "unknown"}, {"intervention_match": "unknown"}):
        unk_null = jg.make_record(2, "-", 200, qm=qm, effect_numbers={"ci_low": "-0.2", "ci_high": "0.2"})
        r_unk = _eval(cvs=[ClaimVerification(id="c1", counterevidence=[unk_null])], cfg=cfg)
        r_ex = _eval(cvs=[ClaimVerification(id="c1", counterevidence=[exact_null])], cfg=cfg)
        assert r_ex.gate == "filtered"
        assert r_unk.gate == "pass"
        assert r_unk.axes["chain_state"].u_inputs >= 0.5
        assert abs(r_unk.chain_state) < abs(r_ex.chain_state)


def test_j4_null_n_none_not_harsher_than_n10_and_widens_interval():
    r_none = _eval(cvs=[ClaimVerification(id="c1", counterevidence=[jg.make_record(1, "-", None)])])
    r_n10 = _eval(cvs=[ClaimVerification(id="c1", counterevidence=[jg.make_record(2, "-", 10)])])
    assert abs(r_none.chain_state) <= abs(r_n10.chain_state) + 1e-6
    assert r_none.axes["chain_state"].u_inputs >= 0.6
    assert (r_none.axes["chain_state"].hi - r_none.axes["chain_state"].lo) > (r_n10.axes["chain_state"].hi - r_n10.axes["chain_state"].lo)


def test_j4_j5_unknown_system_duration_readiness_and_tested_scope():
    out = [ClaimVerification(id="c1", evidence=[jg.make_record(1, "+", 300)])]
    r_hum = _eval(jg.make_card(system="human"), out)
    r_mouse = _eval(jg.make_card(system="mouse"), out)
    r_sys_unk = _eval(jg.make_card(system="unknown"), out)
    assert r_hum.feasibility < r_sys_unk.feasibility < r_mouse.feasibility
    assert r_sys_unk.axes["feasibility"].hi > r_sys_unk.axes["feasibility"].lo
    assert r_sys_unk.axes["adequacy"].lo < r_sys_unk.axes["adequacy"].hi

    r_dur_months = _eval(jg.make_card(duration_class="months"), out)
    r_dur_unk = _eval(jg.make_card(duration_class="unknown"), out)
    assert r_dur_unk.feasibility <= r_dur_months.feasibility
    assert r_dur_unk.axes["feasibility"].u_inputs > 0

    r_ts_direct = _eval(jg.make_card(tested_scope="direct"), out)
    r_ts_none = _eval(jg.make_card(tested_scope=None), out)
    assert r_ts_none.adequacy_score < r_ts_direct.adequacy_score
    assert r_ts_none.axes["adequacy"].u_criterion > 0

    with patch.object(v3_extra, "readiness_assessment", return_value=(None, "unknown")):
        r_rnone = _eval(jg.make_card(), out)
    with patch.object(v3_extra, "readiness_assessment", return_value=(0.0, "none")):
        r_r0 = _eval(jg.make_card(), out)
    assert r_rnone.feasibility > r_r0.feasibility
    assert r_rnone.axes["feasibility"].lo == pytest.approx(r_r0.feasibility, abs=1e-4)
    assert r_rnone.axes["feasibility"].u_inputs > 0


def test_j6_j13_no_double_penalty_and_uniform_readiness_slope():
    out = [ClaimVerification(id="c1", evidence=[jg.make_record(1, "+", 300)])]
    scores = []
    adqs = []
    for rd in (0.0, 0.25, 0.50, 0.75, 1.0):
        with patch.object(v3_extra, "readiness_assessment", return_value=(rd, "invented")):
            r = _eval(jg.make_card(), out)
            scores.append(r.feasibility)
            adqs.append(r.adequacy_score)
    # Exact uniform +0.05 step per +0.25 readiness; adequacy completely decoupled from readiness
    diffs = [round(scores[i + 1] - scores[i], 4) for i in range(len(scores) - 1)]
    assert all(d == pytest.approx(0.05, abs=1e-4) for d in diffs)
    assert len(set(adqs)) == 1


# ---- Class B: smooth transitions on continuous quantities ----

def test_j7_effect_smd_and_rr_are_continuous_without_plateau():
    r349 = _eval(cvs=[ClaimVerification(id="c1", evidence=[jg.make_record(1, "+", 300, effect_reported="SMD 0.349", effect_class="unclear")])])
    r350 = _eval(cvs=[ClaimVerification(id="c1", evidence=[jg.make_record(2, "+", 300, effect_reported="SMD 0.350", effect_class="unclear")])])
    r800 = _eval(cvs=[ClaimVerification(id="c1", evidence=[jg.make_record(3, "+", 300, effect_reported="SMD 0.80", effect_class="unclear")])])
    assert 0.0 <= (r350.chain_state - r349.chain_state) < 0.005
    assert r800.chain_state > r350.chain_state + 0.02

    rr132 = _eval(cvs=[ClaimVerification(id="c1", evidence=[jg.make_record(4, "+", 300, effect_reported="RR 1.32", effect_class="unclear")])])
    rr133 = _eval(cvs=[ClaimVerification(id="c1", evidence=[jg.make_record(5, "+", 300, effect_reported="RR 1.33", effect_class="unclear")])])
    assert 0.0 <= (rr133.chain_state - rr132.chain_state) < 0.01


def test_j8_no_n96_n97_or_bg_cliff_and_explicit_ci_gate_with_weak_block_warning():
    r96 = _eval(cvs=[ClaimVerification(id="c1", counterevidence=[jg.make_record(1, "-", 96)])])
    r97 = _eval(cvs=[ClaimVerification(id="c1", counterevidence=[jg.make_record(2, "-", 97)])])
    assert r96.gate == r97.gate == "pass"
    assert abs(r97.chain_state - r96.chain_state) < 0.01

    bg_card = jg.make_card([
        jg.make_claim("c0", "premise", None, part="premise", chain_role="background", chain_roles=["background"], obj="muscle loss", relation="other"),
        jg.make_claim("c1", "outcome", "outcome", primary=True, chain_role="outcome", chain_roles=["outcome"]),
    ])
    r_bg = _eval(bg_card, [ClaimVerification(id="c0", counterevidence=[jg.make_record(3, "-", 200)]), ClaimVerification(id="c1", evidence=[jg.make_record(4, "+", 300)])])
    assert r_bg.gate == "pass"
    assert "outweighed_without_refutation:c0" in r_bg.warnings

    # Explicit CI outside delta=0.4 triggers filtered; weak direct plus N=6 blocks with explicit warning
    cfg = smooth_v62.SmoothConfig(delta=0.4)
    ci_null = jg.make_record(5, "-", 400, effect_numbers={"ci_low": "-0.1", "ci_high": "0.25"})
    r_ci = _eval(cvs=[ClaimVerification(id="c1", counterevidence=[ci_null])], cfg=cfg)
    assert r_ci.gate == "filtered" and r_ci.gate_reason == "refuted_chain"
    r_blk = _eval(cvs=[ClaimVerification(id="c1", evidence=[jg.make_record(6, "+", 6)], counterevidence=[ci_null])], cfg=cfg)
    assert r_blk.gate == "pass"
    assert "blocked_by_direct_plus:c1" in r_blk.warnings
    assert "weak_direct_plus_block:c1" in r_blk.warnings
    assert r_blk.axes["chain_state"].u_dispersion >= 0.8


def test_j9_j10_j11_j12_smooth_adequacy_novelty_scope_and_symmetric_n():
    span = "Randomized double-blind placebo-controlled RCT measuring grip score at 12 weeks."
    out = [ClaimVerification(id="c1", evidence=[jg.make_record(1, "+", 300)])]
    r74 = _eval(jg.make_card(n_planned=74, span=span), out)
    r76 = _eval(jg.make_card(n_planned=76, span=span), out)
    r200 = _eval(jg.make_card(n_planned=200, span=span), out)
    assert 0.0 < (r76.adequacy_score - r74.adequacy_score) < 0.01
    assert r200.adequacy_score > r76.adequacy_score

    # J10: smooth novelty maturity
    n4 = smooth_v62.project_v52_smooth("human_in_vivo", "human_in_vivo", "same_condition", "exact_or_partial", "early_same_level", n_xy_rct=4)
    n5 = smooth_v62.project_v52_smooth("human_in_vivo", "human_in_vivo", "same_condition", "exact_or_partial", "early_same_level", n_xy_rct=5)
    assert 0.0 < (n4.mu - n5.mu) < 0.03
    na29 = smooth_v62.project_v52_smooth("animal_in_vivo", "animal_in_vivo", "same_condition", "exact_or_partial", "early_same_level", n_xy=29)
    na30 = smooth_v62.project_v52_smooth("animal_in_vivo", "animal_in_vivo", "same_condition", "exact_or_partial", "early_same_level", n_xy=30)
    assert 0.0 < (na29.mu - na30.mu) < 0.02

    # J11: smooth scope across N=99 -> 100
    hm = jg.make_card([
        jg.make_claim("m1", "mechanism", "pathway", chain_role="mechanism", chain_roles=["mechanism"], obj="senescence", hallmark="cellular_senescence", relation="other"),
        jg.make_claim("c1", "outcome", "outcome", primary=True, chain_role="outcome", chain_roles=["outcome"]),
    ])
    s99 = _eval(hm, [ClaimVerification(id="m1", evidence=[jg.make_record(2, "+", 99, design="animal", study_type="primary_experiment", effect_class="large")]), ClaimVerification(id="c1", evidence=[jg.make_record(3, "+", 300)])])
    s100 = _eval(hm, [ClaimVerification(id="m1", evidence=[jg.make_record(4, "+", 100, design="animal", study_type="primary_experiment", effect_class="large")]), ClaimVerification(id="c1", evidence=[jg.make_record(5, "+", 300)])])
    assert 0.0 <= (s100.scope_score - s99.scope_score) < 0.02

    # J12: symmetric precision strictly increasing 2 < 4 < 100 < 300 < 3000
    vals = [smooth_v62.symmetric_precision(n, "between_groups")[0] for n in (2, 4, 100, 300, 3000)]
    assert vals == sorted(vals) and len(set(vals)) == 5


# ---- Class C: preserved hard safety, translational, and structural boundaries ----

def test_j14_j15_j16_class_c_boundaries_preserved():
    out = [ClaimVerification(id="c1", evidence=[jg.make_record(1, "+", 300)])]
    r_unsafe = _eval(jg.make_card(), out, implementation={"safety_flags": ["irreversible_no_ltfu"]})
    assert r_unsafe.gate == "filtered" and r_unsafe.gate_reason == "unsafe_protocol"

    r_mouse = _eval(jg.make_card(system="mouse"), out)
    r_prereq = _eval(jg.make_card(tested_scope="prerequisite"), out)
    r_hum = _eval(jg.make_card(system="human"), out)
    assert r_mouse.adequacy_score < r_prereq.adequacy_score < r_hum.adequacy_score

    r_unrel = _eval(cvs=[ClaimVerification(id="c1", evidence=[jg.make_record(2, "+", 300, qm={"species": "yes", "population": "yes", "intervention_match": "other"})])])
    assert r_unrel.links["c1"]["F"] == 0.0

    r_noctrl = _eval(jg.make_card(control="none", design="single_arm", span="Single-arm open-label study without control."), out)
    assert r_noctrl.adequacy_score == 0.0 and r_noctrl.adequacy_label == "flawed_structural"


def test_real_replay_guards_sign_conflict_upstream_related_and_observational_cap():
    # Sign-conflicted counterevidence (effect == expected claim direction) is dropped
    wrong_contra = jg.make_record(1, "-", 200, effect="increase", effect_class="medium", relation_to_claim="direct_contradiction")
    r_sc = _eval(cvs=[ClaimVerification(id="c1", counterevidence=[wrong_contra])])
    assert r_sc.links["c1"]["A"] == 0.0

    # Upstream-duplicated PMID in `related` outcome counterevidence does not double-count on outcome
    card = jg.make_card([
        jg.make_claim("m1", "mechanism", "pathway", chain_role="mechanism", chain_roles=["mechanism"], obj="protein", relation="other"),
        jg.make_claim("c1", "outcome", "outcome", primary=True, chain_role="outcome", chain_roles=["outcome"]),
    ])
    up_rec = jg.make_record(2, "+", 100)
    dup_rel = jg.make_record(2, "-", 100, relation_to_claim="related")
    r_dup = _eval(card, [ClaimVerification(id="m1", evidence=[up_rec]), ClaimVerification(id="c1", counterevidence=[dup_rel])])
    assert r_dup.links["c1"]["A"] == 0.0

    # Prospective observational human cohort stays capped below rigorous RCT (<= 0.75)
    obs_card = jg.make_card(
        design="observational",
        control="none",
        n_planned=2000,
        span="Prospective longitudinal cohort study (n=2000) with propensity-score multivariable adjustment for confounders.",
    ).model_copy(update={"hypothesis_type": "observational"})
    r_obs = _eval(obs_card, [ClaimVerification(id="c1", evidence=[jg.make_record(3, "+", 300)])])
    assert r_obs.adequacy_score <= 0.75 and r_obs.adequacy_label == "direct_observational"


# ---- Uncertainty model (U1-U3) & ASPID interval propagation + legacy isolation ----

def test_u1_u2_u3_uncertainty_intervals_in_aspid_and_legacy_untouched():
    spec = prespec.load(jg.SPEC)
    anchors = {a["id"]: jg._anchor_smooth(a) for a in spec["anchors"]}
    known_nov = smooth_v62.AxisEstimate(0.75, 0.75, 0.75)

    strong_card = _eval(
        jg.make_card(alts=[jg.make_alt("a0", "sleep")]),
        [ClaimVerification(id="c1", evidence=[jg.make_record(1, "+", 300, effect_reported="SMD 0.80")])],
        {"a0": ClaimVerification(id="a0", evidence=[jg.make_record(2, "+", 300)])},
        novelty_estimate=known_nov,
    )
    with patch.object(v3_extra, "readiness_assessment", return_value=(None, "unknown")):
        unknown_card = _eval(
            jg.make_card(system="unknown", duration_class="unknown", tested_scope=None),
            [],
            novelty_estimate=None,
        )
    conflict_card = _eval(
        jg.make_card(),
        [ClaimVerification(id="c1", evidence=[jg.make_record(3, "+", 300)], counterevidence=[jg.make_record(4, "-", 300)])],
        novelty_estimate=known_nov,
    )

    # U1: missingness widens spread and never turns chain_state negative
    assert unknown_card.chain_state == 0.0
    assert unknown_card.uncertainty_summary["u_inputs"] > strong_card.uncertainty_summary["u_inputs"]
    assert unknown_card.uncertainty_summary["u_search"] > strong_card.uncertainty_summary["u_search"]

    # U2: opposing evidence raises u_dispersion and widens chain_state interval
    assert conflict_card.axes["chain_state"].u_dispersion > 0.5
    assert (conflict_card.axes["chain_state"].hi - conflict_card.axes["chain_state"].lo) > (
        strong_card.axes["chain_state"].hi - strong_card.axes["chain_state"].lo
    )

    # U1 & U3 in ASPID: wider std for unknown_card, and unknown_card never beats proven strong_card
    agg = smooth_v62.rank_smooth({**anchors, "STRONG": strong_card, "UNKNOWN": unknown_card}, "funding", K=2000, seed=0)
    assert agg is not None
    assert agg.std["UNKNOWN"] > agg.std["STRONG"]
    assert agg.pairwise["STRONG"]["UNKNOWN"] > 0.85

    # Verify legacy & v62a outputs are 100% unaffected by smooth_v62, and J1/J2/J3 are monotone in ASPID
    grid_report = jg.run(spec)
    assert grid_report["transitions"]["J8_gate_null_n96_n97"]["before"]["legacy"]["gate"] == "pass"
    assert grid_report["transitions"]["J8_gate_null_n96_n97"]["after"]["legacy"]["gate"] == "filtered"
    assert grid_report["transitions"]["J8_gate_null_n96_n97"]["after"]["smooth"]["gate"] == "pass"
    for key in ("J1_meta_plus_rct", "J2_slots_add_positive", "J3_alt_fallback_to_weak_lit"):
        pair = grid_report["transitions"][key]
        for prof in ("evidence", "funding", "frontier"):
            assert pair["after"]["smooth"]["aspid"][prof]["expected"] >= pair["before"]["smooth"]["aspid"][prof]["expected"]
