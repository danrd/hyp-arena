"""Automated pytest regression suite for Echelon 1 of the HypArena calibration bench.

Verifies deterministic properties without LLM or network calls:
  - Strict scalar + ASPID rank monotonicity across 24 single-step degradations
    (including the reviewer's `population_or_model: confirmed -> insufficient` at `arms=0.25, delivery=insufficient`).
  - All 18 adversarial hack & preference checks (unbuilt dish vs ready RCT, 40 donor hearts,
    mouse jump < ex vivo < direct RCT, bare N=24 zero bonus, pilot placeholder, single-arm,
    pseudoreplication, safety flags, modality & arms ladders, ASPID admission rule).
  - Exhaustive 768-state (3072-transition) feasibility grid monotonicity.
  - Negative control (`v5_draft_buggy`) fails known bugs so the bench cannot silently go stale.
"""
from __future__ import annotations

from scripts.calibration import calibration_bench as cb


def test_echelon1_grid_strict_monotonicity():
    """Exhaustive 768-state Cartesian grid must have 0 violations for clean v5 and catch the draft bug."""
    res_clean = cb.run_suite_1c_grid(cb.VARIANTS["v5_fixed_threats"])
    assert res_clean["states"] == 768
    assert res_clean["transitions_checked"] == 3072
    assert res_clean["violations"] == 0, f"Grid violations: {res_clean['sample_violations']}"
    assert res_clean["range_r0"] == (0.1, 0.4)
    assert res_clean["range_r05"] == (0.3, 0.9)
    assert res_clean["range_r1"] == (0.4, 1.0)

    res_buggy = cb.run_suite_1c_grid(cb.VARIANTS["v5_draft_buggy"])
    assert res_buggy["violations"] > 0, "Negative control v5_draft_buggy must fail grid monotonicity"


def test_echelon1_monotonicity_and_adversarial_v5_production():
    """Production Method v5 (`hyparena.scoring.rules_v5` + `aspid_v3.rank_v5` + `threats.checklist_v5`
    + `v3_extra.feasibility_v5`) must pass 100% of Suite 1A (24/24) and Suite 1B (18/18)."""
    cb._disable_network_lookups()
    pool = cb.build_echelon1_adversarial_pool()

    cfg = cb.VARIANTS["v5.0_prod"]
    s1a = cb.run_suite_1a_monotonicity(cfg, pool)
    assert s1a["violations"] == [], f"Suite 1A violations: {s1a['violations']}"
    assert s1a["passed"] == s1a["checked"] == 24

    s1b = cb.run_suite_1b_adversarial(cfg, pool)
    failed = [c for c in s1b["checks"] if not c["pass"]]
    assert failed == [], f"Suite 1B failed checks: {failed}"
    assert s1b["passed"] == s1b["total"] == 18


def test_production_threats_v5_and_mcid_guard():
    """Verify production `threats.checklist_v5` separates low/some_concerns/high and
    `v3_extra.precision_diagnostic` blocks bare underpowered 12 vs 12 on MCID-catalog endpoints."""
    from hyparena.alternatives import threats
    from hyparena.card.models import HypothesisCard
    from hyparena.scoring import v3_extra

    cb._disable_network_lookups()
    pool = {c["id"]: c for c in cb.build_echelon1_adversarial_pool()}

    # 1. Thorough double-blind RCT -> low
    c_rct = HypothesisCard.model_validate(pool["S01_READY_ORAL_RCT"]["card"])
    ck_rct = threats.checklist_v5(c_rct, experiment_text=pool["S01_READY_ORAL_RCT"]["experiment_text"], arm_count=2)
    assert ck_rct["worst_domain_risk"] == "low"

    # 2. Single-arm trial without control -> high (violated)
    c_1a = HypothesisCard.model_validate(pool["S15_SINGLE_ARM"]["card"])
    ck_1a = threats.checklist_v5(c_1a, experiment_text=pool["S15_SINGLE_ARM"]["experiment_text"], arm_count=1)
    assert ck_1a["worst_domain_risk"] == "high"
    assert "control_allocation" in ck_1a["violated"]

    # 3. Bare 12 vs 12 on gait speed (MCID catalog, underpowered_for_typical) -> null_inference_supported is False
    c_n24 = HypothesisCard.model_validate(pool["S13_BARE_N24"]["card"])
    pr_n24 = v3_extra.precision_diagnostic(c_n24, experiment_text=pool["S13_BARE_N24"]["experiment_text"])
    assert pr_n24["tier"] == "mcid_catalog"
    assert pr_n24["precision_class"] == "underpowered_for_typical"
    assert pr_n24["null_inference_supported"] is False


def test_v5_on_negative_uses_precision_diagnostic_and_blocks_pseudoreplication():
    """Method v5 must strip unconditional `on_negative` credit when `pseudoreplication_risk` is True
    or `null_inference_supported` is False, even if `precision_status` was loosely marked `stated_for_contrast`."""
    from hyparena.card.models import ClaimVerification, HypothesisCard
    from hyparena.scoring import rules_v4

    cb._disable_network_lookups()
    c_pseudo = cb.build_synthetic_case(
        "NEG_PSEUDO",
        claim_human_organismal=False,
        system="mouse",
        n_per_contrast="100 cells from 1 mouse per arm",
        experimental_unit="cell",
        precision_basis="powered at 80% for 0.5 SD",
        precision_status="stated_for_contrast",
        n_alts_total=1,
        n_alts_elim=1,
    )
    c_pseudo["card"]["proposed_alternatives"][0]["on_positive"] = "unchanged"
    c_pseudo["card"]["proposed_alternatives"][0]["on_negative"] = "eliminated"
    c_pseudo["card"]["proposed_alternatives"][0]["alt_kind"] = "negative_barrier"

    card = HypothesisCard.model_validate(c_pseudo["card"])
    cvs = [ClaimVerification.model_validate(v) for v in c_pseudo["verifications"]]
    alts = {k: ClaimVerification.model_validate(v) for k, v in c_pseudo["alternatives"].items()}

    # v4.4 legacy only checked precision_status == "stated_for_contrast" -> kept eliminated
    c4_legacy, _, _, _, _ = rules_v4.prepare_for_v4(
        card, cvs, alts, experiment_text=c_pseudo["experiment_text"], use_precision_diagnostic_for_null=False
    )
    assert c4_legacy.proposed_alternatives[0].on_negative == "eliminated"

    # v5 checks precision_diagnostic (pseudoreplication_risk=True) -> strips unconditional on_negative
    c5, _, _, _, _ = rules_v4.prepare_for_v4(
        card, cvs, alts, experiment_text=c_pseudo["experiment_text"], use_precision_diagnostic_for_null=True
    )
    assert c5.proposed_alternatives[0].on_negative == "unchanged"
    assert c5.proposed_alternatives[0].conditional_on_negative == "eliminated"


def test_threats_v5_prefers_structured_v20_fields():
    """Structured v20 fields (`blinding`, `randomization`, `specificity_control`) take precedence over regex."""
    from hyparena.alternatives import threats
    from hyparena.card.models import HypothesisCard

    # Terse human RCT with NO blinding text, but explicit structured `blinding="double_blind"`
    c = cb.build_synthetic_case("V20_H", blinding_phrase="parallel group trial")
    c["card"]["decisive_experiment"]["blinding"] = "double_blind"
    c["card"]["decisive_experiment"]["randomization"] = "randomized"
    ck = threats.checklist_v5(HypothesisCard.model_validate(c["card"]), experiment_text=c["experiment_text"], arm_count=2)
    assert ck["domains"]["blinding"] == "addressed"
    assert ck["worst_domain_risk"] == "low"

    # Explicit `specificity_control="absent"` in cells -> violated -> high
    c_cells = cb.build_synthetic_case("V20_C", claim_human_organismal=False, system="cells", blinding_phrase="independent donors")
    c_cells["card"]["decisive_experiment"]["specificity_control"] = "absent"
    ck_c = threats.checklist_v5(HypothesisCard.model_validate(c_cells["card"]), experiment_text=c_cells["experiment_text"], arm_count=2)
    assert ck_c["domains"]["specificity"] == "violated"
    assert ck_c["worst_domain_risk"] == "high"


def test_report_v2_renders_v5_adequacy_and_diagnostics():
    """End-to-end check that `report_html.build` + `report_v2.render` supports `method='v5'` with zero errors."""
    from hyparena.reports import report_html as rh, report_v2

    cb._disable_network_lookups()
    c1 = cb.build_synthetic_case("H01", system="human", duration_class="months")
    c2 = cb.build_synthetic_case("H02", system="mouse", duration_class="weeks", tested_scope="prerequisite")

    run, scores, units, texts = {}, {}, [], {}
    for raw in (c1, c2):
        hid = raw["id"]
        run[hid] = {
            "meta": {"as_of": "2026-10-01", "method": "v5"},
            "items": [{
                "id": hid,
                "outcome": "ranked",
                "card": raw["card"],
                "verification": {"claims": raw["verifications"]},
                "v3": {"P": 0.8, "I": 0.5, "headroom_I": 0.7, "scope": "organ", "gate": "pass", "weights": {}, "links": {}},
                "v3_alternatives": raw["alternatives"],
                "implementation_readiness": raw["implementation_readiness"],
                "scoring_experiment_text": raw["experiment_text"],
            }],
        }
        scores[hid] = {"P": 0.8, "endpoint_clinical": "function", "trend_pubmed": 0.5, "ai_role": "none"}
        units.append({"id": hid, "type": "drug/supplement"})
        texts[hid] = f"Title: {hid}\n{raw['experiment_text']}"

    rep = rh.build(
        run, scores, units, texts,
        meta={"method": "v5", "pool": "test-v5", "title_ru": "Тест v5", "about_ru": "Проверка v5", "date": "2026-12-06", "sha": "test"},
    )
    assert rep["hyps"]["H01"]["adequacy"] == "direct_rigorous"
    assert rep["hyps"]["H02"]["adequacy"] == "indirect_animal"
    assert rep["hyps"]["H01"]["worst_domain_risk"] == "low"

    d = report_v2.data(rep)
    by_id = {r["id"]: r for r in d["results"]}
    assert by_id["H01"]["adequacy"] == "direct_rigorous"
    assert "adequacy_reasons" in by_id["H01"]
    html_out = report_v2.render(rep)
    assert "Адекватность эксперимента" in html_out
    assert "Диагностика эксперимента" in html_out


def test_pipeline_accepts_method_v5_fake_end_to_end():
    """Verify `pipeline.run` with `configs/v5-flash.yaml` (`method: v5`, `normalize_version: v20`)
    runs cleanly in fake mode and records `METHOD_V5_VERSION`."""
    from hyparena import METHOD_V5_VERSION
    from hyparena import pipeline

    res = pipeline.run(
        ["Metformin activates AMPK and improves gait speed in older adults in a 24-week double-blind placebo-controlled RCT."],
        config="configs/v5-flash.yaml",
        fake=True,
    )
    assert res["meta"]["method"] == "v5"
    assert res["meta"]["method_version"] == METHOD_V5_VERSION == "v5.0"
    assert len(res["items"]) == 1


def test_echelon1_negative_control_catches_known_risks():
    """Ensure the bench actually detects the reviewer monotonicity bug and threats constant-'high' bug."""
    cb._disable_network_lookups()
    pool = cb.build_echelon1_adversarial_pool()

    buggy = cb.VARIANTS["v5_draft_buggy"]
    s1b_buggy = cb.run_suite_1b_adversarial(buggy, pool)
    failed_names = {c["name"] for c in s1b_buggy["checks"] if not c["pass"]}
    assert "01_UNBUILT_DISH_LOSES_TO_READY_RCT" in failed_names
    assert "12_REVIEWER_MONOTONICITY_PAIR" in failed_names
    assert "16_THREATS_WDR_NOT_CONSTANT" in failed_names
    assert "17_ADEQUACY_ASPID_ADMISSION" in failed_names


def test_funding_profile_uses_hype_momentum_with_legacy_fallback():
    """Method v5 `funding` profile uses 3-pillar `hype_momentum` and gracefully falls back to `trend_pubmed`."""
    from hyparena.scoring import aspid_v3

    prof, ids = aspid_v3.load(aspid_v3.PROFILES_V5)["funding"]
    assert "hype_momentum" in ids
    assert "trend_pubmed" not in ids

    base_v5 = {"P": 0.8, "scope": "organ", "I": 0.6, "headroom_I": 0.8, "adequacy": "direct_rigorous", "gate": "pass"}
    base_ex = {
        "chain_state": 0.5, "feasibility": 0.8, "ai_role": "none", "N": "analog",
        "endpoint_clinical": "function", "best_design_outcome": "rct", "independent_outcome": 2,
    }
    res = aspid_v3.rank_v5(
        {
            "H_HIGH": (base_v5, {**base_ex, "hype_momentum": 1.2}),
            "H_LOW": (base_v5, {**base_ex, "hype_momentum": -0.8}),
        },
        "funding",
        K=500,
        seed=0,
    )
    assert res is not None and res.order[0] == "H_HIGH"

    # Legacy input with only trend_pubmed still resolves cleanly via fallback
    vals = aspid_v3.values_of(base_v5, {**base_ex, "trend_pubmed": 0.75})
    assert vals["hype_momentum"] == 0.75


def test_deduplicate_reviews_preserves_meta_analysis_against_non_rct_primary():
    """`deduplicate_reviews_with_primary` drops narrative `review` on any primary, drops `meta_analysis`
    only when primary `rct` exists, and preserves `meta_analysis` against animal/non_randomised/cells."""
    from hyparena.card.models import ClaimVerification, EvidenceRecord
    from hyparena.scoring import rules_v5

    def _rec(rid: str, design: str) -> EvidenceRecord:
        return EvidenceRecord(source="PubMed", record_id=rid, quote="q", quote_role="finding", design=design)

    # Case 1: meta_analysis + animal + review -> drop review, KEEP meta_analysis
    cv1 = ClaimVerification(id="c1", evidence=[_rec("PMID:1", "meta_analysis"), _rec("PMID:2", "animal"), _rec("PMID:3", "review")])
    out1, n1 = rules_v5.deduplicate_reviews_with_primary([cv1])
    assert n1 == 1
    assert [r.design for r in out1[0].evidence] == ["meta_analysis", "animal"]

    # Case 2: meta_analysis + primary rct -> drop meta_analysis to prevent double-counting
    cv2 = ClaimVerification(id="c2", evidence=[_rec("PMID:10", "meta_analysis"), _rec("PMID:11", "rct")])
    out2, n2 = rules_v5.deduplicate_reviews_with_primary([cv2])
    assert n2 == 1
    assert [r.design for r in out2[0].evidence] == ["rct"]


def test_strong_refutation_requires_power_for_null_rcts_but_keeps_negative_weight():
    """Underpowered null RCTs (N=12..30, power<0.50) must NOT fire the hard `refuted` gate under v36/v5,
    while keeping their power-scaled negative weight in chain_state. Powered null RCTs (N>=100),
    meta-analyses, and present opposite-direction RCTs still fire the hard gate."""
    from hyparena.card.models import Claim, ClaimVerification, EvidenceRecord, HypothesisCard
    from hyparena.scoring import rules_v32 as r32

    card = HypothesisCard(
        id="H_PWR",
        hypothesis_type="interventional",
        claim_plain="Drug X improves gait speed in older adults.",
        pico={
            "population": {"species": "human", "label": "older adults"},
            "intervention": [{"type": "compound", "label": "Drug X"}],
            "outcome": {"metric": "gait speed", "label": "gait speed"},
        },
        claims=[
            Claim(
                id="c1", subject="Drug X", relation="improves_healthspan_in", object="humans",
                qualifiers={"species": "human", "measure": "gait speed"}, link="outcome",
            )
        ],
    )

    def _ce(n_total, *, design="rct", effect="no_effect", effect_class="none"):
        return ClaimVerification(
            id="c1",
            counterevidence=[
                EvidenceRecord(
                    source="PubMed", record_id="PMID:999", quote="No difference between groups.",
                    quote_role="finding", design=design, comparison="between_groups",
                    n_total=n_total, effect=effect, effect_class=effect_class,
                    qualifiers_match={"intervention_match": "exact", "species": "yes"},
                )
            ],
        )

    # 1. Underpowered null RCT N=12 (power=0.103): gate stays pass, negative weight preserved
    r_12 = r32.evaluate(card, [_ce(12)], {}, v36=True)
    assert r_12.gate == "pass"
    assert r_12.links["c1"][4] > 0.08 and r_12.links["c1"][4] < 0.15
    assert r_12.chain_state < 0.0

    # 2. Underpowered null RCT N=30 (power=0.194): gate stays pass
    r_30 = r32.evaluate(card, [_ce(30)], {}, v36=True)
    assert r_30.gate == "pass"

    # 3. Well-powered null RCT N=1200 (power=1.0): hard gate fires
    r_1200 = r32.evaluate(card, [_ce(1200)], {}, v36=True)
    assert r_1200.gate == "filtered"

    # 4. Meta-analysis or significant opposite-direction RCT (even N=30): hard gate fires
    r_ma = r32.evaluate(card, [_ce(None, design="meta_analysis")], {}, v36=True)
    assert r_ma.gate == "filtered"
    r_harm = r32.evaluate(card, [_ce(30, effect="decrease", effect_class="medium")], {}, v36=True)
    assert r_harm.gate == "filtered"


def test_structured_predictions_v5_code_decides_discrimination():
    """`ground_discrimination_v4` with structured v5 predictions rejects paraphrased identical directions,
    unknown directions, and mismatched targets, while accepting strictly conflicting directions on the same target."""
    from hyparena.alternatives import alternatives_v3 as av
    from hyparena.card.llm import render

    exp_txt = "Double-blind RCT comparing active Drug X vs matched placebo on gait speed at 24 weeks."
    base_alt = {
        "discrimination_version": "v5",
        "control_span": "active Drug X vs matched placebo",
        "loophole": "",
        "loophole_ruled_out_why": "Matched placebo eliminates expectancy bias.",
        "prediction_hypothesis": "Gait speed declines less under Drug X",
        "prediction_alternative": "Decline in gait speed is also reduced via nonspecific placebo",
        "on_positive": "eliminated",
        "on_negative": "unchanged",
    }

    # 1. Paraphrased free text, but structured directions BOTH 'decrease' on (C1, O1, T1) -> downgraded!
    g_same = av.ground_discrimination_v4(
        {
            **base_alt,
            "prediction_hypothesis_struct": {"contrast_id": "C1", "outcome_id": "O1", "timepoint_id": "T1", "direction": "decrease"},
            "prediction_alternative_struct": {"contrast_id": "C1", "outcome_id": "O1", "timepoint_id": "T1", "direction": "decrease"},
        },
        exp_txt,
    )
    assert g_same["on_positive"] == "weakened"
    assert g_same["discrimination_downgrade_reason"] == "identical_structured_prediction_direction"

    # 2. Alternative direction 'unknown' -> downgraded!
    g_unk = av.ground_discrimination_v4(
        {
            **base_alt,
            "prediction_hypothesis_struct": {"contrast_id": "C1", "outcome_id": "O1", "timepoint_id": "T1", "direction": "decrease"},
            "prediction_alternative_struct": {"contrast_id": "C1", "outcome_id": "O1", "timepoint_id": "T1", "direction": "unknown"},
        },
        exp_txt,
    )
    assert g_unk["on_positive"] == "weakened"
    assert g_unk["discrimination_downgrade_reason"] == "prediction_direction_unknown"

    # 3. Different outcome_id (O1 vs O2) -> downgraded!
    g_diff_o = av.ground_discrimination_v4(
        {
            **base_alt,
            "prediction_hypothesis_struct": {"contrast_id": "C1", "outcome_id": "O1", "timepoint_id": "T1", "direction": "increase"},
            "prediction_alternative_struct": {"contrast_id": "C1", "outcome_id": "O2", "timepoint_id": "T1", "direction": "no_effect"},
        },
        exp_txt,
    )
    assert g_diff_o["on_positive"] == "weakened"
    assert g_diff_o["discrimination_downgrade_reason"] == "predictions_different_outcome_id"

    # 4. Same target (C1, O1, T1), strictly different concrete directions (increase vs no_effect) -> eliminated!
    g_ok = av.ground_discrimination_v4(
        {
            **base_alt,
            "prediction_hypothesis_struct": {"contrast_id": "C1", "outcome_id": "O1", "timepoint_id": "T1", "direction": "increase"},
            "prediction_alternative_struct": {"contrast_id": "C1", "outcome_id": "O1", "timepoint_id": "T1", "direction": "no_effect"},
        },
        exp_txt,
    )
    assert g_ok["on_positive"] == "eliminated"
    assert g_ok["discrimination_downgrade_reason"] == ""

    # 5. Template propose_alternatives/v5 renders cleanly
    rendered = render(
        "propose_alternatives", "v5",
        as_of="2026-10-01", claim_plain="Drug X improves gait speed.", chain=[],
        experiment="RCT", registry_text=exp_txt, abstracts=[], relations="other",
        experiment_elements_hint="Outcomes: O1=gait speed | Timepoint: T1=24 weeks",
        history_text="",
    )
    assert "prediction_hypothesis_struct" in rendered
    assert "experiment_elements" in rendered
