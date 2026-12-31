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


def test_report_v2_renders_v5_adequacy_and_diagnostics(monkeypatch):
    """End-to-end check that `report_html.build` + `report_v2.render` supports `method='v5'` with zero errors."""
    from hyparena.reports import report_html as rh, report_v2
    from hyparena.tools import clinicaltrials

    # An unresolved synthetic compound with a cutoff would otherwise query the trial registry.
    monkeypatch.setattr(clinicaltrials, "compound_phase",
                        lambda *a, **kw: {"matched": False, "max_phase": None, "ncts": []})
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


def test_pipeline_accepts_method_v5_fake_end_to_end(empty_literature):
    """Verify `pipeline.run` with `configs/runs/v5-flash.yaml` (`method: v5`, `normalize_version: v20`)
    runs cleanly in fake mode and records `METHOD_V5_VERSION`."""
    from hyparena import METHOD_V5_VERSION
    from hyparena import pipeline

    res = pipeline.run(
        ["Metformin activates AMPK and improves gait speed in older adults in a 24-week double-blind placebo-controlled RCT."],
        config="configs/runs/v5-flash.yaml",
        fake=True,
    )
    assert res["meta"]["method"] == "v5"
    assert res["meta"]["method_version"] == METHOD_V5_VERSION == "v6.0"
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

    # 5. Pooled power across TWO INDEPENDENT n=80 null RCTs (pooled N=160, power=0.716 >= 0.50) fires gate,
    #    whereas two duplicate reports of the SAME n=80 trial do NOT pool and stay pass.
    r_indep = ClaimVerification(
        id="c1",
        counterevidence=[
            EvidenceRecord(
                source="PubMed", record_id="PMID:901", lab_or_cohort="LAB-A",
                quote="No difference between groups.", quote_role="finding",
                design="rct", comparison="between_groups", n_total=80,
                effect="no_effect", effect_class="none",
                qualifiers_match={"intervention_match": "exact", "species": "yes"},
            ),
            EvidenceRecord(
                source="PubMed", record_id="PMID:902", lab_or_cohort="LAB-B",
                quote="No difference between groups.", quote_role="finding",
                design="rct", comparison="between_groups", n_total=80,
                effect="no_effect", effect_class="none",
                qualifiers_match={"intervention_match": "exact", "species": "yes"},
            ),
        ],
    )
    assert r32.evaluate(card, [r_indep], {}, v36=True).gate == "filtered"
    r_dup = ClaimVerification(
        id="c1",
        counterevidence=[
            EvidenceRecord(
                source="PubMed", record_id="PMID:903", reports_trial="NCT00001111",
                quote="No difference between groups.", quote_role="finding",
                design="rct", comparison="between_groups", n_total=80,
                effect="no_effect", effect_class="none",
                qualifiers_match={"intervention_match": "exact", "species": "yes"},
            ),
            EvidenceRecord(
                source="PubMed", record_id="PMID:904", reports_trial="NCT00001111",
                quote="No difference between groups.", quote_role="finding",
                design="rct", comparison="between_groups", n_total=80,
                effect="no_effect", effect_class="none",
                qualifiers_match={"intervention_match": "exact", "species": "yes"},
            ),
        ],
    )
    assert r32.evaluate(card, [r_dup], {}, v36=True).gate == "pass"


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


def test_prepare_for_v4_promotes_polarity_matching_related_records_from_no_stance():
    """v23/v24 verifier places all `related` records in `cv.no_stance`. `prepare_for_v4` must recover
    polarity-matching `related` findings for intermediate mechanism & organismal outcome priors
    (weighted as `adjacent` x0.5 in rules_v32), while never promoting `no_effect`, `unknown`, or
    opposite-direction records."""
    from hyparena.card.models import Claim, ClaimVerification, EvidenceRecord, HypothesisCard
    from hyparena.scoring import rules_v4, rules_v5

    card = HypothesisCard(
        id="H_REL",
        hypothesis_type="interventional",
        claim_plain="Drug X improves gait speed in older adults via AMPK activation.",
        pico={
            "population": {"species": "human", "label": "older adults"},
            "intervention": [{"type": "compound", "label": "Drug X"}],
            "outcome": {"metric": "gait speed", "label": "gait speed"},
        },
        claims=[
            Claim(
                id="c1", subject="Drug X", relation="activates", object="AMPK",
                role="mechanism", link="pathway", chain_role="mechanism",
            ),
            Claim(
                id="c2", subject="Drug X", relation="improves_healthspan_in", object="humans",
                qualifiers={"species": "human", "measure": "gait speed"},
                role="outcome", link="outcome", chain_roles=["novel_contribution", "outcome"],
            ),
        ],
    )

    def _rel(pmid, effect, *, design="rct", system="human", im="class", quote="Same-class agent improved gait speed."):
        return EvidenceRecord(
            source="PubMed", record_id=f"PMID:{pmid}", quote=quote, quote_role="finding",
            design=design, system=system, comparison="between_groups", n_total=120,
            effect=effect, effect_class="medium", relation_to_claim="related",
            qualifiers_match={"intervention_match": im, "species": "yes"},
        )

    cv_mech = ClaimVerification(
        id="c1",
        no_stance=[
            _rel("1001", "increase", design="animal", system="mouse", im="exact", quote="Drug X activated AMPK in mouse muscle."),
            _rel("1002", "decrease", design="animal", system="mouse", im="exact", quote="Drug X reduced AMPK in mouse muscle."),
            _rel("1003", "no_effect", design="animal", system="mouse", im="exact", quote="Drug X did not alter AMPK."),
        ],
    )
    cv_out = ClaimVerification(
        id="c2",
        no_stance=[
            _rel("2001", "increase", design="rct", system="human", im="class", quote="Same-class analog improved gait speed by 0.12 m/s."),
            _rel("2002", "increase", design="cells", system="in_vitro", im="exact", quote="Drug X improved contraction in cultured myotubes."),
            _rel("2003", "unknown", design="rct", system="human", im="class", quote="Same-class analog was assessed for gait speed."),
        ],
    )

    _, cvs4, _, _, _ = rules_v4.prepare_for_v4(card, [cv_mech, cv_out])
    by_id = {cv.id: cv for cv in cvs4}
    assert [r.record_id for r in by_id["c1"].evidence] == ["PMID:1001"]
    assert [r.record_id for r in by_id["c2"].evidence] == ["PMID:2001"]

    res = rules_v5.evaluate(card, [cv_mech, cv_out], {})
    assert res.chain_state > 0.0
    assert res.coverage == 1.0

    # Undirected relation (`changes_biomarker` without `direction` qualifier) must NOT promote arbitrary related effects
    undir_cl = Claim(id="c3", subject="Drug X", relation="changes_biomarker", object="CRP", role="mechanism", link="pathway", chain_role="mechanism")
    assert rules_v4._related_effect_supports_claim(_rel("3001", "increase", design="animal", system="mouse", im="exact"), undir_cl) is False


def test_precision_diagnostic_blocks_underpowered_protocol_target_by_system():
    """`null_inference_supported` must reject coarse/underpowered human clinical pilots even when
    a protocol power statement is present, while allowing coarse (`d_min_80power <= 1.0`) for
    preclinical animal studies and still blocking `underpowered_for_typical` (`d > 1.0`)."""
    from hyparena.card.models import HypothesisCard
    from hyparena.scoring import v3_extra

    def _card(system, n_planned, span):
        return HypothesisCard(
            id="H_PREC",
            hypothesis_type="interventional",
            claim_plain="Drug X improves outcome.",
            pico={
                "population": {"species": system, "label": system},
                "intervention": [{"type": "compound", "label": "Drug X"}],
                "outcome": {"metric": "outcome", "label": "outcome"},
            },
            decisive_experiment={
                "system": system,
                "design": "rct" if system == "human" else "other",
                "control": "placebo",
                "n_planned": n_planned,
                "precision_basis": "80% power to detect target effect.",
                "precision_status": "stated_for_contrast",
                "span": span,
            },
        )

    # 1. Human clinical pilot N=20 (10/arm, d80=1.252 -> underpowered_for_typical) -> rejected
    p_hum_tiny = v3_extra.precision_diagnostic(_card("human", 20, "Two-arm RCT of 20 patients."))
    assert p_hum_tiny["tier"] == "protocol_target"
    assert p_hum_tiny["precision_class"] == "underpowered_for_typical"
    assert p_hum_tiny["null_inference_supported"] is False
    assert p_hum_tiny["typical_effect_underpowered"] is True

    # 2. Human clinical coarse pilot N=40 (20/arm, d80=0.885 -> coarse) -> rejected for human clinical
    p_hum_coarse = v3_extra.precision_diagnostic(_card("human", 40, "Two-arm RCT of 40 patients."))
    assert p_hum_coarse["precision_class"] == "coarse"
    assert p_hum_coarse["null_inference_supported"] is False
    assert p_hum_coarse["typical_effect_underpowered"] is True

    # 3. Human clinical powered RCT N=120 (60/arm, d80=0.511 -> moderate) -> accepted
    p_hum_ok = v3_extra.precision_diagnostic(_card("human", 120, "Two-arm RCT of 120 patients."))
    assert p_hum_ok["precision_class"] == "moderate"
    assert p_hum_ok["null_inference_supported"] is True
    assert p_hum_ok["typical_effect_underpowered"] is False

    # 4. Preclinical mouse N=40 (20/arm, d80=0.885 -> coarse) -> accepted for preclinical
    p_mouse_coarse = v3_extra.precision_diagnostic(_card("mouse", 40, "Two-arm study of 40 aged mice."))
    assert p_mouse_coarse["precision_class"] == "coarse"
    assert p_mouse_coarse["null_inference_supported"] is True
    assert p_mouse_coarse["typical_effect_underpowered"] is False

    # 5. Preclinical mouse N=12 (6/arm, d80=1.617 -> underpowered_for_typical) -> rejected
    p_mouse_tiny = v3_extra.precision_diagnostic(_card("mouse", 12, "Two-arm study of 12 aged mice."))
    assert p_mouse_tiny["precision_class"] == "underpowered_for_typical"
    assert p_mouse_tiny["null_inference_supported"] is False
    assert p_mouse_tiny["typical_effect_underpowered"] is True

    # 6. Living-human direct clinical RCT N=40 with a secondary ex vivo blood assay sentence must NOT switch to preclinical threshold
    c_hum_exvivo_blood = _card(
        "human",
        40,
        "Randomised placebo-controlled trial in 40 older adults (20 per arm), powered to detect 0.1 m/s in gait speed. "
        "Blood samples are analysed ex vivo for inflammatory markers.",
    )
    c_hum_exvivo_blood.decisive_experiment.tested_scope = "direct"
    c_hum_exvivo_blood.decisive_experiment.primary_outcome = "gait speed"
    assert v3_extra.is_human_ex_vivo(c_hum_exvivo_blood, None) is False
    p_blood = v3_extra.precision_diagnostic(c_hum_exvivo_blood, experiment_text=c_hum_exvivo_blood.decisive_experiment.span)
    assert p_blood["precision_class"] == "coarse"
    assert p_blood["null_inference_supported"] is False
    assert p_blood["typical_effect_underpowered"] is True


def test_trial_informativeness_fallback_prior_eliminates_i_unassessed_when_alternatives_proposed():
    """When substantive competing alternatives were proposed (`len(groups) > 0`) yet literature search
    returned 0 direct supporting records (`sum(a) == 0`), `trial_informativeness` evaluates `I_trial`
    using fallback prior `a = 0.25` (`i_basis = 'proposed_prior_fallback'`, `i_unassessed = False`),
    strictly lower than literature-supported competitors and still `unassessed` when zero alternatives exist."""
    from hyparena.alternatives import alternatives_v3
    from hyparena.card.models import ClaimVerification, EvidenceRecord, HypothesisCard, ProposedAlternative
    from hyparena.scoring import rules_v5

    def _alt(aid, subj, obj, on_pos):
        return ProposedAlternative(
            id=aid,
            subject=subj,
            relation="promotes",
            object=obj,
            on_positive=on_pos,
            on_negative="unchanged",
            control_span="matched active comparator",
            loophole="" if on_pos == "eliminated" else "uncontrolled pathway",
            loophole_ruled_out_why="Active comparator isolates primary pathway." if on_pos == "eliminated" else "",
            prediction_hypothesis="Improves gait speed via AMPK",
            prediction_alternative=f"Driven solely by {subj} affecting {obj}",
            discrimination_version="v4",
        )

    base_card = HypothesisCard(
        id="H_FALLBACK",
        hypothesis_type="interventional",
        claim_plain="Drug X improves gait speed via AMPK.",
        pico={
            "population": {"species": "human", "label": "older adults"},
            "intervention": [{"type": "compound", "label": "Drug X"}],
            "outcome": {"metric": "gait speed", "label": "gait speed"},
        },
        decisive_experiment={
            "system": "human",
            "design": "rct",
            "control": "active",
            "n_planned": 120,
            "span": "Double-blind RCT with matched active comparator in 120 older adults.",
        },
        proposed_alternatives=[
            _alt("a1", "nitric oxide signaling", "peripheral vasodilation", "eliminated"),
            _alt("a2", "dopaminergic tone", "central motor arousal", "eliminated"),
        ],
    )

    # 1. Proposed alternatives without literature support -> capped fallback prior evaluates I_trial
    #    monotonically by count (1 < 2 < 3) while staying strictly below even a single weakly supported study (n=16 -> 0.1653)
    ti_fb1 = alternatives_v3.trial_informativeness(
        base_card.model_copy(deep=True, update={"proposed_alternatives": [base_card.proposed_alternatives[0]]}), {}
    )
    ti_fb = alternatives_v3.trial_informativeness(base_card, {})
    three_card = base_card.model_copy(
        deep=True,
        update={"proposed_alternatives": [*base_card.proposed_alternatives, _alt("a3", "mitochondrial uncoupling", "thermogenic reserve", "eliminated")]},
    )
    ti_fb3 = alternatives_v3.trial_informativeness(three_card, {})
    assert ti_fb["status"] == "assessed"
    assert ti_fb["i_basis"] == "proposed_prior_fallback"
    assert ti_fb["n_supported"] == 0 and ti_fb["n_fallback"] == 2
    assert 0.0 < ti_fb1["I_trial"] < ti_fb["I_trial"] < ti_fb3["I_trial"] <= alternatives_v3.I_TRIAL_PROPOSED_FALLBACK_MAX

    # Even with top_k=None and 10 genuinely distinct unsupported alternatives, hard cap <= 0.15 holds
    distinct_pairs = [
        ("insulin sensitivity", "glucose disposal"),
        ("cortisol rhythm", "sleep architecture"),
        ("serotonin uptake", "affective drive"),
        ("vagal tone", "heart rate variability"),
        ("thyroid hormone", "basal metabolism"),
        ("iron availability", "hemoglobin synthesis"),
        ("gut microbiota", "butyrate production"),
        ("adiponectin secretion", "hepatic lipogenesis"),
        ("osteocalcin release", "bone remodeling"),
        ("melatonin signaling", "circadian alignment"),
    ]
    many_alts = [_alt(f"m{i}", s, o, "eliminated") for i, (s, o) in enumerate(distinct_pairs)]
    ti_many = alternatives_v3.trial_informativeness(
        base_card.model_copy(deep=True, update={"proposed_alternatives": many_alts}), {}, top_k=None
    )
    assert ti_many["n_fallback"] == 10
    assert ti_many["I_trial"] == alternatives_v3.I_TRIAL_PROPOSED_FALLBACK_MAX == 0.15

    ev_fb = rules_v5.evaluate(base_card, [], {}, experiment_text=base_card.decisive_experiment.span)
    assert ev_fb.i_unassessed is False
    assert ev_fb.I == ti_fb["I_trial"]

    # 2. Even a SINGLE weakly supported small study (n=16, small effect) strictly beats 3 unsupported alternatives (zero inversion!)
    weak_rec = EvidenceRecord(
        source="PubMed", record_id="PMID:55551", quote="Small trial showed vasodilator effect.", quote_role="finding",
        design="rct", comparison="between_groups", n_total=16, effect="increase", effect_class="small",
        qualifiers_match={"intervention_match": "exact", "species": "yes"},
    )
    ti_weak_lit = alternatives_v3.trial_informativeness(
        three_card, {"a1": ClaimVerification(id="a1", evidence=[weak_rec])}
    )
    assert ti_weak_lit["i_basis"] == "literature_supported"
    assert ti_weak_lit["I_trial"] > ti_fb3["I_trial"]
    assert ti_weak_lit["I_trial"] > alternatives_v3.I_TRIAL_PROPOSED_FALLBACK_MAX

    # 3. Literally zero proposed alternatives -> stays unassessed
    empty_card = base_card.model_copy(deep=True, update={"proposed_alternatives": []})
    ti_empty = alternatives_v3.trial_informativeness(empty_card, {})
    assert ti_empty["status"] == "unassessed" and ti_empty["I_trial"] is None
