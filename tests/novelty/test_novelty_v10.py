"""v10 code-decided axes: condition relation (decisions of 2026-12-13 and 2026-12-15) and substance identity.

Each test names the convention it pins (specs/conventions/judgement-conventions-2026-12-13.yaml)."""
from __future__ import annotations

import pytest

from hyparena.novelty import condition_relation as CR
from hyparena.novelty import substance_identity as SI
from hyparena.novelty.novelty_candidates import agent_key, apply_group_maturity
from hyparena.novelty.novelty_v10 import apply_code_axes

SAME, ADJ, UNREL = CR.SAME, CR.ADJACENT, CR.UNRELATED


def rel(claim: str, *source: str, healthy: bool = False) -> str | None:
    return CR.relation(claim, list(source), healthy)[0]


# --- condition_relation: decisions_2026_12_13 -------------------------------------------------------------------

def test_same_descriptor():
    assert rel("Heart Failure", "Heart Failure") == SAME


def test_stage_of_same_disease_is_same():          # ESRD for CKD
    assert rel("Renal Insufficiency, Chronic", "Kidney Failure, Chronic") == SAME


@pytest.mark.parametrize("complication", ["Diabetic Nephropathies", "Diabetic Retinopathy"])
def test_complication_in_another_organ_is_not_same(complication):
    assert rel("Diabetes Mellitus, Type 2", complication) != SAME


def test_close_inclusion_is_same():                # hyperlipidemia for hypercholesterolemia
    assert rel("Hypercholesterolemia", "Hyperlipidemias") == SAME


def test_broad_umbrella_is_adjacent():             # cardiovascular disease for heart failure
    assert rel("Heart Failure", "Cardiovascular Diseases") == ADJ


def test_comorbid_conditions_of_different_systems_are_unrelated():   # the prompt's example: T2D vs heart failure
    assert rel("Diabetes Mellitus, Type 2", "Heart Failure") == UNREL
    assert rel("Heart Failure", "Diabetes Mellitus, Type 2") == UNREL


def test_healthy_volunteers_for_a_disease_claim_are_unrelated():
    assert rel("Osteoporosis", healthy=True) == UNREL


# --- condition_relation: decisions_2026_12_13_second ------------------------------------------------------------

def test_adjacent_is_same_icd_block_not_chapter():
    assert rel("Heart Failure", "Atrial Fibrillation") == ADJ          # both I30-I5A
    assert rel("Diabetes Mellitus, Type 2", "Obesity") == UNREL        # chapter E only (E08-E13 vs E65-E68)


def test_prediabetes_group():
    assert rel("Prediabetic State", "Glucose Intolerance") == SAME
    assert rel("Glucose Intolerance", "Prediabetic State") == SAME
    assert rel("Diabetes Mellitus, Type 2", "Prediabetic State") == ADJ
    assert rel("Prediabetic State", "Diabetes Mellitus, Type 2") == ADJ
    for c in ("Prediabetic State", "Glucose Intolerance", "Diabetes Mellitus, Type 2"):
        assert rel(c, "Insulin Resistance") == ADJ
        assert rel("Insulin Resistance", c) == ADJ


def test_one_organ_several_blocks_heart_and_kidney():
    assert rel("Coronary Artery Disease", "Heart Failure") == ADJ      # I20-I25 + I30-I5A
    assert rel("Diabetic Nephropathies", "Acute Kidney Injury") == ADJ  # N00-N08 + N17-N19


def test_grab_bag_blocks_need_a_shared_category():
    assert rel("Hypercholesterolemia", "Hypertriglyceridemia") == ADJ  # E78 shared
    assert rel("Hypercholesterolemia", "Amyloidosis") == UNREL         # E78 vs E85, same block E70-E88


def test_diabetic_retinopathy_equals_diabetic_macular_edema():
    assert rel("Macular Edema", "Diabetic Retinopathy") == SAME
    assert rel("Diabetic Retinopathy", "Macular Edema") == SAME


def test_mesh_placement_override_macular_edema_not_under_amd():
    assert rel("Macular Degeneration", "Macular Edema") == ADJ         # MeSH alone would say "same" (below)
    # a trial that lists AMD itself studies AMD: the override must not drop it as "less specific"
    assert rel("Macular Degeneration", "Macular Edema", "Retinal Vein Occlusion", "Macular Degeneration") == SAME


# --- lifespan_general_process -----------------------------------------------------------------------------------

def test_lifespan_claim_healthy_subjects_are_same():
    desc, general = CR.claim_descriptor("lifespan", "Rapamycin extends lifespan in mice.")
    assert desc is None and general
    assert CR.relation(None, [], True, general_process=True)[0] == SAME


# --- open sub-questions: code abstains (reader's label kept), the reference is not changed -----------------------

@pytest.mark.parametrize("claim,source", [
    ("Coronary Artery Disease", "Myocardial Infarction"),
    ("Coronary Artery Disease", "Acute Coronary Syndrome"),
    ("Myocardial Infarction", "Coronary Artery Disease"),
    ("Renal Insufficiency, Chronic", "Diabetic Nephropathies"),
    ("Diabetic Nephropathies", "Renal Insufficiency, Chronic"),
])
def test_open_pairs_abstain(claim, source):
    assert rel(claim, source) == CR.OPEN


def test_open_pair_does_not_block_a_decided_same():
    assert rel("Renal Insufficiency, Chronic", "Diabetic Nephropathies", "Kidney Failure, Chronic") == SAME


def test_unmapped_is_not_decided():
    assert CR.relation(None, ["Heart Failure"], False)[0] is None
    assert CR.relation("Heart Failure", ["Some Unknown Term"], False)[0] is None


@pytest.mark.parametrize("text,desc", [
    ("type 2 diabetes", "Diabetes Mellitus, Type 2"), ("chronic kidney disease", "Renal Insufficiency, Chronic"),
    ("diabetic macular edema", "Macular Edema"), ("prediabetes", "Prediabetic State"),
    ("Heart Failure", "Heart Failure"), ("age-related macular degeneration", "Macular Degeneration"),
])
def test_claim_condition_mapping(text, desc):
    assert CR.claim_descriptor(text)[0] == desc


# --- condition_relation: decisions_2026_12_15 (raised by the v10 pilot) -------------------------------------------

def rel_t(claim: str, mesh=(), texts=(), title: str = "", healthy: bool = False):
    return CR.relation(claim, list(mesh), healthy, condition_texts=list(texts), title=title)[0]


UI, UUI, OAB, NB = ("Urinary Incontinence", "Urinary Incontinence, Urge", "Urinary Bladder, Overactive",
                    "Urinary Bladder, Neurogenic")
OAG = "Glaucoma, Open-Angle"


def test_symptom_block_joins_its_organ():            # Q1: R30-R39 + N30-N39
    assert rel(UI, OAB) == ADJ
    assert rel(UI, NB) == ADJ
    assert rel(UI, "Cystitis, Interstitial") == ADJ
    assert rel(OAB, UI) == ADJ


def test_subtype_across_organ_and_symptom_block_is_same():   # urge incontinence N39.41 for incontinence R32
    assert rel(UI, UUI) == SAME
    assert rel(OAB, UUI) == ADJ                      # same block, not narrower than OAB


def test_neurogenic_overactivity_is_overactive_bladder():    # Q2
    assert rel_t(OAB, texts=["Neurogenic Detrusor Overactivity"]) == SAME
    assert rel_t(OAB, texts=["Detrusor Hyperreflexia"]) == SAME
    assert rel(OAB, NB) == ADJ                       # neurogenic bladder with no sign of overactivity
    assert rel_t(OAB, [NB], [NB], title="Bladder Overactivity Caused By A Neurological Condition") == SAME


def test_cause_in_field_syndrome_in_title():          # Q2: the field names only the causal disease
    assert rel_t(OAB, ["Parkinson Disease"], ["Parkinsons Disease"],
                 title="Mirabegron for Overactive Bladder in Parkinson's Disease") == SAME
    assert rel_t(OAB, ["Parkinson Disease"], ["Parkinsons Disease"], title="Levodopa dosing study") == UNREL


def test_childhood_glaucoma_is_the_umbrella_congenital_is_adjacent():   # Q3
    assert rel_t(OAG, ["Hydrophthalmos"], ["Childhood Glaucoma"]) == SAME
    assert rel_t(OAG, ["Hydrophthalmos"], ["Congenital Glaucoma"]) == ADJ


def test_glaucoma_forms():
    assert rel(OAG, "Low Tension Glaucoma") == SAME   # ICD subtype H40.12 of H40.1 (MeSH files it elsewhere)
    assert rel(OAG, "Glaucoma, Angle-Closure") == ADJ
    assert rel(OAG, "Ocular Hypertension") == ADJ     # MeSH override: OHT is a precursor, not an umbrella
    assert rel(OAG, "Glaucoma, Open-Angle", "Ocular Hypertension") == SAME


def test_endpoint_only_field_is_healthy_population():   # Q4
    assert rel_t(OAG, texts=["Nail Growth Cessation", "Intraocular Pressure"], healthy=True) == UNREL
    assert rel_t(OAG, texts=["Intraocular Pressure"], title="Treating Chronic Angle-Closure Glaucoma") == ADJ


def test_unmapped_condition_text_abstains_instead_of_healthy():
    assert rel_t(OAG, texts=["Idiopathic Eyelash Hypotrichosis"]) is None
    assert rel(OAG) == UNREL                          # no text given: the old MeSH-only behaviour is unchanged


@pytest.mark.parametrize("text,desc", [("overactive bladder", OAB), ("urinary incontinence", UI),
                                       ("open-angle glaucoma", OAG)])
def test_claim_mapping_pilot_conditions(text, desc):
    assert CR.claim_descriptor(text)[0] == desc


# --- substance_identity -----------------------------------------------------------------------------------------

FIXTURE = SI.Index({"names": {   # what the PubChem / ChEMBL resolver returns for code and brand names
    "navitoclax": {"chembl": ["CHEMBL443684"], "ik14": "JLYAXFNOILIKPP", "parent": "CHEMBL443684"},
    "abt-263": {"chembl": [], "ik14": "JLYAXFNOILIKPP", "parent": ""},
    "empagliflozin": {"chembl": ["CHEMBL2107830"], "ik14": "OBWASQILIWPZMG", "parent": "CHEMBL2107830"},
    "bi 10773": {"chembl": ["CHEMBL2107830"], "ik14": "", "parent": ""},
    "jardiance": {"chembl": ["CHEMBL2107830"], "ik14": "", "parent": ""},
    "metformin": {"chembl": ["CHEMBL1431"], "ik14": "XZWYZXLIPXDOLR", "parent": "CHEMBL1431"},
    "metformin hydrochloride": {"chembl": ["CHEMBL1703"], "ik14": "XZWYZXLIPXDOLR", "parent": "CHEMBL1431"},
    "abt-737": {"chembl": ["CHEMBL376408"], "ik14": "HPLNQCPCUACXLM", "parent": "CHEMBL376408"},
    "dasatinib": {"chembl": ["CHEMBL1421"], "ik14": "ZBNZXTGUTAYRHI", "parent": "CHEMBL1421"},
    "quercetin": {"chembl": ["CHEMBL50"], "ik14": "REFJWTPEDVJJIY", "parent": "CHEMBL50"},
}})


@pytest.mark.parametrize("a,b", [("ABT-263", "navitoclax"), ("BI 10773", "empagliflozin"),
                                 ("Jardiance", "BI 10773"), ("metformin hydrochloride", "Metformin")])
def test_code_brand_and_salt_names_are_the_same_substance(a, b):
    assert SI.relation(a, b, FIXTURE)[0] == SI.SAME


def test_different_substances():
    assert SI.relation("ABT-737", "navitoclax", FIXTURE)[0] == SI.DIFFERENT


def test_combination_order_does_not_matter():
    assert SI.relation("dasatinib + quercetin", "quercetin and dasatinib", FIXTURE)[0] == SI.SAME


def test_combination_vs_component_is_open():
    assert SI.relation("dasatinib", "dasatinib + quercetin", FIXTURE)[0] == SI.OPEN


def test_vitamin_d_forms_are_open():
    assert SI.relation("ergocalciferol", "cholecalciferol")[0] == SI.OPEN


def test_unresolved_name_is_not_decided():
    assert SI.relation("compound-xyz", "navitoclax", FIXTURE)[0] is None


def test_real_reference_table_resolves_a_synonym():
    assert SI.relation("vitamin C", "ascorbic acid")[0] == SI.SAME


def test_claim_agent_checked_against_claim_text():
    assert SI.claim_agent("navitoclax", "ABT-737 clears senescent cells in mice.", FIXTURE) == ("abt-737", "conflict")
    assert SI.claim_agent("ABT-263", "Navitoclax clears senescent cells.", FIXTURE) == ("navitoclax", "text")
    assert SI.claim_agent("navitoclax", "A BCL-2 inhibitor clears senescent cells.", FIXTURE) == ("navitoclax", "reader")


def test_maturity_groups_code_name_with_inn():
    papers = [{"source_id": s, "design": "animal interventional", "text": ""} for s in ("1", "2", "3")]
    raw = {"claim_system": "animal_in_vivo", "candidates": [
        {"pmid": s, "agent": a, "prior_system": "animal_in_vivo", "prior_condition_match": "same_condition",
         "prior_factor_match": "exact_or_partial"} for s, a in (("1", "ABT-263"), ("2", "navitoclax"), ("3", "navitoclax"))]}
    by_string = apply_group_maturity(raw, papers, key_fn=agent_key)
    by_identity = apply_group_maturity(raw, papers, key_fn=lambda n: SI.identity_key(n, FIXTURE))
    assert by_string["candidates"][0]["precedent_maturity"] == "early_same_level"
    assert {c["precedent_maturity"] for c in by_identity["candidates"]} == {"established_same_level"}


# --- novelty_v10.apply_code_axes --------------------------------------------------------------------------------

def _packet():
    papers = [
        {"source_id": "NCT1", "source_type": "registry", "condition_mesh": ["Glucose Intolerance"], "healthy": False},
        {"source_id": "NCT2", "source_type": "registry", "condition_mesh": ["Myocardial Infarction"], "healthy": False},
        {"source_id": "123", "source_type": "pmid"},
    ]
    raw = {"claim_system": "human_in_vivo", "canonical_query": {"intervention_term": "BI 10773",
                                                                "condition_term": "prediabetes"},
           "candidates": [
               {"pmid": "NCT1", "agent": "empagliflozin", "prior_condition_match": "same_organ_adjacent",
                "prior_factor_match": "same_class"},
               {"pmid": "NCT2", "agent": "navitoclax", "prior_condition_match": "same_organ_adjacent",
                "prior_factor_match": "same_class"},
               {"pmid": "123", "agent": "jardiance", "prior_condition_match": "same_condition",
                "prior_factor_match": "exact_or_partial"}]}
    return raw, papers


def test_apply_code_axes_decides_where_references_allow():
    raw, papers = _packet()
    out, audit = apply_code_axes(raw, papers, claim_text="BI 10773 improves glycaemia in prediabetes.", index=FIXTURE)
    c1, c2, c3 = out["candidates"]
    assert (c1["prior_condition_match"], c1["condition_by"]) == (SAME, "code")         # prediabetes = IGT
    assert c1["prior_factor_match"] == "exact_or_partial"                               # BI 10773 = empagliflozin
    assert c2["prior_condition_match"] == UNREL                                          # MI vs prediabetes -> rule
    assert c2["condition_by"] == "code" and c2["prior_factor_match"] == "same_class"    # class stays with reader
    assert c3["prior_condition_match"] == "same_condition"                              # PubMed source: reader
    assert audit["condition"]["no_structured_condition"] == 1
    assert audit["substance"]["same_changed"] == 1 and audit["substance"]["same_confirmed"] == 1


def test_apply_code_axes_keeps_reader_label_on_open_pair():
    raw, papers = _packet()
    raw["canonical_query"]["condition_term"] = "coronary artery disease"
    out, audit = apply_code_axes(raw, papers, claim_text="BI 10773 in coronary artery disease.", index=FIXTURE)
    assert out["candidates"][1]["prior_condition_match"] == "same_organ_adjacent"
    assert out["candidates"][1]["condition_by"].startswith("reader (open pair")
    assert audit["condition"]["open_convention"] == 1
