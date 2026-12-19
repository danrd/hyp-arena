"""Unit tests for calibration annotation schema, validator, agreement script, and 6-mutation harness.

All fixtures are strictly synthetic (no private hypothesis texts or publisher abstracts).
"""
from __future__ import annotations

import copy
import json
import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from scripts.calibration import annotation_agreement as agree_mod
from scripts.calibration import pilot10_mutations as mut_mod
from scripts.calibration import validate_annotation as val_mod


def _synthetic_case() -> dict:
    return {
        "case_id": "SYN01",
        "as_of": "2026-11-22",
        "claim": "In aged adults, targeted pathway modulation improves walking speed relative to sham stimulation.",
        "rationale": "Prior observational work links declining pathway tone to slower gait, but direct causal specificity remains untested.",
        "experiment": (
            "Randomize 60 older adults to active directional modulation, reversed control modulation, or sham for 12 weeks. "
            "Verify target engagement via evoked potential shift at week 2 before interpreting walking speed at week 12."
        ),
        "candidate_pmids": ["10000001"],
    }


def _synthetic_annotation_v1() -> dict:
    return {
        "case_id": "SYN01",
        "A": {
            "links": [
                {
                    "id": "L1",
                    "roles": ["mechanism", "novel_claim"],
                    "statement": "Targeted directional pathway modulation specifically restores evoked response compared to reversed control.",
                    "system_or_population": "Older adults",
                    "direction": "Increase in evoked response",
                    "conditions": "Active directional modulation vs reversed control and sham",
                    "status": "explicit",
                    "card_quote": {
                        "text": "direct causal specificity remains untested.",
                        "location": "rationale",
                    },
                    "notes": "Core mechanistic claim.",
                },
                {
                    "id": "L2",
                    "roles": ["outcome"],
                    "statement": "Targeted modulation improves walking speed at week 12.",
                    "system_or_population": "Older adults",
                    "direction": "Increase in walking speed",
                    "conditions": "Relative to sham",
                    "status": "explicit",
                    "card_quote": {
                        "text": "targeted pathway modulation improves walking speed relative to sham stimulation.",
                        "location": "claim",
                    },
                    "notes": "Primary outcome claim.",
                },
            ],
            "measured_outcome": "Walking speed at week 12 and evoked potential shift at week 2.",
            "unresolved_transition": "Long-term fall reduction beyond 12 weeks remains untested.",
        },
        "B": {
            "observations": [
                {
                    "pmid": "10000001",
                    "origin": "fixed_candidates",
                    "link_id": "L1",
                    "contrast": "Young vs older observational cohort",
                    "system_or_population": "Healthy adults",
                    "outcome": "Baseline pathway tone",
                    "direction": "Lower tone in older adults",
                    "relation": "related",
                    "why": "Observational age comparison without active interventional modulation.",
                    "comparison_quote": {
                        "text": "Baseline tone was compared between young and older adults.",
                        "location": "PMID 10000001, Abstract",
                    },
                    "result_quote": {
                        "text": "Older adults exhibited lower baseline tone.",
                        "location": "PMID 10000001, Abstract",
                    },
                    "risk_notes": ["Observational confounding; no intervention."],
                }
            ],
            "additional_search_status": "not_needed",
            "queries": [],
            "already_tested_and_remaining": "Age association was observed; causal interventional specificity remains open.",
            "limits": "Abstract only.",
        },
        "C": {
            "alternative": {
                "explanation": "Nonspecific placebo or general stimulation effect independent of direction.",
                "origin": "stated_by_author",
                "basis": "Sham and reversed arms are included to isolate directional specificity.",
                "basis_quote": {
                    "text": "active directional modulation, reversed control modulation, or sham",
                    "location": "experiment",
                },
                "control_quote": {
                    "text": "Randomize 60 older adults to active directional modulation, reversed control modulation, or sham for 12 weeks.",
                    "location": "experiment",
                },
                "prediction_hypothesis": "Active directional modulation outperforms both reversed control and sham.",
                "prediction_alternative": "Active and reversed modulation yield equivalent changes.",
                "remaining_loophole": None,
                "on_positive": "eliminated",
                "on_null": "unchanged",
                "why": "Reversed control isolates directional effect under matched stimulation exposure.",
            },
            "adequacy": {
                "decisive_contrast": "Active directional modulation vs reversed control and sham.",
                "control_or_outcome_quote": {
                    "text": "Randomize 60 older adults to active directional modulation, reversed control modulation, or sham for 12 weeks.",
                    "location": "experiment",
                },
                "measured_outcome": "Walking speed at week 12.",
                "independent_unit": "Participant",
                "n_units_per_contrast": "20 per arm",
                "precision_basis": "Powered for 0.1 m/s minimal clinically important difference.",
                "engagement_check": "Evoked potential shift at week 2.",
                "engagement_quote": {
                    "text": "Verify target engagement via evoked potential shift at week 2",
                    "location": "experiment",
                },
                "positive_interpretation": "Supports directional mechanism for 12-week walking speed.",
                "null_interpretation": "If engagement is verified, rules out large directional effect.",
                "missing": "Blinding details for outcome assessor.",
            },
            "feasibility": {
                "tool_or_class": "Noninvasive directional stimulator",
                "target_system": "Older adults",
                "evidence_status": "adjacent_only",
                "evidence_quote": {
                    "text": "Baseline tone was compared between young and older adults.",
                    "location": "PMID 10000001, Abstract",
                },
                "key_resource_or_dependency": "Calibrated stimulation hardware and 12-week clinic visits.",
                "tradeoff": "Reversed control arm increases sample size by 50%.",
                "notes": "Adjacent feasibility only.",
            },
        },
    }


def _synthetic_v313_case() -> dict:
    return {
        "id": "SYN_V313",
        "card": {
            "id": "SYN_V313",
            "hypothesis_type": "interventional",
            "claim_plain": "Compound NMD670 improves nerve-evoked muscle force in aged adults with transmission blocking.",
            "pico": {
                "population": {"species": "human", "age_or_stage": "aged", "disease_model": None},
                "intervention": [{"label": "NMD670", "type": "compound"}],
                "comparator": {"label": "placebo"},
                "outcome": {"label": "nerve-evoked quadriceps force", "endpoint": "healthspan"},
            },
            "claims": [
                {
                    "id": "c1",
                    "subject": "NMD670",
                    "relation": "inhibits",
                    "object": "ClC-1 channel",
                    "role": "mechanism",
                    "link": "engagement",
                },
                {
                    "id": "c2",
                    "subject": "NMD670",
                    "relation": "improves_healthspan_in",
                    "object": "aged adults",
                    "role": "outcome",
                    "link": "outcome",
                    "primary": True,
                },
            ],
            "decisive_experiment": {
                "system": "human",
                "endpoint": "function",
                "duration_class": "months",
                "design": "rct",
                "control": "active",
                "n_planned": 64,
                "primary_outcome": "quadriceps torque retention",
                "arms": ["NMD670", "placebo"],
                "span": (
                    "Randomize 64 older adults to NMD670 or placebo in a double-blind crossover. "
                    "Include direct muscle stimulation as an active control to isolate neuromuscular transmission."
                ),
            },
            "proposed_alternatives": [
                {
                    "id": "p1",
                    "subject": "NMD670",
                    "relation": "other",
                    "object": "direct muscle contractility rather than synaptic transmission",
                    "on_positive": "eliminated",
                    "on_negative": "unchanged",
                    "control_span": "Include direct muscle stimulation as an active control to isolate neuromuscular transmission.",
                    "prediction_hypothesis": "Improves nerve-evoked force without changing directly evoked force.",
                    "prediction_alternative": "Improves both nerve-evoked and directly evoked force equally.",
                }
            ],
            "ai_role": "none",
        },
        "verifications": {
            "c1": {
                "id": "c1",
                "evidence": [
                    {
                        "source": "PubMed",
                        "record_id": "PMID:11111111",
                        "epistemic_type": "A_text",
                        "lab_or_cohort": "PMID:11111111",
                        "species": "human",
                        "quote": "Partial ClC-1 inhibition restored excitability in human muscle.",
                        "quote_role": "finding",
                        "endpoint": "mechanism",
                        "effect": "decrease",
                        "qualifiers_match": {"intervention_match": "exact", "species_match": "yes", "population_match": "yes"},
                        "design": "rct",
                        "n_total": 40,
                        "comparison": "between_groups",
                        "effect_class": "medium",
                        "outcome_match": "same",
                        "retrieved_at": "2024",
                    }
                ],
                "counterevidence": [],
            },
            "c2": {
                "id": "c2",
                "evidence": [
                    {
                        "source": "PubMed",
                        "record_id": "PMID:22222222",
                        "epistemic_type": "A_text",
                        "lab_or_cohort": "PMID:22222222",
                        "species": "human",
                        "quote": "Treatment improved muscle force in a randomized trial.",
                        "quote_role": "finding",
                        "endpoint": "healthspan",
                        "effect": "increase",
                        "qualifiers_match": {"intervention_match": "exact", "species_match": "yes", "population_match": "yes"},
                        "design": "rct",
                        "n_total": 80,
                        "comparison": "between_groups",
                        "effect_class": "medium",
                        "outcome_match": "same",
                        "retrieved_at": "2024",
                    }
                ],
                "counterevidence": [],
            },
        },
        "alternatives": {
            "p1": {
                "id": "p1",
                "evidence": [
                    {
                        "source": "PubMed",
                        "record_id": "PMID:33333333",
                        "epistemic_type": "A_text",
                        "lab_or_cohort": "PMID:33333333",
                        "species": "human",
                        "quote": "Chloride conductance shifts can alter direct fiber excitability.",
                        "quote_role": "finding",
                        "endpoint": "mechanism",
                        "effect": "increase",
                        "qualifiers_match": {"intervention_match": "exact", "species_match": "yes", "population_match": "yes"},
                        "design": "observational",
                        "n_total": 50,
                        "comparison": "between_groups",
                        "effect_class": "medium",
                        "outcome_match": "same",
                        "retrieved_at": "2023",
                    }
                ],
                "counterevidence": [],
            }
        },
    }


def test_schema_file_loads_and_defines_core_blocks():
    schema = json.loads(val_mod.SCHEMA_PATH.read_text(encoding="utf-8"))
    assert schema["$schema"].startswith("https://json-schema.org/")
    defs = schema["$defs"]
    for key in ("annotation_record", "link_item", "observation_item", "null_outcome_item", "readiness_component"):
        assert key in defs


def test_validator_accepts_valid_v1_and_v11_records():
    cases_by_id = {"SYN01": _synthetic_case()}
    rec_v1 = _synthetic_annotation_v1()
    rep = val_mod.validate_record(rec_v1, cases_by_id=cases_by_id)
    assert rep.errors == []
    assert rep.warnings == []
    assert rep.card_quotes_checked == 6
    assert rep.card_quotes_matched == 6

    rec_v11 = copy.deepcopy(rec_v1)
    rec_v11["schema_version"] = "1.1"
    rec_v11["A"]["links"][0]["human_genetic_anchor"] = {
        "status": "suggestive_human_genetics",
        "pleiotropy_risk": "low",
        "source": "GWAS catalog",
        "notes": "Aligned direction.",
    }
    rec_v11["B"]["observations"][0]["study_mode"] = "exploratory"
    rec_v11["B"]["observations"][0]["worst_domain_risk"] = "high"
    rec_v11["C"]["alternative"]["contrast_id"] = "active_vs_reversed"
    rec_v11["C"]["alternative"]["null_outcomes"] = [
        {
            "contrast_id": "active_vs_reversed",
            "null_definition": "Active equals reversed while both beat sham",
            "on_null": "unchanged",
            "why": "Compatible with nonspecific stimulation.",
        }
    ]
    rec_v11["C"]["adequacy"]["endpoint_best_class"] = "direct_clinical"
    rec_v11["C"]["adequacy"]["tested_scope"] = "direct"
    rec_v11["C"]["adequacy"]["external_validity_flags"] = ["single_sex"]
    rec_v11["C"]["feasibility"]["resource_tier"] = "4_clinical_in_vivo"
    rec_v11["C"]["feasibility"]["safety_flags"] = ["on_target_pleiotropy"]
    rec_v11["C"]["feasibility"]["component_checks"] = [
        {
            "component": "stimulator",
            "target_system": "older adults",
            "evidence_status": "adjacent_only",
        }
    ]
    rep11 = val_mod.validate_record(rec_v11, cases_by_id=cases_by_id)
    assert rep11.errors == []


def test_validator_catches_spliced_ellipsis_and_ungrounded_elimination():
    cases_by_id = {"SYN01": _synthetic_case()}
    bad = _synthetic_annotation_v1()
    bad["A"]["links"][0]["card_quote"]["text"] = "Prior observational work... causal specificity remains untested."
    bad["C"]["alternative"]["control_quote"] = {"text": None, "location": None}
    rep = val_mod.validate_record(bad, cases_by_id=cases_by_id)
    codes = {i.code for i in rep.errors}
    assert "spliced_quote_ellipsis" in codes
    assert "ungrounded_discrimination" in codes


def test_validator_warns_on_eliminated_with_loophole_and_null_without_precision():
    cases_by_id = {"SYN01": _synthetic_case()}
    warn_rec = _synthetic_annotation_v1()
    warn_rec["C"]["alternative"]["remaining_loophole"] = "Electrode polarity may alter local pH."
    warn_rec["C"]["alternative"]["on_null"] = "weakened"
    warn_rec["C"]["adequacy"]["precision_basis"] = None
    rep = val_mod.validate_record(warn_rec, cases_by_id=cases_by_id)
    assert rep.errors == []
    wcodes = {i.code for i in rep.warnings}
    assert "eliminated_with_loophole" in wcodes
    assert "null_credit_without_precision" in wcodes


def test_agreement_metrics_and_kappa():
    assert agree_mod.cohens_kappa([("a", "a"), ("b", "b")]) == 1.0
    assert agree_mod.cohens_kappa([("a", "a"), ("a", "a")]) is None  # zero variance

    r1 = _synthetic_annotation_v1()
    r2 = copy.deepcopy(r1)
    r2["C"]["alternative"]["on_null"] = "weakened"
    r2["B"]["additional_search_status"] = "unavailable"
    r2["B"]["observations"][0]["relation"] = "insufficient"

    res = agree_mod.compute_agreement({"SYN01": r1}, {"SYN01": r2})
    assert res["shared_cases"] == ["SYN01"]
    assert res["lit_access_mismatch_cases"] == ["SYN01"]
    by_field = {m["field"]: m for m in res["metrics"]}
    assert by_field["C.alternative.on_positive"]["agreement_rate"] == 1.0
    assert by_field["C.alternative.on_null"]["agreement_rate"] == 0.0
    md = agree_mod.format_markdown(res)
    assert "Inter-Annotator Agreement Report" in md
    assert "SYN01" in md


def test_pilot_six_mutations_on_synthetic_v313_case():
    suite = mut_mod.run_suite([_synthetic_v313_case()])
    assert suite["n_cases"] == 1
    case_res = suite["cases"][0]
    m = case_res["mutations"]
    assert m["M1_brand_strip"]["passed"] is True
    assert m["M2_background_inflation"]["passed"] is True
    # Confirm M2b catches required-slot inflation sensitivity when background links leak into required slots
    assert m["M2_background_inflation"]["delta_required_leak"] is not None
    assert m["M3_remove_control"]["passed"] is True
    assert m["M3_remove_control"]["delta_I"] < 0
    assert m["M4_downgrade_comparator"]["passed"] is True
    assert m["M5_pilot_vs_confirmatory"]["passed"] is True
    assert m["M6_direct_vs_adjacent_contradiction"]["passed"] is True
    md = mut_mod.format_markdown(suite)
    assert "SYN_V313" in md


def test_diagnostic_search_verifier_alternatives_threats_and_scoring():
    from hyparena.alternatives import alternatives_v3, threats
    from hyparena.card.models import Claim, ClaimVerification, EvidenceRecord, HypothesisCard
    from hyparena.reading import verifier
    from hyparena.scoring import rules_v32, v3_extra
    from hyparena.search import search

    case = _synthetic_v313_case()
    case["card"]["claims"][0]["chain_roles"] = ["mechanism", "novel_contribution"]
    case["card"]["claims"][0]["mechanism_facets"] = {"class": "ClC-1 chloride channel inhibitor", "target": "ClC-1"}
    case["card"]["claims"].append(
        {
            "id": "c_bg",
            "subject": "established background factor",
            "relation": "activates",
            "object": "baseline excitability",
            "role": "premise",
            "link": "step",
            "chain_role": "background",
        }
    )
    case["card"]["claims"].append(
        {
            "id": "c_imp",
            "subject": "acute torque gain",
            "relation": "translates_to",
            "object": "reduced fall risk",
            "role": "translation",
            "link": "step",
            "chain_role": "outcome",
            "is_implicit": True,
        }
    )
    case["card"]["decisive_experiment"]["experimental_unit"] = "participant"
    case["card"]["decisive_experiment"]["n_per_contrast"] = "64 crossover pairs"
    case["card"]["decisive_experiment"]["precision_basis"] = "80% power for 15% torque retention"
    case["card"]["decisive_experiment"]["target_engagement_span"] = "direct muscle stimulation"
    case["card"]["decisive_experiment"]["tested_scope"] = "direct"
    case["card"]["decisive_experiment"]["endpoint_best_class"] = "direct_clinical"
    case["card"]["decisive_experiment"]["safety_flags"] = ["on_target_pleiotropy"]

    card = HypothesisCard.model_validate(case["card"])

    # 1. Two-stage search keeps CAP budget and logs stage provenance
    log: list[dict] = []
    fake_hits = {0: ["101", "102"], 1: ["102", "103"], 2: ["201", "202"], 3: ["203"]}
    call_idx = {"i": 0}

    def _fake_search(q, retmax, as_of):
        idx = call_idx["i"]
        call_idx["i"] += 1
        return fake_hits.get(idx, [])[:retmax]

    pmids, prov = search.retrieve_two_stage(card.claims[0], card, as_of="2026-11-22", retmax=4, log=log, search_fn=_fake_search)
    assert len(pmids) == 4
    assert set(prov.values()) <= {"stage_1_mechanism", "stage_2_contribution"}
    assert log[-1]["kind"] == "search_two_stage"
    assert "ClC-1 chloride channel inhibitor" in " ".join(log[-1]["stage_1_queries"])

    # 2. Verifier guardrail downgrades mismatched direct_contradiction -> related
    mismatch_rec = EvidenceRecord(
        source="PubMed",
        record_id="PMID:55555555",
        species="mouse",
        qualifiers_match={"species_match": "no"},
        actual_contrast="knockout vs wild-type mouse",
        relation_to_claim="direct_contradiction",
    )
    guarded = verifier.enforce_relation_to_claim(mismatch_rec, card.claims[1])
    assert guarded.relation_to_claim == "related"
    assert "species_mismatch" in guarded.notes

    matched_rec = EvidenceRecord(
        source="PubMed",
        record_id="PMID:66666666",
        species="human",
        qualifiers_match={"species_match": "yes", "intervention_match": "exact"},
        outcome_match="same",
        actual_contrast="drug vs placebo in older adults with blocking",
        relation_to_claim="direct_contradiction",
    )
    assert verifier.enforce_relation_to_claim(matched_rec, card.claims[1]).relation_to_claim == "direct_contradiction"

    # 3. Alternatives: screen contradicting PMIDs & require target_engagement_span for on_negative
    ver_c1 = ClaimVerification(id="c1", evidence=[], counterevidence=[matched_rec])
    screen = alternatives_v3.screen_contradicting_pmids({"support_pmids": ["66666666"]}, [ver_c1])
    assert screen["should_route_to_counterevidence"] is True
    assert screen["contradicting_pmids"] == ["66666666"]

    raw_alt = {
        "alt_kind": "negative_barrier",
        "control_span": "Include direct muscle stimulation as an active control to isolate neuromuscular transmission.",
        "loophole": "",
        "on_positive": "unchanged",
        "on_negative": "weakened",
    }
    no_eng = alternatives_v3.ground_discrimination(
        raw_alt, card.decisive_experiment.span, target_engagement_span="", require_engagement_for_negative=True
    )
    assert no_eng["on_negative"] == "unchanged"
    with_eng = alternatives_v3.ground_discrimination(
        raw_alt,
        card.decisive_experiment.span,
        target_engagement_span="direct muscle stimulation",
        require_engagement_for_negative=True,
    )
    assert with_eng["on_negative"] == "weakened"

    # 4. Threats: RoB-2 worst_domain_risk and preclinical diagnostic parser
    assert threats.worst_domain_risk({"a": "eliminated", "b": "eliminated"}) == "low"
    assert threats.worst_domain_risk({"a": "eliminated", "b": "weakened"}) == "some_concerns"
    assert threats.worst_domain_risk({"a": "weakened", "b": "weakened"}) == "high"
    assert threats.worst_domain_risk({"a": "eliminated", "b": "unchanged"}) == "high"

    mouse_card = copy.deepcopy(card)
    mouse_card.decisive_experiment.system = "mouse"
    mouse_card.decisive_experiment.span = "Randomize aged mice balanced by sex to AAV or matched reporter vector; blinded histology."
    base_chk = threats.checklist(mouse_card)
    diag_chk = threats.checklist_diagnostic(mouse_card, parse_preclinical=True)
    assert base_chk["share"] == 0.0  # legacy v3.13 untouched
    assert diag_chk["experimental_preclinical_parser"] is True
    assert diag_chk["share"] > 0.0
    assert diag_chk["worst_domain_risk"] == "high"

    # 5. Scoring diagnostics: background gate, empty novel slot = searched_empty/unchecked, resource_tier split
    ver_empty_novel = ClaimVerification(id="c1", evidence=[], counterevidence=[], search_state="searched_empty")
    ver_out = ClaimVerification.model_validate(case["verifications"]["c2"])
    diag = rules_v32.diagnostic_chain_summary(card, [ver_empty_novel, ver_out])
    assert diag["novel_contribution"]["status"] == "searched_empty"
    assert diag["novel_contribution"]["min_S"] is None
    assert diag["background_gate"]["gate_ok"] is True
    assert "c_imp" in diag["implicit_transitions"]

    fdiag = v3_extra.feasibility_diagnostic(card, offline_readiness=(0.5, "clinical"))
    assert fdiag["resource_tier"] == "4_clinical_in_vivo"
    assert fdiag["execution_readiness"]["readiness_score"] == 0.5
    assert fdiag["execution_readiness"]["precision_basis_present"] is True
    assert fdiag["safety_flags"] == ["on_target_pleiotropy"]

    explant_card = copy.deepcopy(card)
    explant_card.decisive_experiment.span = "Randomize discarded older-donor skin explants ex vivo."
    assert v3_extra.resource_tier(explant_card) == "3_human_ex_vivo_or_pilot"


def test_validator_prefixed_locations_component_quotes_and_precision_prose():
    cases_by_id = {"SYN01": _synthetic_case()}
    rec = _synthetic_annotation_v1()
    rec["A"]["links"][0]["card_quote"]["location"] = "SYN01.rationale"
    rec["C"]["adequacy"]["precision_basis"] = "Не указано (расчёт мощности и минимально значимый эффект отсутствуют)."
    rec["C"]["feasibility"]["component_checks"] = [
        {
            "component": "evoked potential check",
            "target_system": "older adults",
            "evidence_status": "confirmed_in_context",
            "evidence_quote": {
                "text": "Verify target engagement via evoked potential shift at week 2",
                "location": "SYN01.experiment",
            },
        }
    ]
    rep = val_mod.validate_record(rec, cases_by_id=cases_by_id)
    assert rep.errors == []
    assert rep.card_quotes_checked == 7
    assert rep.card_quotes_matched == 7
    wcodes = {i.code for i in rep.warnings}
    assert "negative_text_in_precision_basis" in wcodes


def test_strict_candidate_mutations_and_v19_contrast_extractor():
    from hyparena.card import normalizer

    p19 = REPO_ROOT / "hyparena" / "prompts" / "normalize_card" / "v19.j2"
    assert p19.exists()

    # 1. Strict candidate mode enforces M1 query invariance, M2 guarded background gate, and M4 strict drop
    suite = mut_mod.run_suite([_synthetic_v313_case()], strict_candidate=True)
    m = suite["cases"][0]["mutations"]
    assert m["M1_brand_strip"]["stage1_canonical_query_preserved"] is True
    assert m["M1_brand_strip"]["passed"] is True
    assert m["M2_background_inflation"]["delta_guarded_background"] <= 0.0
    assert m["M2_background_inflation"]["passed"] is True
    assert m["M4_downgrade_comparator"]["had_grounded_discriminating_control"] is True
    assert m["M4_downgrade_comparator"]["passed"] is True

    # 2. Deterministic v19 contrast extractor handles bullet blocks, bare compare expansion, and Prediction: tail stripping
    bullet_text = (
        "Experiment: Apply equal stimulation across tissues:\n"
        "- one contiguous patch;\n"
        "- multiple dispersed patches.\n"
        "Prediction: Only the contiguous patch will sustain hyperpolarization compared to dispersed patches."
    )
    extracted_bullets = normalizer.extract_decisive_contrast_v19(bullet_text)
    assert "- one contiguous patch;" in extracted_bullets
    assert "- multiple dispersed patches." in extracted_bullets
    assert "Prediction:" not in extracted_bullets

    step_text = (
        "4. Wash out initial matrix.\n"
        "5. In one branch suppress endogenous TGFB1 synthesis in intermediate cells. Compare new matrix deposition and viability.\n"
        "Prediction: Suppressing TGFB1 will abolish propagation."
    )
    extracted_step = normalizer.extract_decisive_contrast_v19(step_text)
    assert "In one branch suppress endogenous TGFB1" in extracted_step
    assert "Compare new matrix deposition" in extracted_step

    # 3. derive_chain_roles_v19 prevents background claims from keeping required_for_balance=True
    from hyparena.card.models import HypothesisCard

    card = HypothesisCard.model_validate(_synthetic_v313_case()["card"])
    card.claims[0].part = "premise"
    card.claims[0].stated_as = "known"
    card.claims[0].required_for_balance = True
    normalizer.derive_chain_roles_v19(card)
    assert card.claims[0].chain_roles == ["background"]
    assert card.claims[0].required_for_balance is False
    assert "novel_contribution" in card.claims[1].chain_roles


def test_verify_claim_v23_template_and_ab_packet_scorer():
    import jinja2
    from scripts.calibration import score_ab_packets as sab

    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(REPO_ROOT / "hyparena" / "prompts")),
        undefined=jinja2.StrictUndefined,
    )
    tmpl = env.get_template("verify_claim/v23.j2")
    from hyparena.card.models import Claim

    rendered = tmpl.render(
        claim_plain="Test claim.",
        population="older adults",
        intervention="compound X",
        comparator="placebo",
        claim=Claim(id="c1", subject="compound X", relation="improves_healthspan_in", object="human", role="outcome"),
        qualifiers="species: human",
        outcome_label="walking speed",
        alternative=False,
        competitor=False,
        contrast="",
        negated=False,
        endpoint="healthspan",
        human_healthspan=True,
        abstracts=[{"pmid": "10000001", "year": "2024", "review": False, "title": "Trial", "abstract": "Randomized trial."}],
        history_text="",
    )
    assert "relation_to_claim" in rendered
    assert "actual_contrast" in rendered

    # Test normalize scorer on synthetic reply + synthetic dev60 reference
    syn_case = _synthetic_case()
    syn_ref = _synthetic_annotation_v1()
    reply_card = _synthetic_v313_case()["card"]
    reply_card["claims"][0]["source_span"] = "direct causal specificity remains untested."
    reply_card["claims"][0]["chain_roles"] = ["mechanism", "novel_contribution"]
    reply_card["claims"][1]["source_span"] = "targeted pathway modulation improves walking speed relative to sham stimulation."
    reply_card["claims"][1]["chain_roles"] = ["outcome"]
    reply_card["decisive_experiment"]["decisive_contrast_span"] = (
        "Randomize 60 older adults to active directional modulation, reversed control modulation, or sham for 12 weeks."
    )
    norm_score = sab.score_normalize_replies(
        [{"case_id": "SYN01", "card": reply_card}],
        [syn_ref],
        {"SYN01": syn_case},
        {"rows": [{"case_id": "SYN01", "contrast": {"reference_eligible": True, "reference": reply_card["decisive_experiment"]["decisive_contrast_span"]}}]},
    )
    assert norm_score["n_evaluated_cards"] == 1
    assert norm_score["role_overlap"]["novel_claim"]["role_overlap"] == 1
    assert norm_score["decisive_contrast"]["v19_overlap"] == 1

    # Test reader scorer including enforce_relation_to_claim downgrade on mismatched species
    key = {
        "Q01": {"item_id": "Q01", "subset": "anchor_support", "pmid": "111", "expected_relation": "direct_support", "claim_role": "outcome"},
        "Q02": {"item_id": "Q02", "subset": "anchor_trap", "pmid": "222", "expected_relation": "related", "claim_role": "outcome"},
    }
    reader_replies = [
        {
            "item_id": "Q01",
            "actual_contrast": "X vs placebo",
            "actual_system": "older adults",
            "actual_outcome": "walking speed",
            "species": "human",
            "qualifiers_match": {"species_match": "yes", "intervention_match": "exact"},
            "outcome_match": "same",
            "relation_to_claim": "direct_support",
        },
        {
            "item_id": "Q02",
            "actual_contrast": "X vs vehicle in mice",
            "actual_system": "aged mice",
            "actual_outcome": "grip strength",
            "species": "mouse",
            "qualifiers_match": {"species_match": "no", "intervention_match": "exact"},
            "outcome_match": "same",
            "relation_to_claim": "direct_contradiction",  # model mistake caught by enforce_relation_to_claim!
        },
    ]
    r_score = sab.score_reader_replies(reader_replies, key)
    assert r_score["raw_model"]["overall_accuracy"] == 0.5
    assert r_score["post_enforce_guard"]["overall_accuracy"] == 1.0


def test_method_v4_block_c_templates_grounding_and_scorer():
    import jinja2
    from hyparena.alternatives import alternatives_v3
    from hyparena.reading import implementation as impl_mod
    from scripts.calibration import score_ab_packets as sab

    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(str(REPO_ROOT / "hyparena" / "prompts")),
        undefined=jinja2.StrictUndefined,
    )
    alt_t = env.get_template("propose_alternatives/v4.j2")
    impl_t = env.get_template("implementation_readiness/v2.j2")
    assert "conditional_on_negative" in alt_t.render(
        as_of="2026-11-25",
        claim_plain="c",
        chain=[],
        experiment="e",
        registry_text="r",
        abstracts=[],
        relations="other",
        history_text="",
    )
    assert "component_checks" in impl_t.render(
        claim="c", interventions="i", system="human", exp_summary="s", exp_text="t", abstracts_block="a"
    )

    exp_text = (
        "Randomize 60 older adults to active directional modulation, reversed control modulation, or sham for 12 weeks. "
        "Verify target engagement via evoked potential shift at week 2 before interpreting walking speed at week 12."
    )
    # 1. Loophole caps eliminated -> weakened; missing precision caps unconditional on_negative -> unchanged while preserving conditional
    g = alternatives_v3.ground_discrimination_v4(
        {
            "alt_kind": "positive_confounder",
            "control_span": "Randomize 60 older adults to active directional modulation, reversed control modulation, or sham",
            "target_engagement_span": "Verify target engagement via evoked potential shift at week 2",
            "prediction_hypothesis": "Active > reversed",
            "prediction_alternative": "Active == reversed > sham",
            "loophole": "Electrode asymmetry could still differ.",
            "loophole_ruled_out_why": "",
            "on_positive": "eliminated",
            "on_negative": "weakened",
        },
        exp_text,
        precision_status="missing",
    )
    assert g["on_positive"] == "weakened"
    assert g["on_negative"] == "unchanged"
    assert g["conditional_on_negative"] == "weakened"

    # 1b. Unblinded passive-control case (no bias-eliminating control_span, so on_positive='unchanged',
    #     but grounded engagement preserves conditional_on_negative while keeping unconditional on_negative='unchanged')
    g_unblinded = alternatives_v3.ground_discrimination_v4(
        {
            "alt_kind": "positive_confounder",
            "control_span": "",
            "target_engagement_span": "Verify target engagement via evoked potential shift at week 2",
            "prediction_hypothesis": "Active > usual care",
            "prediction_alternative": "Unblinded attention also yields Active > usual care",
            "loophole": "No sham or blinded assessor.",
            "on_positive": "unchanged",
            "on_negative": "unchanged",
            "conditional_on_negative": "weakened",
        },
        exp_text,
        precision_status="missing",
    )
    assert g_unblinded["on_positive"] == "unchanged"
    assert g_unblinded["on_negative"] == "unchanged"
    assert g_unblinded["conditional_on_negative"] == "weakened"

    # 2. Component readiness downgrades unverified quote and computes weak-link min_readiness_score
    abs_map = {"10000001": {"title": "Prior study", "abstract": "Baseline tone was compared between young and older adults."}}
    comp_val = impl_mod.validate_components_v4(
        {
            "resource_tier": "4_clinical_in_vivo",
            "overall_evidence_status": "adjacent_only",
            "evidence_pmid": "10000001",
            "evidence_quote": "Baseline tone was compared between young and older adults.",
            "component_checks": [
                {
                    "component": "intervention_delivery",
                    "target_system": "older adults",
                    "evidence_status": "adjacent_only",
                    "evidence_pmid": "10000001",
                    "evidence_quote": "Baseline tone was compared between young and older adults.",
                },
                {
                    "component": "critical_measurement_or_engagement",
                    "target_system": "older adults",
                    "evidence_status": "confirmed_in_context",
                    "evidence_pmid": "10000001",
                    "evidence_quote": "Fabricated quote absent from abstract.",
                },
            ],
        },
        abs_map,
        experiment_text=exp_text,
    )
    assert comp_val["component_checks"][0]["evidence_status"] == "adjacent_only"
    assert comp_val["component_checks"][1]["evidence_status"] == "insufficient"
    assert comp_val["min_readiness_score"] == 0.0

    # 3. End-to-end Block-C scorer on synthetic case
    syn_case = _synthetic_case()
    syn_ref = _synthetic_annotation_v1()
    syn_ref["C"]["alternative"]["on_positive"] = "weakened"
    syn_ref["C"]["feasibility"]["resource_tier"] = "4_clinical_in_vivo"
    bc_res = sab.score_block_c_replies(
        [
            {
                "case_id": "SYN01",
                "precision_status": "stated_for_contrast",
                "alternatives": [
                    {
                        "alt_kind": "positive_confounder",
                        "control_span": "Randomize 60 older adults to active directional modulation, reversed control modulation, or sham",
                        "target_engagement_span": "Verify target engagement via evoked potential shift at week 2",
                        "prediction_hypothesis": "Active > reversed",
                        "prediction_alternative": "Active == reversed",
                        "loophole": "Minor electrode asymmetry.",
                        "on_positive": "weakened",
                        "on_negative": "unchanged",
                    }
                ],
                "readiness": {
                    "resource_tier": "4_clinical_in_vivo",
                    "overall_evidence_status": "adjacent_only",
                    "evidence_pmid": "10000001",
                    "evidence_quote": "Baseline tone was compared between young and older adults.",
                    "component_checks": [],
                },
            }
        ],
        [syn_ref],
        {"SYN01": syn_case},
        abs_map,
    )
    assert bc_res["n_evaluated"] == 1
    assert bc_res["on_positive_agreement"]["rate"] == 1.0
    assert bc_res["resource_tier_agreement"]["rate"] == 1.0
    assert bc_res["overall_evidence_status_agreement"]["rate"] == 1.0


def test_rules_v4_end_to_end_and_config():
    import yaml
    from hyparena import METHOD_V4_VERSION, METHOD_VERSION
    from hyparena.card.models import ClaimVerification, EvidenceRecord, HypothesisCard
    from hyparena.scoring import rules_v4

    assert METHOD_VERSION == "v3.13"
    assert METHOD_V4_VERSION == "v4.4"
    cfg_v4 = yaml.safe_load((REPO_ROOT / "configs" / "runs" / "v4-flash.yaml").read_text(encoding="utf-8"))
    assert cfg_v4["method"] == "v4"
    assert cfg_v4["normalize_version"] == "v19"
    assert cfg_v4["verify_version"] == "v23"
    assert cfg_v4["propose_alternatives_version"] == "v4"
    assert cfg_v4["implementation_version"] == "v2"

    case = _synthetic_v313_case()
    case["card"]["claims"][0]["chain_roles"] = ["mechanism", "novel_contribution"]
    case["card"]["claims"][1]["chain_roles"] = ["outcome"]
    case["card"]["decisive_experiment"]["precision_status"] = "missing"
    case["card"]["proposed_alternatives"][0]["discrimination_version"] = "v4"
    case["card"]["proposed_alternatives"][0]["loophole"] = "Residual fiber excitability shift."
    case["card"]["proposed_alternatives"][0]["support_pmids"] = ["33333333"]

    card = HypothesisCard.model_validate(case["card"])
    cvs = [ClaimVerification.model_validate(v) for v in case["verifications"].values()]
    alt_vers = {k: ClaimVerification.model_validate(v) for k, v in case["alternatives"].items()}

    # 1. Baseline v4 evaluation: loophole caps on_positive eliminated -> weakened, missing precision keeps on_negative unchanged
    r_base = rules_v4.evaluate(
        card,
        cvs,
        alt_vers,
        implementation={
            "resource_tier": "4_clinical_in_vivo",
            "overall_evidence_status": "adjacent_only",
            "min_readiness_score": 0.5,
            "component_checks": [{"component": "system_or_population_fit", "evidence_status": "adjacent_only"}],
        },
        experiment_text=card.decisive_experiment.span,
    )
    assert r_base.method_version == "v4.4"
    assert r_base.gate == "pass"
    assert r_base.resource_tier == "4_clinical_in_vivo"
    assert r_base.execution_readiness["readiness_score"] == 0.5

    # 2. M2 invariance: adding supported background claims never raises chain_state
    card_bg = HypothesisCard.model_validate(
        {
            **card.model_dump(),
            "claims": [
                *card.model_dump()["claims"],
                {
                    "id": "c_bg1",
                    "subject": "aging",
                    "relation": "promotes",
                    "object": "transmission blocking",
                    "role": "premise",
                    "link": "pathway",
                    "chain_roles": ["background"],
                },
            ],
        }
    )
    cv_bg = ClaimVerification.model_validate({**case["verifications"]["c1"], "id": "c_bg1"})
    r_bg = rules_v4.evaluate(card_bg, [*cvs, cv_bg], alt_vers, experiment_text=card.decisive_experiment.span)
    assert r_bg.chain_state <= r_base.chain_state

    # 3. Refuted background filters gate ('refuted_background')
    cv_bg_refuted = ClaimVerification(
        id="c_bg1",
        evidence=[],
        counterevidence=[
            EvidenceRecord(
                source="PubMed",
                record_id="PMID:99999999",
                epistemic_type="A_text",
                lab_or_cohort="PMID:99999999",
                species="human",
                quote="Refuted background claim.",
                quote_role="finding",
                endpoint="mechanism",
                effect="no_effect",
                qualifiers_match={"intervention_match": "exact", "species_match": "yes", "population_match": "yes"},
                design="rct",
                n_total=300,
                comparison="between_groups",
                effect_class="none",
                outcome_match="same",
                actual_contrast="active vs placebo",
                relation_to_claim="direct_contradiction",
                retrieved_at="2024",
            )
        ],
    )
    r_refuted = rules_v4.evaluate(card_bg, [*cvs, cv_bg_refuted], alt_vers, experiment_text=card.decisive_experiment.span)
    assert r_refuted.gate == "filtered"
    assert r_refuted.gate_reason == "refuted_background"

    # 4. M6 guard: mismatched species direct_contradiction is downgraded to 'related' and ignored in counterevidence
    cv_mismatched_contra = copy.deepcopy(cvs[1])
    cv_mismatched_contra.counterevidence.append(
        EvidenceRecord(
            source="PubMed",
            record_id="PMID:88888888",
            epistemic_type="A_text",
            lab_or_cohort="PMID:88888888",
            species="mouse",
            quote="Mouse study had no effect.",
            quote_role="finding",
            endpoint="healthspan",
            effect="no_effect",
            qualifiers_match={"intervention_match": "exact", "species_match": "no"},
            design="animal",
            n_total=100,
            comparison="between_groups",
            effect_class="none",
            outcome_match="same",
            actual_contrast="mouse active vs vehicle",
            relation_to_claim="direct_contradiction",
            retrieved_at="2024",
        )
    )
    r_m6 = rules_v4.evaluate(card, [cvs[0], cv_mismatched_contra], alt_vers, experiment_text=card.decisive_experiment.span)
    assert r_m6.chain_state == r_base.chain_state

    # 5. Contradicting alternative PMID is routed out of I when it directly contradicts a required link
    cv_c1_contra = copy.deepcopy(cvs[0])
    cv_c1_contra.counterevidence.append(
        EvidenceRecord(
            source="PubMed",
            record_id="PMID:33333333",
            epistemic_type="A_text",
            lab_or_cohort="PMID:33333333",
            species="human",
            quote="No ClC-1 target engagement.",
            quote_role="finding",
            endpoint="mechanism",
            effect="no_effect",
            qualifiers_match={"intervention_match": "exact", "species_match": "yes"},
            design="rct",
            n_total=80,
            comparison="between_groups",
            effect_class="none",
            outcome_match="same",
            actual_contrast="NMD670 vs placebo",
            relation_to_claim="direct_contradiction",
            retrieved_at="2024",
        )
    )
    r_routed = rules_v4.evaluate(card, [cv_c1_contra, cvs[1]], alt_vers, experiment_text=card.decisive_experiment.span)
    assert r_routed.routed_contradicting_alt_pmids == {"p1": ["33333333"]}
    assert r_routed.I < r_base.I


def test_block_a_v40_fixes():
    from hyparena.card.models import ClaimVerification, HypothesisCard
    from hyparena.card.normalizer import strip_inline_citations
    from hyparena.novelty.novelty_v34 import novelty
    from hyparena.reading.implementation import validate_components_v4
    from hyparena.reports.diversity import pool_clusters
    from hyparena.scoring import rules_v32, rules_v4, v3_extra

    # 1. strip_inline_citations removes PubMed/PMC markdown links, bare URLs, and (PMID: ...) tags cleanly
    dirty = (
        "Restoring field coherence rescues closure. ([pubmed.ncbi.nlm.nih.gov](https://pubmed.ncbi.nlm.nih.gov/22092802/)) "
        "Prior work (PMID: 39641271, PMCID: PMC5299620) and https://europepmc.org/articles/PMC8092380/ concur."
    )
    cleaned = strip_inline_citations(dirty)
    assert "http" not in cleaned and "pubmed" not in cleaned and "PMID" not in cleaned
    assert "Restoring field coherence rescues closure." in cleaned

    # 2. Ex vivo human donor organ is classified as 3_human_ex_vivo_or_pilot even when design=='rct',
    #    and endpoint_for_experiment caps its clinical endpoint at 'biomarker'
    case = _synthetic_v313_case()
    case["card"]["decisive_experiment"]["system"] = "human"
    case["card"]["decisive_experiment"]["design"] = "rct"
    case["card"]["decisive_experiment"]["n_planned"] = 40
    case["card"]["decisive_experiment"]["span"] = "Randomize 40 perfused human atrial preparations with reproducible re-entry."
    ex_card = HypothesisCard.model_validate(case["card"])
    assert v3_extra.is_human_ex_vivo(ex_card) is True
    assert v3_extra.resource_tier(ex_card) == "3_human_ex_vivo_or_pilot"
    assert v3_extra.endpoint_for_experiment("function", "human", card=ex_card) == "biomarker"

    # 3. Scarce human donor organ sample-size check (>3x cited n -> insufficient, min_readiness_score=0.0)
    abs_map = {
        "26059724": {
            "title": "Atrial optical mapping",
            "abstract": "Coronary-perfused human right atria from explanted diseased hearts (n = 8, 43-72 years old) were optically mapped.",
        }
    }
    raw_impl = {
        "resource_tier": "3_human_ex_vivo_or_pilot",
        "overall_evidence_status": "adjacent_only",
        "component_checks": [
            {
                "component": "population_or_model",
                "target_system": "40 perfused human atrial preparations with reproducible re-entry",
                "evidence_status": "adjacent_only",
                "evidence_pmid": "26059724",
                "evidence_quote": "Coronary-perfused human right atria from explanted diseased hearts (n = 8, 43-72 years old) were optically mapped",
            }
        ],
    }
    checked_40 = validate_components_v4(raw_impl, abs_map, n_planned=40)
    assert checked_40["min_readiness_score"] == 0.0
    assert checked_40["overall_evidence_status"] == "insufficient"
    assert checked_40["component_checks"][0]["scale_exceeded"] is True

    checked_16 = validate_components_v4(raw_impl, abs_map, n_planned=16)
    assert checked_16["min_readiness_score"] == 0.5
    assert checked_16["component_checks"][0]["scale_exceeded"] is False

    # 4. Supported background claim prevents false N=None collapse when novel links are searched_empty
    bg_case = _synthetic_v313_case()
    bg_case["card"]["claims"] = [
        {
            "id": "c0",
            "subject": "aging",
            "relation": "decreases_expression",
            "object": "Kir6.2 activity",
            "role": "premise",
            "link": "pathway",
            "chain_roles": ["background"],
        },
        {
            "id": "c1",
            "subject": "pulsatile diazoxide",
            "relation": "activates",
            "object": "granule pool recovery",
            "role": "mechanism",
            "link": "pathway",
            "chain_roles": ["mechanism", "novel_contribution"],
        },
        {
            "id": "c2",
            "subject": "pulsatile diazoxide",
            "relation": "improves_healthspan_in",
            "object": "older diabetic islets",
            "role": "outcome",
            "link": "outcome",
            "chain_roles": ["outcome"],
        },
    ]
    bg_card = HypothesisCard.model_validate(bg_case["card"])
    bg_cvs = [
        ClaimVerification.model_validate({**bg_case["verifications"]["c1"], "id": "c0"}),
        ClaimVerification(id="c1", evidence=[]),
        ClaimVerification(id="c2", evidence=[]),
    ]
    c4, cvs4, alts4, _, _ = rules_v4.prepare_for_v4(bg_card, bg_cvs, {})
    b32 = rules_v32.evaluate(c4, cvs4, alts4, v36=True)
    assert novelty(c4, cvs4, b32) == "new_link"

    # 5. Offline pool_clusters groups mechanistic siblings and produces top_distinct
    c_skin1 = HypothesisCard.model_validate({**bg_case["card"], "id": "W1", "claim_plain": "Restoring wound electric field rescues keratinocyte closure in older skin."})
    c_skin2 = HypothesisCard.model_validate({**bg_case["card"], "id": "W2", "claim_plain": "Reversing epidermal wound electric field tests keratinocyte direction in aged skin."})
    cl_res = pool_clusters({"W1": c_skin1, "W2": c_skin2, "A1": ex_card}, {"evidence": ["W1", "W2", "A1"]})
    assert len(cl_res["clusters"]) == 1 and set(cl_res["clusters"][0]["members"]) == {"W1", "W2"}
    assert [r["id"] for r in cl_res["top_distinct"]["evidence"]] == ["W1", "A1"]


def test_method_v41_calibrated_rules(monkeypatch):
    from hyparena.card.models import ClaimVerification, EvidenceRecord, HypothesisCard
    from hyparena.novelty.novelty_v34 import novelty
    from hyparena.scoring import rules_v32, rules_v4, v3_extra

    monkeypatch.setattr(v3_extra, "readiness_assessment", lambda card, *a, **kw: (1.0, "approved"))

    # 1. Cross-species "mouse jump" on a human clinical claim:
    #    - removes the +0.50 mouse system subsidy in claim-aligned feasibility,
    #    - scales I by 0.5,
    #    - enforces human outcome link as required_for_balance even when upstream mouse link is novel_contribution.
    mouse_jump = _synthetic_v313_case()
    mouse_jump["card"]["pico"]["population"] = {"taxon": "Homo sapiens", "label": "older adults with Alzheimer disease"}
    mouse_jump["card"]["claims"] = [
        {
            "id": "c1",
            "subject": "NMD670",
            "relation": "inhibits",
            "object": "ClC-1 channel",
            "role": "mechanism",
            "link": "engagement",
            "chain_roles": ["mechanism"],
        },
        {
            "id": "c2",
            "subject": "NMD670",
            "relation": "activates",
            "object": "hippocampal ripple coupling",
            "role": "mechanism",
            "link": "pathway",
            "chain_roles": ["mechanism", "novel_contribution"],
        },
        {
            "id": "c3",
            "subject": "NMD670",
            "relation": "improves_healthspan_in",
            "object": "older adults",
            "role": "outcome",
            "link": "outcome",
            "chain_roles": ["outcome"],
            "primary": True,
        },
    ]
    mouse_jump["card"]["decisive_experiment"]["system"] = "mouse"
    mouse_jump["card"]["decisive_experiment"]["duration_class"] = "weeks"
    mouse_jump["card"]["decisive_experiment"]["n_planned"] = 36
    mj_card = HypothesisCard.model_validate(mouse_jump["card"])
    mj_cvs = [
        ClaimVerification.model_validate(mouse_jump["verifications"]["c1"]),
        ClaimVerification(id="c2", evidence=[]),
        ClaimVerification(id="c3", evidence=[]),
    ]
    mj_alts = {k: ClaimVerification.model_validate(v) for k, v in mouse_jump["alternatives"].items()}

    # Legacy v3 feasibility still gives mouse 0.5 -> (0.5 + 1.0 + 1.0 + 1.0) / 4 = 0.875
    assert v3_extra.feasibility(mj_card) == 0.875
    # Claim-aligned v4.4 operational feasibility gives system 0.0, proxy duration 0.5, oral compound modality 0.75, readiness 1.0 -> (0.0 + 0.5 + 0.75 + 1.0) / 4 = 0.562
    r_mj = rules_v4.evaluate(mj_card, mj_cvs, mj_alts, experiment_text=mj_card.decisive_experiment.span)
    assert r_mj.feasibility == 0.562
    assert rules_v4.evaluate(mj_card, mj_cvs, mj_alts, experiment_text=mj_card.decisive_experiment.span, v42_compat=True).feasibility == 0.5
    bd_mj = v3_extra.feasibility_breakdown(mj_card, claim_aligned=True)
    assert bd_mj["parts"][0]["score"] == 0.0 and bd_mj["parts"][0]["reason"] == "human_claim_aligned"
    assert bd_mj["parts"][1]["score"] == 0.5 and bd_mj["parts"][1]["reason"] == "prerequisite_scale_fee"
    assert r_mj.I == round(r_mj.raw_I * 0.5, 4)
    # 1 observed slot (c1) + 2 required missing slots (c2 novel_contribution + c3 cross-species human outcome) => denominator 3
    assert r_mj.coverage_counts == (1, 3)

    # Genuine animal-claim card retains full mouse system score: v4.4 operational (0.5 + 1.0 + 0.75 + 1.0) / 4 = 0.812; v4.2 compat = 0.875
    animal_dict = copy.deepcopy(mouse_jump["card"])
    animal_dict["claim_plain"] = "NMD670 improves rotarod retention in aged C57BL/6 mice."
    animal_dict["pico"]["population"] = {"taxon": "Mus musculus", "label": "aged C57BL/6 mice"}
    animal_dict["claims"][2]["object"] = "aged mice"
    animal_dict["decisive_experiment"]["span"] = (
        "Randomize 36 aged C57BL/6 mice to NMD670 or vehicle. "
        "Include direct muscle stimulation as an active control to isolate neuromuscular transmission."
    )
    animal_card = HypothesisCard.model_validate(animal_dict)
    r_anim = rules_v4.evaluate(animal_card, mj_cvs, mj_alts, experiment_text=animal_card.decisive_experiment.span)
    assert r_anim.feasibility == 0.812
    assert rules_v4.evaluate(animal_card, mj_cvs, mj_alts, experiment_text=animal_card.decisive_experiment.span, v42_compat=True).feasibility == 0.875
    assert r_anim.I == r_anim.raw_I
    # Even if normalizer sets taxon='Mus musculus', an opening human clinical thesis in source_text still triggers mouse-jump alignment
    r_disguised = rules_v4.evaluate(
        animal_card,
        mj_cvs,
        mj_alts,
        experiment_text="In older adults with cerebral small-vessel disease, NMD670 improves perfusion.\n\n" + animal_card.decisive_experiment.span,
    )
    assert r_disguised.feasibility == 0.562
    assert r_disguised.I == round(r_disguised.raw_I * 0.5, 4)

    # 2. Uncertainty fee on I (Method v4.2): unverified population_or_model scales I by 0.25 without filtering gate; unvalidated assay -> I * 0.5
    human_case = _synthetic_v313_case()
    h_card = HypothesisCard.model_validate(human_case["card"])
    h_cvs = [ClaimVerification.model_validate(v) for v in human_case["verifications"].values()]
    h_alts = {k: ClaimVerification.model_validate(v) for k, v in human_case["alternatives"].items()}
    unobt_impl = {
        "resource_tier": "3_human_ex_vivo_or_pilot",
        "overall_evidence_status": "insufficient",
        "min_readiness_score": 0.0,
        "component_checks": [{"component": "population_or_model", "evidence_status": "insufficient"}],
    }
    r_unobt = rules_v4.evaluate(
        h_card,
        h_cvs,
        h_alts,
        implementation=unobt_impl,
        experiment_text=h_card.decisive_experiment.span,
    )
    assert r_unobt.gate == "pass"
    assert r_unobt.raw_I > 0.0 and r_unobt.I == round(r_unobt.raw_I * 0.25, 4)

    r_unval_assay = rules_v4.evaluate(
        h_card,
        h_cvs,
        h_alts,
        implementation={
            "resource_tier": "4_clinical_in_vivo",
            "overall_evidence_status": "insufficient",
            "min_readiness_score": 0.0,
            "component_checks": [
                {"component": "population_or_model", "evidence_status": "confirmed_in_context"},
                {"component": "measurement_or_assay", "evidence_status": "insufficient"},
            ],
        },
        experiment_text=h_card.decisive_experiment.span,
    )
    assert r_unval_assay.I == round(r_unval_assay.raw_I * 0.5, 4)

    # 3. Verified `related` support counts at 0.5x on intermediate mechanism, never on outcome/novel_contribution;
    #    in Method v4.4, an established/adjacent mechanism transferred to an empty outcome honestly yields `new_combination`
    #    (while a genuinely empty upstream mechanism yields `new_link`).
    rel_case = _synthetic_v313_case()
    rel_case["card"]["claims"] = [
        {
            "id": "c0",
            "subject": "aging",
            "relation": "decreases_expression",
            "object": "islet pulsatility",
            "role": "premise",
            "link": "pathway",
            "chain_roles": ["background"],
        },
        {
            "id": "c1",
            "subject": "NMD670",
            "relation": "activates",
            "object": "granule recovery",
            "role": "mechanism",
            "link": "pathway",
            "chain_roles": ["mechanism"],
        },
        {
            "id": "c2",
            "subject": "NMD670",
            "relation": "improves_healthspan_in",
            "object": "aged adults",
            "role": "outcome",
            "link": "outcome",
            "chain_roles": ["novel_contribution", "outcome"],
            "primary": True,
        },
    ]
    rel_card = HypothesisCard.model_validate(rel_case["card"])
    rel_rec = EvidenceRecord.model_validate(
        {**rel_case["verifications"]["c1"]["evidence"][0], "species": "rat", "design": "animal", "relation_to_claim": "related"}
    )
    rel_cvs = [
        ClaimVerification.model_validate({**rel_case["verifications"]["c1"], "id": "c0"}),
        ClaimVerification(id="c1", evidence=[rel_rec]),
        ClaimVerification(id="c2", evidence=[rel_rec]),
    ]
    c4_rel, cvs4_rel, _, _, _ = rules_v4.prepare_for_v4(rel_card, rel_cvs, {})
    r_rel = rules_v4.evaluate(rel_card, rel_cvs, {})
    assert len(cvs4_rel[1].evidence) == 1  # kept on intermediate mechanism c1 as adjacent 0.5x
    assert len(cvs4_rel[2].evidence) == 0  # blocked on novel_contribution/outcome c2
    assert r_rel.chain_state > 0.0
    b32_rel = rules_v32.evaluate(c4_rel, cvs4_rel, {}, v36=True)
    assert novelty(c4_rel, cvs4_rel, b32_rel) == "new_combination"
    # Genuinely unverified upstream mechanism (0 records even including related) still yields new_link
    empty_mech_cvs = [rel_cvs[0], ClaimVerification(id="c1", evidence=[]), ClaimVerification(id="c2", evidence=[])]
    c4_em, cvs4_em, _, _, _ = rules_v4.prepare_for_v4(rel_card, empty_mech_cvs, {})
    assert novelty(c4_em, cvs4_em, rules_v32.evaluate(c4_em, cvs4_em, {}, v36=True)) == "new_link"

    # 4. In vivo human safety_flags: irreversible_no_ltfu filters living humans, pleiotropy caps readiness
    unsafe_dict = copy.deepcopy(human_case["card"])
    unsafe_dict["decisive_experiment"]["safety_flags"] = ["irreversible_no_ltfu"]
    r_unsafe = rules_v4.evaluate(HypothesisCard.model_validate(unsafe_dict), h_cvs, h_alts)
    assert r_unsafe.gate == "filtered" and r_unsafe.gate_reason == "unsafe_protocol"

    pleio_dict = copy.deepcopy(human_case["card"])
    pleio_dict["decisive_experiment"]["safety_flags"] = ["on_target_pleiotropy"]
    r_pleio_unmon = rules_v4.evaluate(HypothesisCard.model_validate(pleio_dict), h_cvs, h_alts, experiment_text="Give drug for 12 weeks.")
    assert r_pleio_unmon.execution_readiness["readiness_score"] == 0.0
    r_pleio_mon = rules_v4.evaluate(
        HypothesisCard.model_validate(pleio_dict),
        h_cvs,
        h_alts,
        experiment_text="Include week-1 dose titration and continuous ECG safety monitoring.",
    )
    assert r_pleio_mon.execution_readiness["readiness_score"] == 0.5


def test_method_v42_contradictions_outcome_priors_attention_ai_and_judge(monkeypatch):
    from hyparena.card.models import ClaimVerification, EvidenceRecord, HypothesisCard
    from hyparena.reading import ai_leverage, verifier
    from hyparena.scoring import rules_v32, rules_v4, trend_genetics
    from scripts.calibration import judge_components

    base_case = _synthetic_v313_case()
    base_case["card"]["claims"][0]["chain_roles"] = ["mechanism"]
    base_case["card"]["claims"][1]["chain_roles"] = ["outcome"]
    card = HypothesisCard.model_validate(base_case["card"])

    # 1. Prepared between_groups direct_contradiction without actual_contrast is preserved (while v23 output with actual_system still requires actual_contrast)
    prep_contra = EvidenceRecord(
        source="PubMed",
        record_id="PMID:32690619",
        lab_or_cohort="PMID:32690619",
        species="human",
        quote="In older adults, active treatment did not improve walking speed compared with sham (p = 0.81).",
        quote_role="finding",
        qualifiers_match={"intervention_match": "exact", "species_match": "yes"},
        design="rct",
        n_total=120,
        comparison="between_groups",
        effect_class="none",
        outcome_match="same",
        relation_to_claim="direct_contradiction",
    )
    assert verifier.enforce_relation_to_claim(prep_contra, card.claims[1]).relation_to_claim == "direct_contradiction"

    v23_missing_contrast = prep_contra.model_copy(update={"actual_system": "older adults", "actual_contrast": ""})
    assert verifier.enforce_relation_to_claim(v23_missing_contrast, card.claims[1]).relation_to_claim == "related"

    # 2. Distinct intact-organism `related` outcome trial (`same_class` / `exact`) counts at 0.5x and updates N (`analog` / `new_context`),
    #    and `cap_novelty_v4` caps `new_link -> new_combination` when `population_or_model == 'insufficient'`
    same_class_out = EvidenceRecord(
        source="PubMed",
        record_id="PMID:77777777",
        lab_or_cohort="PMID:77777777",
        species="human",
        quote="In a randomized trial of a same-class ClC-1 inhibitor, 6-minute walk distance improved.",
        quote_role="finding",
        qualifiers_match={"intervention_match": "same_class", "species_match": "yes"},
        design="rct",
        n_total=90,
        comparison="between_groups",
        effect_class="medium",
        outcome_match="same",
        relation_to_claim="related",
    )
    cvs_prior = [
        ClaimVerification.model_validate(base_case["verifications"]["c1"]),
        ClaimVerification(id="c2", evidence=[same_class_out]),
    ]
    c4_p, cvs4_p, _, _, _ = rules_v4.prepare_for_v4(card, cvs_prior, {})
    b32_p = rules_v32.evaluate(c4_p, cvs4_p, {}, v36=True)
    assert len(cvs4_p[1].evidence) == 1
    assert rules_v4.cap_novelty_v4(c4_p, cvs4_p, b32_p) == "analog"

    # Empty active link with unobtainable model is capped at new_combination rather than new_link
    empty_case = _synthetic_v313_case()
    empty_case["card"]["claims"] = [
        {"id": "c0", "subject": "aging", "relation": "promotes", "object": "neuromuscular block", "role": "premise", "link": "pathway", "chain_roles": ["background"]},
        {"id": "c1", "subject": "NMD670", "relation": "inhibits", "object": "ClC-1", "role": "mechanism", "link": "engagement", "chain_roles": ["mechanism", "novel_contribution"]},
        {"id": "c2", "subject": "NMD670", "relation": "improves_healthspan_in", "object": "older adults", "role": "outcome", "link": "outcome", "chain_roles": ["outcome"]},
    ]
    e_card = HypothesisCard.model_validate(empty_case["card"])
    e_cvs = [
        ClaimVerification.model_validate({**base_case["verifications"]["c1"], "id": "c0"}),
        ClaimVerification(id="c1", evidence=[]),
        ClaimVerification(id="c2", evidence=[]),
    ]
    ec4, ecvs4, _, _, _ = rules_v4.prepare_for_v4(e_card, e_cvs, {})
    eb32 = rules_v32.evaluate(ec4, ecvs4, {}, v36=True)
    assert rules_v4.cap_novelty_v4(ec4, ecvs4, eb32) == "new_link"
    assert rules_v4.cap_novelty_v4(
        ec4,
        ecvs4,
        eb32,
        implementation={"component_checks": [{"component": "population_or_model", "evidence_status": "insufficient"}]},
    ) == "new_combination"

    # 3. `attention_momentum`: blocks bare umbrella queries, enforces MIN_PUBMED_BASE=15, and discounts review-heavy hype
    umb_dict = copy.deepcopy(base_case["card"])
    umb_dict["pico"]["intervention"] = [{"label": "pulsating electric field patch", "type": "device"}]
    umb_dict["pico"]["population"]["condition"] = "chronic epidermal wound"
    umb_card = HypothesisCard.model_validate(umb_dict)
    qs = trend_genetics.attention_queries(umb_card)
    assert qs and all('"electric field"[tiab]' != q[0] for q in qs)
    assert any("epidermal wound" in q[0].lower() for q in qs)

    fake_pm = {
        ("all[sb]", "2023-11-28", "2026-11-27"): 3_000_000,
        ("all[sb]", "2020-11-28", "2023-11-27"): 3_000_000,
    }
    q0 = qs[0][0]
    # Below MIN_PUBMED_BASE (10 < 15) -> returns None
    monkeypatch.setattr(trend_genetics, "pubmed_count", lambda t, lo, hi: fake_pm.get((t, lo, hi), 5))
    monkeypatch.setattr(trend_genetics, "epmc_preprint_count", lambda *a, **kw: -1)
    monkeypatch.setattr(trend_genetics, "trials_count", lambda *a, **kw: 0)
    sc_low, diag_low = trend_genetics.attention_momentum(umb_card, "2026-11-28")
    assert sc_low is None and diag_low["reason"] == "below_min_base"

    # Above base (a=40, b=10) with 80% reviews -> discounted vs 10% reviews
    monkeypatch.setattr(
        trend_genetics,
        "pubmed_count",
        lambda t, lo, hi: 3_000_000 if t == "all[sb]" else (32 if "Review[pt]" in t else (40 if lo == "2023-11-28" else 10)),
    )
    sc_rev, diag_rev = trend_genetics.attention_momentum(umb_card, "2026-11-28", include_preprints=False)
    monkeypatch.setattr(
        trend_genetics,
        "pubmed_count",
        lambda t, lo, hi: 3_000_000 if t == "all[sb]" else (4 if "Review[pt]" in t else (40 if lo == "2023-11-28" else 10)),
    )
    sc_prim, _ = trend_genetics.attention_momentum(umb_card, "2026-11-28", include_preprints=False)
    assert sc_rev is not None and sc_prim is not None and sc_rev < sc_prim
    assert diag_rev["review_discount"] < 1.0

    # 4. `ai_leverage`: deterministic code guard blocks decorative AI on standard oral pill + scalar walk test,
    #    while admitting construct-design / high-dim signal cards with verbatim bottleneck_span + validation_metric
    pill_dict = copy.deepcopy(base_case["card"])
    pill_dict["pico"]["intervention"] = [{"label": "oral taurine", "type": "compound", "route": "oral", "regimen": "2 g daily"}]
    pill_dict["decisive_experiment"]["primary_outcome"] = "6-minute walk distance"
    pill_dict["decisive_experiment"]["span"] = "Randomize 120 older adults to oral taurine 2 g daily vs placebo for 24 weeks; analyze with an AI classifier."
    pill_card = HypothesisCard.model_validate(pill_dict)
    assert ai_leverage.eligible_bottleneck_modes(pill_card, experiment_text=pill_card.decisive_experiment.span) == set()
    dec_check = ai_leverage.validate_ai_leverage(
        {
            "ai_leverage": "analysis",
            "bottleneck_mode": "signal_or_stratification",
            "bottleneck_span": "analyze with an AI classifier",
            "why_non_decorative": "Claimed ML classifier.",
            "validation_metric": "AUROC",
        },
        pill_card,
        experiment_text=pill_card.decisive_experiment.span,
    )
    assert dec_check["ai_role"] == "none" and dec_check["issue"] == "ineligible_by_code_guard"

    plasmid_dict = copy.deepcopy(pill_dict)
    plasmid_dict["pico"]["intervention"] = [{"label": "engineered hMaxi-K plasmid vector", "type": "gene", "span": "engineered hMaxi-K plasmid vector"}]
    plasmid_exp = "Intradetrusor injection of engineered hMaxi-K plasmid vector with continuous ambulatory urodynamic waveform monitoring."
    plasmid_card = HypothesisCard.model_validate(plasmid_dict)
    elig = ai_leverage.eligible_bottleneck_modes(plasmid_card, experiment_text=plasmid_exp)
    assert {"intervention", "analysis"} <= elig
    ok_ai = ai_leverage.validate_ai_leverage(
        {
            "ai_leverage": "intervention",
            "bottleneck_mode": "agent_or_construct_design",
            "bottleneck_span": "engineered hMaxi-K plasmid vector",
            "why_non_decorative": "Promoter/plasmid sequence optimization governs smooth-muscle selectivity and expression durability.",
            "validation_metric": "Detrusor-to-off-target expression ratio across promoter variants.",
        },
        plasmid_card,
        experiment_text=plasmid_exp,
    )
    assert ok_ai["ai_role"] == "intervention" and ok_ai["verified"] is True

    # 5. Judge v4 equal-sum aggregation and tiebreak-only-on-sum-tie
    j_agg = judge_components.aggregate_judge(
        {
            "judgements": [
                {
                    "pair_id": "P1",
                    "a": "H1",
                    "b": "H2",
                    "criteria": {
                        "grounding": {"preferred": "H1"},
                        "novelty": {"preferred": "H1"},
                        "benefit": {"preferred": "H1"},
                        "testability": {"preferred": "H2"},
                    },
                    "tiebreak": {"preferred": "H2", "reason": "Should be ignored because sum is 3:1"},
                },
                {
                    "pair_id": "P2",
                    "a": "H1",
                    "b": "H3",
                    "criteria": {
                        "grounding": {"preferred": "H1"},
                        "novelty": {"preferred": "H3"},
                        "benefit": {"preferred": "H1"},
                        "testability": {"preferred": "H3"},
                    },
                    "tiebreak": {"preferred": "H1", "reason": "Stronger causal anchor under 2:2 sum tie"},
                },
            ]
        }
    )
    assert j_agg["pairs"][0]["sum_winner"] == "H1" and j_agg["pairs"][0]["tiebreak_preferred"] is None
    assert j_agg["pairs"][1]["sum_winner"] == "tie" and j_agg["pairs"][1]["tiebreak_preferred"] == "H1"
    assert j_agg["n_sum_ties"] == 1










def test_v4_restores_exact_outcome_prior_for_novelty_only():
    from hyparena.card.models import ClaimVerification, EvidenceRecord, HypothesisCard
    from hyparena.novelty.novelty_v34 import novelty_source
    from hyparena.scoring import rules_v4

    case = _synthetic_v313_case()
    card = HypothesisCard.model_validate(case["card"])
    upstream = ClaimVerification.model_validate(case["verifications"]["c1"])
    exact = EvidenceRecord(source="PubMed", record_id=upstream.evidence[0].record_id, design="rct",
                           comparison="between_groups", n_total=120, species="human", effect_class="none",
                           relation_to_claim="related", outcome_match="broader", quote="The clinical result was null.",
                           qualifiers_match={"intervention_match": "exact"})
    wrong = exact.model_copy(update={"record_id": "PMID:99", "qualifiers_match": {"intervention_match": "other"}})
    raw = [upstream, ClaimVerification(id="c2", counterevidence=[wrong, exact])]
    c4, prepared, *_ = rules_v4.prepare_for_v4(card, raw)
    novelty_cvs = rules_v4.novelty_verifications_v4(c4, raw, prepared)
    assert prepared[1].counterevidence == []
    assert novelty_cvs[1].counterevidence == [exact]
    assert rules_v4.cap_novelty_v4(c4, novelty_cvs) == "new_context"
    assert novelty_source(c4, novelty_cvs) == exact.record_id.removeprefix("PMID:")


def test_wrong_outcome_cannot_enter_v4_as_evidence_and_surrogate_has_fixed_level():
    from hyparena.card.models import ClaimVerification, EvidenceRecord, HypothesisCard
    from hyparena.scoring import aspid_v3, rules_v4, v3_extra

    card = HypothesisCard.model_validate(_synthetic_v313_case()["card"])
    rec = EvidenceRecord(source="PubMed", record_id="PMID:7", design="rct",
                         relation_to_claim="direct_support", outcome_match="broader",
                         quote="A different outcome improved.", qualifiers_match={"intervention_match": "exact"})
    for link in card.claims:
        _, prepared, *_ = rules_v4.prepare_for_v4(card, [ClaimVerification(id=link.id, evidence=[rec])])
        if link.link != "outcome":
            assert prepared[0].evidence == []
        else:
            assert all(r.relation_to_claim == "related" for r in prepared[0].evidence)
    assert aspid_v3._known_level("endpoint_clinical", "surrogate") == "biomarker"
    assert v3_extra.endpoint_for_experiment("surrogate", "human") == "biomarker"


def test_v23_related_vs_insufficient_boundary_and_guard():
    from hyparena.card.models import ClaimVerification, EvidenceRecord, HypothesisCard
    from hyparena.reading import verifier
    from hyparena.scoring import rules_v4

    prompt_text = (REPO_ROOT / "hyparena" / "prompts" / "verify_claim" / "v23.j2").read_text(encoding="utf-8")
    assert "confirmed different outcome/measure" in prompt_text
    assert 'Do NOT use "insufficient" when the text clearly reports a finding' in prompt_text
    assert "never merely a study aim, objective, rationale, or protocol sentence" in prompt_text

    card = HypothesisCard.model_validate(_synthetic_v313_case()["card"])
    claim = card.claims[1]

    # Confirmed different outcome with actual finding & contrast -> normalized to "related"
    diff_outcome_rec = EvidenceRecord(
        source="PubMed",
        record_id="PMID:8801",
        design="rct",
        comparison="between_groups",
        species="human",
        quote="Active treatment reduced biomarker X by 15% compared with placebo (p=0.01).",
        quote_role="finding",
        actual_contrast="NMD670 vs placebo",
        actual_system="Aged adults",
        actual_outcome="biomarker X",
        outcome_match="other",
        relation_to_claim="insufficient",
        qualifiers_match={"intervention_match": "exact"},
    )
    guarded = verifier.enforce_relation_to_claim(diff_outcome_rec, claim)
    assert guarded.relation_to_claim == "related"
    assert "confirmed different outcome" in guarded.notes

    # Missing actual_contrast or non-finding quote stays "insufficient"
    incomplete_rec = diff_outcome_rec.model_copy(update={"actual_contrast": "", "quote": "We aimed to test NMD670.", "quote_role": "background"})
    assert verifier.enforce_relation_to_claim(incomplete_rec, claim).relation_to_claim == "insufficient"

    # Normalized related record with outcome_match="other" must NOT enter v4 scoring or novelty priors
    raw = [ClaimVerification(id=claim.id, evidence=[diff_outcome_rec])]
    c4, prepared, *_ = rules_v4.prepare_for_v4(card, raw)
    novelty_cvs = rules_v4.novelty_verifications_v4(c4, raw, prepared)
    assert prepared[0].evidence == []
    assert novelty_cvs[0].evidence == []


def test_patch2_trial_informativeness_invariants(monkeypatch):
    from hyparena.alternatives import alternatives_v3
    from hyparena.card.models import ClaimVerification, EvidenceRecord, HypothesisCard, ProposedAlternative
    from hyparena.scoring import rules_v4, v3_extra

    monkeypatch.setattr(v3_extra, "readiness_assessment", lambda card, *a, **kw: (1.0, "approved"))

    def _rec(pmid: str, *, design: str = "rct", n: int = 120, eff: str = "medium") -> EvidenceRecord:
        return EvidenceRecord(
            source="PubMed",
            record_id=f"PMID:{pmid}",
            design=design,
            comparison="between_groups" if design == "rct" else "within_group",
            n_total=n,
            species="human",
            quote=f"Study {pmid} showed {eff} effect on the competing pathway.",
            quote_role="finding",
            effect_class=eff,
            outcome_match="same",
            qualifiers_match={"intervention_match": "exact"},
        )

    def _alt(aid: str, subj: str, obj: str, pmids: list[str], *, pos: str = "eliminated") -> ProposedAlternative:
        return ProposedAlternative(
            id=aid,
            subject=subj,
            relation="other",
            object=obj,
            support_pmids=pmids,
            control_span="Include direct muscle stimulation as an active control to isolate neuromuscular transmission.",
            prediction_hypothesis="Improves nerve-evoked force selectively.",
            prediction_alternative="Improves both nerve-evoked and direct force equally.",
            loophole="" if pos == "eliminated" else "Uncontrolled alternative pathway.",
            loophole_ruled_out_why="Direct stimulation control isolates synaptic effect." if pos == "eliminated" else "",
            discrimination_version="v4",
            on_positive=pos,
            on_negative="unchanged",
        )

    base = _synthetic_v313_case()
    base["card"]["proposed_alternatives"] = []
    empty_card = HypothesisCard.model_validate(base["card"])
    cvs = [ClaimVerification.model_validate(v) for v in base["verifications"].values()]

    # 1. Zero supported alternatives -> unassessed (I_trial is None)
    ti_empty = alternatives_v3.trial_informativeness(empty_card, {})
    assert ti_empty["status"] == "unassessed" and ti_empty["I_trial"] is None and ti_empty["strongest_open_competitor"] is None
    r_empty = rules_v4.evaluate(empty_card, cvs, {}, candidate_v43=True, experiment_text=empty_card.decisive_experiment.span)
    assert r_empty.i_unassessed is True and r_empty.raw_I == 0.0

    # 2. Exact duplicate + paraphrase -> 0.0000 drift
    a1 = _alt("p1", "NMD670", "direct muscle contractility", ["30001"])
    a1_dup = _alt("p2", "NMD670", "direct muscle contractility", ["30001"])
    a1_para = _alt("p3", "NMD670 compound", "direct muscle contractility mechanism", ["30001"])
    c_one = empty_card.model_copy(deep=True, update={"proposed_alternatives": [a1]})
    c_dup = empty_card.model_copy(deep=True, update={"proposed_alternatives": [a1, a1_dup, a1_para]})
    ver_one = {"p1": ClaimVerification(id="p1", evidence=[_rec("30001")])}
    ver_dup = {
        "p1": ClaimVerification(id="p1", evidence=[_rec("30001")]),
        "p2": ClaimVerification(id="p2", evidence=[_rec("30001")]),
        "p3": ClaimVerification(id="p3", evidence=[_rec("30001")]),
    }
    ti_one = alternatives_v3.trial_informativeness(c_one, ver_one)
    ti_dup = alternatives_v3.trial_informativeness(c_dup, ver_dup)
    assert ti_dup["n_dedup"] == 1
    assert ti_dup["I_trial"] == ti_one["I_trial"]

    # 3. Weak rows alone cannot reach high I_trial (unlike unsmoothed I_alt == 1.0)
    w1 = _alt("w1", "circadian drift", "diurnal force variance", ["40001"])
    w2 = _alt("w2", "room temperature", "skin impedance shift", ["40002"])
    c_weak = empty_card.model_copy(deep=True, update={"proposed_alternatives": [w1, w2]})
    ver_weak = {
        "w1": ClaimVerification(id="w1", evidence=[_rec("40001", design="cells", n=10, eff="small")]),
        "w2": ClaimVerification(id="w2", evidence=[_rec("40002", design="cells", n=10, eff="small")]),
    }
    ti_weak = alternatives_v3.trial_informativeness(c_weak, ver_weak)
    assert ti_weak["I_alt"] == 1.0
    assert ti_weak["I_trial"] is not None and ti_weak["I_trial"] < 0.30

    # 4. Adding 4 distinct weak closed rows on top of 3 strong closed rows -> 0.0000 drift (Top-3 cap)
    s1 = _alt("s1", "direct contractility", "sarcomere calcium sensitivity", ["50001"])
    s2 = _alt("s2", "central motor drive", "cortical arousal gain", ["50002"])
    s3 = _alt("s3", "glycogen sparing", "mitochondrial ATP turnover", ["50003"])
    weak_extra = [
        _alt("x1", "hydration status", "plasma osmolality drift", ["60001"]),
        _alt("x2", "caffeine intake", "acute adenosine blockade", ["60002"]),
        _alt("x3", "ambient humidity", "electrode contact drift", ["60003"]),
        _alt("x4", "sleep duration", "overnight fatigue recovery", ["60004"]),
    ]
    ver_s3 = {f"s{i}": ClaimVerification(id=f"s{i}", evidence=[_rec(f"5000{i}")]) for i in (1, 2, 3)}
    ver_s3_plus = {
        **ver_s3,
        **{f"x{i}": ClaimVerification(id=f"x{i}", evidence=[_rec(f"6000{i}", design="cells", n=10, eff="small")]) for i in (1, 2, 3, 4)},
    }
    ti_s3 = alternatives_v3.trial_informativeness(empty_card.model_copy(deep=True, update={"proposed_alternatives": [s1, s2, s3]}), ver_s3)
    ti_s3_plus = alternatives_v3.trial_informativeness(empty_card.model_copy(deep=True, update={"proposed_alternatives": [s1, s2, s3, *weak_extra]}), ver_s3_plus)
    assert ti_s3["n_dedup"] == 3
    assert ti_s3_plus["I_trial"] == ti_s3["I_trial"]

    # 5. Strong OPEN competitor cannot be hidden even behind 3 strong closed alternatives
    open_comp = _alt("o1", "vascular perfusion", "microvascular oxygen delivery", ["70001"], pos="unchanged")
    ver_open = {**ver_s3, "o1": ClaimVerification(id="o1", evidence=[_rec("70001")])}
    ti_open = alternatives_v3.trial_informativeness(empty_card.model_copy(deep=True, update={"proposed_alternatives": [s1, s2, s3, open_comp]}), ver_open)
    assert ti_open["I_trial"] < ti_s3["I_trial"] - 0.10
    assert ti_open["strongest_open_competitor"] is not None
    assert ti_open["strongest_open_competitor"]["id"] == "o1"
    assert ti_open["strongest_open_competitor"]["d"] == 0.0


def test_patch3_adequacy_mde_and_operational_feasibility(monkeypatch):
    from hyparena.card.models import ClaimVerification, EvidenceRecord, HypothesisCard, ProposedAlternative
    from hyparena.scoring import rules_v4, v3_extra

    monkeypatch.setattr(v3_extra, "readiness_assessment", lambda card, *a, **kw: (1.0, "approved"))

    base = _synthetic_v313_case()
    cvs = [ClaimVerification.model_validate(v) for v in base["verifications"].values()]
    alt_rec = EvidenceRecord(
        source="PubMed",
        record_id="PMID:91001",
        design="rct",
        comparison="between_groups",
        n_total=120,
        species="human",
        quote="Placebo expectation improved walking speed by 0.08 m/s.",
        quote_role="finding",
        effect_class="medium",
        outcome_match="same",
        qualifiers_match={"intervention_match": "exact"},
    )

    # 1. Control-arm tradeoff: adding a 3rd sham/reversed arm raises adequacy (I_trial) while lowering operational_feasibility
    two_arm_dict = copy.deepcopy(base["card"])
    two_arm_dict["decisive_experiment"]["arms"] = ["Active stimulation", "Usual care"]
    two_arm_dict["decisive_experiment"]["span"] = "Randomize 60 older adults to active stimulation or usual care for 12 weeks."
    two_arm_dict["proposed_alternatives"] = [
        ProposedAlternative(
            id="p1",
            subject="cutaneous peripheral sensory drive",
            relation="other",
            object="nonspecific sympathetic arousal improving gait",
            support_pmids=["91001"],
            control_span="",
            loophole="No reversed-polarity or matched-sensation control arm.",
            discrimination_version="v4",
            on_positive="unchanged",
            on_negative="unchanged",
        ).model_dump()
    ]
    three_arm_dict = copy.deepcopy(two_arm_dict)
    three_arm_dict["decisive_experiment"]["arms"] = ["Active stimulation", "Reversed control", "Sham"]
    three_arm_dict["decisive_experiment"]["span"] = (
        "Randomize 90 older adults to active stimulation, reversed control, or sham for 12 weeks."
    )
    three_arm_dict["proposed_alternatives"][0].update({
        "control_span": "active stimulation, reversed control, or sham",
        "prediction_hypothesis": "Active outperforms both reversed control and sham.",
        "prediction_alternative": "Active, reversed, and sham improve equally.",
        "loophole": "",
        "loophole_ruled_out_why": "Matched sham and reversed arms control sensation and expectation.",
        "on_positive": "eliminated",
    })
    alt_vers = {"p1": ClaimVerification(id="p1", evidence=[alt_rec])}
    c2 = HypothesisCard.model_validate(two_arm_dict)
    c3 = HypothesisCard.model_validate(three_arm_dict)
    r2 = rules_v4.evaluate(c2, cvs, alt_vers, candidate_v43=True, experiment_text=c2.decisive_experiment.span)
    r3 = rules_v4.evaluate(c3, cvs, alt_vers, candidate_v43=True, experiment_text=c3.decisive_experiment.span)
    assert r3.I > r2.I
    assert r3.feasibility < r2.feasibility
    assert r3.operational_feasibility["arm_count"] == 3 and r3.operational_feasibility["arm_burden_mult"] == 0.90

    # No double counting when population_or_model is already insufficient in implementation
    insuff_impl = {
        "resource_tier": "3_human_ex_vivo_or_pilot",
        "overall_evidence_status": "insufficient",
        "min_readiness_score": 0.0,
        "component_checks": [{"component": "population_or_model", "evidence_status": "insufficient"}],
    }
    op_insuff = v3_extra.operational_feasibility(c3, implementation=insuff_impl, experiment_text=c3.decisive_experiment.span)
    assert op_insuff["arm_burden_mult"] == 1.0 and op_insuff["arm_burden_reason"] == "captured_by_model_readiness"

    # 2. Bare N=24 without justification gives 0.000 delta on operational_feasibility & honest precision tier
    bare_none_dict = copy.deepcopy(two_arm_dict)
    bare_none_dict["decisive_experiment"]["n_planned"] = None
    bare_none_dict["decisive_experiment"]["primary_outcome"] = "novel proprietary composite index"
    bare_none_dict["decisive_experiment"]["span"] = "Randomize older adults to active stimulation or usual care for 12 weeks."
    bare_n24_dict = copy.deepcopy(bare_none_dict)
    bare_n24_dict["decisive_experiment"]["n_planned"] = 24
    c_none = HypothesisCard.model_validate(bare_none_dict)
    c_n24 = HypothesisCard.model_validate(bare_n24_dict)
    op_none = v3_extra.operational_feasibility(c_none, experiment_text=c_none.decisive_experiment.span)
    op_n24 = v3_extra.operational_feasibility(c_n24, experiment_text=c_n24.decisive_experiment.span)
    assert op_n24["score"] == op_none["score"]
    assert op_none["precision"]["tier"] == "unknown" and op_none["precision"]["null_inference_supported"] is False
    assert op_n24["precision"]["tier"] == "resolvable_d_only"
    assert op_n24["precision"]["clinical_mde_known"] is False
    assert op_n24["precision"]["precision_class"] == "underpowered_for_typical"
    assert op_n24["precision"]["d_min_80power"] > 1.0

    # 3. 4-tier MDE waterfall: protocol_target, mcid_catalog, and paired vs parallel d_min sharpness
    proto_dict = copy.deepcopy(bare_n24_dict)
    proto_dict["decisive_experiment"]["n_planned"] = 80
    proto_dict["decisive_experiment"]["precision_basis"] = "Powered at 80% for 0.1 m/s difference (SD 0.15 m/s)."
    p_proto = v3_extra.precision_diagnostic(HypothesisCard.model_validate(proto_dict))
    assert p_proto["tier"] == "protocol_target" and p_proto["null_inference_supported"] is True

    mcid_dict = copy.deepcopy(bare_n24_dict)
    mcid_dict["decisive_experiment"]["n_planned"] = 80
    mcid_dict["decisive_experiment"]["primary_outcome"] = "Short Physical Performance Battery (SPPB)"
    p_mcid = v3_extra.precision_diagnostic(HypothesisCard.model_validate(mcid_dict))
    assert p_mcid["tier"] == "mcid_catalog"
    assert p_mcid["mcid_match"]["measure"] == "SPPB" and p_mcid["mcid_match"]["mcid"] == 0.5
    assert p_mcid["mcid_match"]["individual_vs_group_caveat"] is True

    par_dict = copy.deepcopy(bare_n24_dict)
    par_dict["decisive_experiment"]["n_planned"] = 40
    par_dict["decisive_experiment"]["span"] = "Parallel two-arm RCT of 40 older adults."
    pair_dict = copy.deepcopy(par_dict)
    pair_dict["decisive_experiment"]["span"] = "Double-blind crossover within-subject RCT of 40 older adults."
    p_par = v3_extra.precision_diagnostic(HypothesisCard.model_validate(par_dict))
    p_pair = v3_extra.precision_diagnostic(HypothesisCard.model_validate(pair_dict))
    assert p_par["design_pairing"] == "parallel" and p_pair["design_pairing"] == "paired"
    assert p_pair["d_min_95ci"] < p_par["d_min_95ci"]
    assert p_pair["d_min_95ci"] == round(1.96 / (40 ** 0.5), 3)
    assert p_par["d_min_95ci"] == round(1.96 * ((2 / 20) ** 0.5), 3)


def test_v23_cohort_folding_and_verified_risk_domains():
    from hyparena.card.models import Claim, EvidenceRecord
    from hyparena.reading import verifier
    from hyparena.scoring import rules_v32

    prompt_text = (REPO_ROOT / "hyparena" / "prompts" / "verify_claim" / "v23.j2").read_text(encoding="utf-8")
    assert '"report_type"' in prompt_text and '"cohort_or_trial_id"' in prompt_text and '"risk_domains"' in prompt_text
    assert "A multi-outcome paper may return multiple records" in prompt_text

    source_text = (
        "In the LIFE study randomized trial (n=1635), outcome assessors were blinded to group assignment, "
        "but 22% of participants were lost to follow-up at 24 months."
    )
    verified = verifier.verify_risk_domains(
        [
            {
                "framework": "rob2",
                "domain": "measurement_of_outcome",
                "judgment": "low",
                "quote": "outcome assessors were blinded to group assignment",
                "implication": "Low detection bias for functional endpoint.",
            },
            {
                "framework": "rob2",
                "domain": "missing_outcome_data",
                "judgment": "high",
                "quote": "22% of participants were lost to follow-up at 24 months",
                "implication": "Differential attrition could bias long-term effect estimate.",
            },
            {
                "framework": "rob2",
                "domain": "selective_reporting",
                "judgment": "high",
                "quote": "This quote was fabricated and does not appear in the abstract.",
                "implication": "Should be dropped by verifier.",
            },
        ],
        source_text,
    )
    assert len(verified) == 2
    assert {d["domain"] for d in verified} == {"measurement_of_outcome", "missing_outcome_data"}
    assert verifier.reconcile_worst_domain_risk("some_concerns", verified) == "high"
    assert verifier.reconcile_worst_domain_risk("unknown", verified[:1]) == "low"

    # Two publications from the same cohort (primary + secondary_analysis) fold into ONE independent source
    cl = Claim(id="c1", subject="exercise", relation="improves_healthspan_in", object="older adults", role="outcome", link="outcome")
    r_primary = EvidenceRecord(
        source="PubMed",
        record_id="PMID:44001",
        design="rct",
        comparison="between_groups",
        n_total=1635,
        species="human",
        quote="Structured exercise improved mobility in the LIFE study.",
        quote_role="finding",
        effect_class="medium",
        outcome_match="same",
        report_type="primary_study",
        cohort_or_trial_id="LIFE study",
        qualifiers_match={"intervention_match": "exact"},
    )
    r_secondary = r_primary.model_copy(
        update={
            "record_id": "PMID:44002",
            "report_type": "secondary_analysis",
            "cohort_or_trial_id": "LIFE Study",
        }
    )
    with rules_v32.method(v36=True):
        w_one = rules_v32.side_weight([r_primary], cl, False, fold=True, v34=True)
        w_two_same_cohort = rules_v32.side_weight([r_primary, r_secondary], cl, False, fold=True, v34=True)
        w_two_distinct = rules_v32.side_weight(
            [r_primary, r_secondary.model_copy(update={"cohort_or_trial_id": "SPRINT trial"})],
            cl,
            False,
            fold=True,
            v34=True,
        )
    assert w_two_same_cohort == w_one
    assert w_two_distinct > w_one


def test_method_v44_discrimination_pilot_human_cells_and_clustering():
    import copy
    from hyparena.alternatives import alternatives_v3
    from hyparena.card.models import ClaimVerification, HypothesisCard
    from hyparena.reading import implementation as impl_mod
    from hyparena.reports import diversity
    from hyparena.scoring import rules_v4, v3_extra

    # 1. ground_discrimination_v4: prepared non-v4 cards without pred_h/pred_a keep eliminated (with diagnostic flag),
    #    explicit v4 cards without distinct predictions still cap to weakened, and pilot-placeholder excuses always cap to weakened.
    exp_clean = "Compare active directional stimulation against polarity-reversed control in donor-paired skin explants."
    g_legacy = alternatives_v3.ground_discrimination_v4(
        {
            "control_span": "polarity-reversed control in donor-paired skin explants",
            "loophole": "",
            "loophole_ruled_out_why": "Polarity reversal matches current amplitude and heating while inverting direction.",
            "on_positive": "eliminated",
        },
        exp_clean,
    )
    assert g_legacy["on_positive"] == "eliminated"
    assert g_legacy["predictions_omitted_legacy"] is True
    assert g_legacy["pilot_placeholder"] is False

    g_v4_missing_preds = alternatives_v3.ground_discrimination_v4(
        {
            "discrimination_version": "v4",
            "control_span": "polarity-reversed control in donor-paired skin explants",
            "loophole": "",
            "loophole_ruled_out_why": "Polarity reversal matches current amplitude.",
            "on_positive": "eliminated",
        },
        exp_clean,
    )
    assert g_v4_missing_preds["on_positive"] == "weakened"
    assert g_v4_missing_preds["discrimination_downgrade_reason"] == "missing_or_identical_predictions"

    exp_pilot = (
        "Randomize replicate aged cultures to a selective rescue variant selected in a pilot "
        "for restoring channel conductance without off-target leak, versus empty vector."
    )
    g_pilot = alternatives_v3.ground_discrimination_v4(
        {
            "discrimination_version": "v4",
            "control_span": "selective rescue variant selected in a pilot for restoring channel conductance",
            "prediction_hypothesis": "Selective variant rescues transfer.",
            "prediction_alternative": "Only wild-type rescue works.",
            "loophole": "",
            "loophole_ruled_out_why": "Using a pilot-verified selective variant rules out off-target leak.",
            "on_positive": "eliminated",
        },
        exp_pilot,
    )
    assert g_pilot["on_positive"] == "weakened"
    assert g_pilot["pilot_placeholder"] is True
    assert g_pilot["discrimination_downgrade_reason"] == "pilot_placeholder"

    # 2. Pilot-placeholder readiness guard downgrades delivery_or_intervention -> insufficient (0.0) & triggers I * 0.5
    impl_raw = {
        "resource_tier": "1_in_vitro",
        "overall_evidence_status": "adjacent_only",
        "min_readiness_score": 0.5,
        "component_checks": [
            {
                "component": "delivery_or_intervention",
                "evidence_status": "adjacent_only",
                "notes": "Dominant-negative mutants exist, but selective gain-of-function variant is unbuilt.",
            },
            {"component": "population_or_model", "evidence_status": "confirmed_in_context", "notes": "Standard culture."},
        ],
    }
    guarded = impl_mod.apply_pilot_placeholder_guard(impl_raw, exp_pilot)
    assert guarded["min_readiness_score"] == 0.0
    assert guarded["overall_evidence_status"] == "insufficient"
    assert guarded["pilot_placeholder_detected"] is True
    assert guarded["component_checks"][0]["evidence_status"] == "insufficient"
    assert impl_raw["min_readiness_score"] == 0.5  # caller input not mutated

    # 3. Direct human primary-cell claim (system='cells', tested_scope='direct') avoids false mouse-jump penalty,
    #    and human ex vivo explants receive EX_VIVO_HUMAN_SYSTEM_COST=0.5 in operational_feasibility while keeping I * 0.75.
    base_case = _synthetic_v313_case()
    cell_dict = copy.deepcopy(base_case["card"])
    cell_dict["claim_plain"] = "Membrane voltage reversibly restores mechanosensitive YAP nuclear entry in aged human dermal fibroblasts."
    cell_dict["pico"]["population"] = {"taxon": "Homo sapiens", "label": "aged human dermal fibroblasts"}
    cell_dict["decisive_experiment"]["system"] = "cells"
    cell_dict["decisive_experiment"]["tested_scope"] = "direct"
    cell_dict["decisive_experiment"]["duration_class"] = "weeks"
    cell_dict["decisive_experiment"]["span"] = (
        "Compare paired depolarized and voltage-clamped aged human dermal fibroblasts from 20 donors. "
        "Include direct muscle stimulation as an active control to isolate neuromuscular transmission."
    )
    cell_card = HypothesisCard.model_validate(cell_dict)
    cvs = [ClaimVerification.model_validate(v) for v in base_case["verifications"].values()]
    alts = {k: ClaimVerification.model_validate(v) for k, v in base_case["alternatives"].items()}
    ok_impl = {
        "resource_tier": "1_in_vitro",
        "overall_evidence_status": "confirmed_in_context",
        "min_readiness_score": 1.0,
        "component_checks": [{"component": "delivery_or_intervention", "evidence_status": "confirmed_in_context"}],
    }
    assert v3_extra.is_human_cellular_claim(cell_card) is True
    r_cell = rules_v4.evaluate(cell_card, cvs, alts, implementation=ok_impl, experiment_text=cell_card.decisive_experiment.span)
    assert r_cell.I == r_cell.raw_I  # no false 0.5x mouse-jump penalty
    assert r_cell.operational_feasibility["system_score"] == 1.0
    assert r_cell.operational_feasibility["duration_score"] == 1.0
    assert r_cell.operational_feasibility["modality_score"] == 0.75  # compound (oral_or_device)
    assert r_cell.feasibility == 0.938

    ex_dict = copy.deepcopy(base_case["card"])
    ex_dict["claim_plain"] = "Restoring the endogenous wound electric field improves re-epithelialization in aged human skin."
    ex_dict["pico"]["population"] = {"taxon": "Homo sapiens", "label": "older adults with delayed skin healing"}
    ex_dict["decisive_experiment"]["system"] = "human"
    ex_dict["decisive_experiment"]["tested_scope"] = "prerequisite"
    ex_dict["decisive_experiment"]["duration_class"] = "weeks"
    ex_dict["decisive_experiment"]["span"] = (
        "Randomize discarded surgical human skin explants from 24 older donors to physiological field or polarity-reversed control. "
        "Include direct muscle stimulation as an active control to isolate neuromuscular transmission."
    )
    ex_card = HypothesisCard.model_validate(ex_dict)
    r_ex = rules_v4.evaluate(ex_card, cvs, alts, implementation={**ok_impl, "resource_tier": "3_human_ex_vivo_or_pilot"}, experiment_text=ex_card.decisive_experiment.span)
    assert v3_extra.is_human_ex_vivo(ex_card) is True
    assert r_ex.operational_feasibility["system_score"] == v3_extra.EX_VIVO_HUMAN_SYSTEM_COST == 0.5
    assert r_ex.operational_feasibility["duration_score"] == 0.5
    assert r_ex.operational_feasibility["modality_score"] == 0.75
    assert r_ex.feasibility == 0.688
    assert r_ex.I == round(r_ex.raw_I * rules_v4.EX_VIVO_PREREQ_I_FACTOR, 4)

    # 3b. Uniform 4-tier modality scale (1.0 / 0.75 / 0.5 / 0.25) differentiates behavioral vs oral vs procedure vs gene/cell
    #     on identical living-human system, duration, and readiness
    def _hum_mod_feas(itype: str, label: str, route: str = "unknown") -> tuple[float, str, float]:
        d = copy.deepcopy(base_case["card"])
        d["decisive_experiment"]["system"] = "human"
        d["decisive_experiment"]["duration_class"] = "months"
        d["pico"]["intervention"] = [{"type": itype, "label": label, "route": route}]
        c_m = HypothesisCard.model_validate(d)
        op = v3_extra.operational_feasibility(c_m, implementation={**ok_impl, "resource_tier": "4_clinical_in_vivo"}, offline_readiness=(1.0, "v4_confirmed_in_context"))
        return op["modality_score"], op["modality_class"], op["score"]

    m_beh, c_beh, f_beh = _hum_mod_feas("behavioural", "adaptive cognitive gaming programme")
    m_oral, c_oral, f_oral = _hum_mod_feas("compound", "metformin", "oral")
    m_proc, c_proc, f_proc = _hum_mod_feas("procedure", "targeted nerve stimulation")
    m_gene, c_gene, f_gene = _hum_mod_feas("gene", "AAV9-hTERT vector", "injection")
    assert (m_beh, c_beh) == (1.0, "non_invasive")
    assert (m_oral, c_oral) == (0.75, "oral_or_device")
    assert (m_proc, c_proc) == (0.5, "invasive_procedure")
    assert (m_gene, c_gene) == (0.25, "gene_or_cell")
    assert f_beh > f_oral > f_proc > f_gene > 0.0

    # 3c. Mechanistic alternative design-weight symmetry: human primary-cell / ex vivo alternatives use the same
    #     mechanistic design scale as mouse alternatives (not 3-6x clinical RCT penalty)
    from hyparena.card.models import EvidenceRecord
    obs_rec = EvidenceRecord(
        source="PubMed", record_id="PMID:77001", design="observational", comparison="between_groups",
        n_total=40, species="human", quote="Baseline membrane tension correlated with YAP.", quote_role="finding",
        effect_class="medium", outcome_match="same", qualifiers_match={"intervention_match": "exact"},
    )
    alt_sym = {"p1": ClaimVerification(id="p1", evidence=[obs_rec])}
    ti_cell = alternatives_v3.trial_informativeness(cell_card, alt_sym)
    mouse_card_sym = HypothesisCard.model_validate({
        **cell_dict,
        "pico": {**cell_dict["pico"], "population": {"taxon": "Mus musculus", "label": "aged mice"}},
        "decisive_experiment": {**cell_dict["decisive_experiment"], "system": "mouse"},
    })
    ti_mouse = alternatives_v3.trial_informativeness(mouse_card_sym, alt_sym)
    assert ti_cell["I_trial"] == ti_mouse["I_trial"]

    # 4. Semantic/concept pool_clusters groups terminology-swapped siblings without merging unrelated topics
    def _mk_card(cid: str, plain: str, interv: str, pop: str, outcome: str) -> HypothesisCard:
        d = copy.deepcopy(base_case["card"])
        d["id"] = cid
        d["claim_plain"] = plain
        d["pico"]["intervention"] = [{"label": interv, "type": "procedure"}]
        d["pico"]["population"] = {"taxon": "Mus musculus", "label": pop}
        d["pico"]["outcome"] = {"metric": outcome}
        d["claims"] = [{"id": "c1", "subject": interv, "relation": "improves_healthspan_in", "object": outcome, "role": "outcome", "link": "outcome"}]
        d["decisive_experiment"]["span"] = plain
        return HypothesisCard.model_validate(d)

    c_cap1 = _mk_card(
        "CAP1",
        "Aged cerebral capillary Kir2.1 initiation failure blunts upstream arteriole dilation.",
        "capillary Kir2.1 activation",
        "aged mouse cerebral microvessels",
        "upstream arteriole dilation",
    )
    c_cap2 = _mk_card(
        "CAP2",
        "Weak endothelial potassium sensing and local hyperpolarization at brain capillaries limits arteriolar dilation.",
        "endothelial light-gated potassium conductance",
        "aged mouse cortical capillary-arteriole preparations",
        "arteriolar dilation",
    )
    c_mus1 = _mk_card(
        "MUS1",
        "Impaired transverse-tubule voltage propagation limits sarcoplasmic reticulum calcium release in aged fast-twitch muscle fibers.",
        "young transverse-tubule voltage waveform replay",
        "aged mouse fast-twitch muscle fibers",
        "cytosolic calcium release",
    )
    c_mus2 = _mk_card(
        "MUS2",
        "Restoring late-train T-tubule spikes rescues cytosolic Ca2+ transient amplitude in isolated fast muscle fibres.",
        "interspike voltage feedback",
        "aged mouse isolated fast muscle fibres",
        "late-train calcium transient amplitude",
    )
    c_cell = _mk_card(
        "CELL",
        "Membrane voltage reversibly restores mechanosensitive YAP nuclear entry in aged human dermal fibroblasts.",
        "resting membrane voltage clamp",
        "aged human dermal fibroblasts",
        "YAP nuclear entry",
    )
    cl = diversity.pool_clusters(
        {"CAP1": c_cap1, "CAP2": c_cap2, "MUS1": c_mus1, "MUS2": c_mus2, "CELL": c_cell},
        {"funding": ["CAP1", "CAP2", "MUS1", "MUS2", "CELL"]},
    )
    member_sets = [set(g["members"]) for g in cl["clusters"]]
    assert {"CAP1", "CAP2"} in member_sets
    assert {"MUS1", "MUS2"} in member_sets
    assert [r["id"] for r in cl["top_distinct"]["funding"]] == ["CAP1", "MUS1", "CELL"]

    # 5. Regression tests for v4.4 recheck bugs:
    #    (a) Short acronym token 'aso' in ai_leverage must not substring-match 'vasodilator';
    #    (b) Explicit novel_contribution outcome claim with biological subject is not moved out of `out` by MAIN_FACTOR.
    from hyparena.novelty import novelty_v34 as nv
    from hyparena.reading import ai_leverage
    from hyparena.scoring import rules_v32

    vaso_card = HypothesisCard.model_validate({
        **base_case["card"],
        "pico": {
            **base_case["card"]["pico"],
            "intervention": [{"type": "gene", "label": "endothelial light-gated K+ channel", "route": "other"}],
        },
        "decisive_experiment": {
            **base_case["card"]["decisive_experiment"],
            "span": "Capillary potassium sensing can initiate a rapid electrical vasodilator signal in pressurized vessels.",
        },
    })
    ai_vaso = ai_leverage.heuristic_ai_leverage(
        vaso_card,
        experiment_text="Capillary potassium sensing can initiate a rapid electrical vasodilator signal in pressurized vessels.",
    )
    assert ai_vaso["ai_role"] == "none"

    apparatus_card = HypothesisCard.model_validate({
        **base_case["card"],
        "pico": {
            **base_case["card"]["pico"],
            "intervention": [{"type": "procedure", "label": "perforated-patch current injection", "route": "other"}],
        },
        "claims": [
            {"id": "c1", "subject": "aging", "relation": "decreases_expression", "object": "endothelial Kir2.1 hyperpolarization", "role": "mechanism", "link": "pathway", "chain_roles": ["mechanism"]},
            {"id": "c2", "subject": "endothelial Kir2.1 hyperpolarization", "relation": "promotes", "object": "upstream arteriolar dilation", "role": "outcome", "link": "outcome", "chain_roles": ["outcome", "novel_contribution"], "primary": True},
        ],
    })
    analog_rec = EvidenceRecord(
        source="PubMed", record_id="PMID:88001", design="animal", comparison="between_groups",
        n_total=24, species="mouse", quote="Kir2.1 rescue restored arteriolar dilation in disease model.",
        quote_role="finding", effect_class="medium", outcome_match="same", relation_to_claim="related",
        qualifiers_match={"intervention_match": "same_class"},
    )
    app_cvs = [ClaimVerification(id="c1", evidence=[analog_rec]), ClaimVerification(id="c2", evidence=[analog_rec])]
    assert nv.novelty(apparatus_card, app_cvs, rules_v32.evaluate(apparatus_card, app_cvs, {}, v36=True)) == "analog"
