from collections import Counter
from itertools import combinations

import pytest

from scripts.argon import generation_tasks as generation_argon_alias
from scripts.evolution import generation_tasks as generation
from scripts.calibration import judge_components as judge
from scripts.evolution.generate_sol_pilot import request_body

T = "2026-11-27"


def test_v6_scope_and_literature_policy():
    scope = "Focus on human skeletal muscle.\nFrame claims at the tissue level."
    a = generation.build_v6("a6", T, scope=scope, write=False)
    bs = generation.build_v6("bs6", T, scope=scope, write=False)
    assert bs["instructions"][:4] == a["instructions"][:4]
    assert bs["instructions"][-1] == a["instructions"][-1]
    assert "human skeletal muscle. Frame claims" in a["instructions"][0]
    assert set(a["answer_format"]["hypotheses"][0]) == {"id", "claim", "rationale", "experiment"}
    assert "card" in bs["answer_format"]["hypotheses"][0]
    assert "tools" not in request_body(bs)
    assert "Cite only" not in request_body(bs)["input"]
    assert "tools" in request_body(generation.build_v5("bs5", T, write=False))


def test_v6_novelty_points_to_existing_claims():
    card = {
        "claim_scope": "tissue", "intervention": "loading",
        "claims": [
            {"id": "c1", "statement": "a mechanism", "role": "mechanism"},
            {"id": "c2", "statement": "an outcome", "role": "outcome"},
        ],
        "new_contribution": {"known_baseline": "an established finding", "claim_ids": ["c2"]},
        "decisive_experiment": {"system": "tissue", "comparison": "A vs B", "measurement": "force",
                                "strongest_alternative": ""},
    }
    row = {"id": "BS61", "claim": "example", "rationale": "example", "experiment": "example", "card": card}
    answer = {"hypotheses": [row]}
    assert not generation._v6_format_problems("bs6", answer, 1)
    card["new_contribution"]["claim_ids"] = ["c9"]
    assert "claim_ids" in generation._v6_format_problems("bs6", answer, 1)[0]


def test_raw_judge_v4_joins_and_reconciles_190_pairs():
    ids = [f"H{i:02}" for i in range(1, 21)]
    pairs, reversed_pairs, replies = [], [], []
    for i, (a, b) in enumerate(combinations(ids, 2), 1):
        pair_id = f"P{i:03}"
        pairs.append({"pair_id": pair_id, "hypothesis_ids": [a, b]})
        reversed_pairs.append({"pair_id": pair_id, "hypothesis_ids": [b, a]})
        replies.append({"pair_id": pair_id, "criteria": {
            name: {"preferred": a if j < 3 else b, "reason": "example"}
            for j, name in enumerate(judge.CRITERIA)
        }, "tiebreak": None})
    raw = {"judgements": replies}
    with pytest.raises(ValueError, match="supply --pairs"):
        judge.aggregate_judge(raw)
    with pytest.raises(ValueError, match="P190"):
        judge.bind_judgements({"judgements": replies[:-1]}, {"pairs": pairs})
    fwd = judge.bind_judgements(raw, {"pairs": pairs})
    rev = judge.bind_judgements(raw, {"pairs": reversed_pairs})
    with pytest.raises(ValueError, match="must swap"):
        judge.reconcile_judgements(fwd, fwd)
    summary = judge.aggregate_judge(judge.reconcile_judgements(fwd, rev))
    assert (summary["n_hypotheses"], summary["n_pairs"]) == (20, 190)
    assert Counter(row["resolved_criteria"] for row in summary["pairs"]) == {4: 190}
    first = summary["pairs"][0]
    assert (first["score_a"], first["score_b"], first["sum_winner"]) == (3.0, 1.0, "H01")


def test_v7_is_universal_and_combines_n_rigor_diversity_and_card_checks():
    scope = "Use human skeletal muscle."
    a7 = generation.build_v7("a7", T, scope=scope, write=False)
    bs7 = generation.build_v7("bs7", T, scope=scope, write=False)
    assert bs7["instructions"][:4] == a7["instructions"][:4]
    assert bs7["instructions"][-1] == a7["instructions"][-1]
    assert "Use human skeletal muscle." in a7["instructions"][0]

    # Universal open-scope guarantee: no hardcoded species or ban on ex vivo/cellular systems in base prompt
    open_a7 = generation.build_v7("a7", T, write=False)
    joined = " ".join(open_a7["instructions"]).lower()
    assert "living organism" not in joined and "aged mammals" not in joined and "in vivo humans" not in joined

    # Diversity & decision-value requirements
    assert "experimental template" in open_a7["instructions"][1]
    assert "no two may share the same organ or system" in open_a7["instructions"][1]

    # Combined experiment rigor (original v7 N/exploratory/step-check + MDE/randomization/blinding/specificity)
    experiment = open_a7["instructions"][2]
    assert "independent experimental unit" in experiment
    assert "planned sample size" in experiment
    assert "whether exploratory or confirmatory" in experiment
    assert "most likely to make the result inconclusive" in experiment
    assert "failure of the test from evidence against the claim" in experiment
    assert "randomization" in experiment and "blinding" in experiment
    assert "MDE" in experiment and "specificity check" in experiment
    assert "tools" not in request_body(open_a7) and "tools" not in request_body(bs7)

    card = {
        "claim_scope": "aged mouse cortical tissue", "intervention": "selective channel modulator",
        "unresolved_problem": "Unclear whether impaired coupling reflects reduced channel density or gating.",
        "claims": [
            {"id": "c1", "statement": "Channel gating shifts with age", "role": "premise"},
            {"id": "c2", "statement": "Modulator restores conductance", "role": "mechanism"},
            {"id": "c3", "statement": "Modulator restores propagation velocity", "role": "outcome"},
        ],
        "new_contribution": {"known_baseline": "Conductance declines with age", "claim_ids": ["c2", "c3"]},
        "decisive_experiment": {
            "system": "ex vivo tissue from independent donors", "comparison": "modulator vs vehicle", "measurement": "propagation velocity",
            "independent_unit_and_n": "independent animal donors, n=18 per arm",
            "randomization_and_blinding": "balanced allocation by donor, blinded analysis",
            "mde_justification": "80% power for 20% velocity restoration",
            "specificity_and_engagement_check": "direct conductance readout + inactive stereoisomer control",
            "strongest_alternative": "nonspecific osmotic or viability drift",
            "null_interpretation": "if conductance is restored without velocity recovery, refutes causal link",
        },
    }
    row = {"id": "BS71", "claim": "example", "rationale": "example", "experiment": "example", "card": card}
    assert not generation._v6_format_problems("bs7", {"hypotheses": [row]}, 1)
    card["decisive_experiment"]["randomization_and_blinding"] = ""
    assert "randomization_and_blinding" in generation._v6_format_problems("bs7", {"hypotheses": [row]}, 1)[0]


def test_v8_dictionary_task_spec_and_general_science_base():
    from scripts.evolution.generate_sol_pilot import PILOTS

    assert "v5-v8" in PILOTS and "v7-v8" in PILOTS

    # 1. Non-biomedical single-hypothesis spec (n=1 automatically omits batch_diversity)
    phys_spec = {
        "n": 1,
        "cutoff": T,
        "domain": "condensed matter physics",
        "topic": "interlayer exciton condensation in twisted transition-metal dichalcogenides",
        "batch_diversity": "Should be omitted when n == 1",
    }
    a8_phys = generation.build_v8("a8", task_spec=phys_spec, write=False)
    bs8_phys = generation.build_v8("bs8", task_spec=phys_spec, write=False)
    assert a8_phys["n"] == 1 and a8_phys["T"] == T
    assert "batch_diversity" not in a8_phys["task_spec"]
    assert "batch" not in a8_phys["instructions"][0].lower()
    assert bs8_phys["instructions"][:4] == a8_phys["instructions"][:4]
    assert bs8_phys["instructions"][-1] == a8_phys["instructions"][-1]
    assert "tools" not in request_body(a8_phys) and "tools" not in request_body(bs8_phys)

    # 2. Universal base check: no biomedical/clinical lock-in, no conservative grounding bias, no batch hardcoding
    base_only = " ".join(a8_phys["instructions"][1:]).lower()
    for forbidden in ("organ", "molecular target", "older adults", "placebo", "ex vivo", "pmid", "n_per_contrast", "well-established", "across the batch"):
        assert forbidden not in base_only
    assert "clearly distinguish what is already supported" in base_only
    assert "state clearly what must be built or qualified first" in base_only
    assert "controls and bias safeguards appropriate to the study type" in base_only

    # 3. Domain-specific ageing/bioelectricity preset renders exclusions and batch_diversity cleanly
    bio_spec = {**generation.V8_AGEING_BIOELECTRIC_SPEC, "cutoff": T}
    a8_bio = generation.build_v8("a8", task_spec=bio_spec, write=False)
    assert a8_bio["n"] == 5
    assert "ex vivo tissue preparations" in a8_bio["instructions"][0]
    assert "genuinely distinct across the batch" in a8_bio["instructions"][0]

    # 4. Unknown task_spec key is rejected
    with pytest.raises(ValueError, match="unknown task_spec keys"):
        generation.build_v8("a8", task_spec={"n": 1, "cutoff": T, "topic": "x", "bogus": 1}, write=False)

    # 5. BS8 card validation
    card_v8 = {
        "claim_scope": "twisted WSe2/MoSe2 heterobilayer at 4 K",
        "factor_or_intervention": "electric-field tuning of interlayer dipole alignment",
        "unresolved_problem": "Whether coherence loss is driven by disorder pinning or phonon scattering.",
        "scientific_or_practical_impact": "Establishes the dominant decoherence channel limiting room-temperature excitonic devices.",
        "claims": [
            {"id": "c1", "statement": "Disorder pinning dominates below 10 K", "role": "premise"},
            {"id": "c2", "statement": "Electrostatic screening suppresses pinning", "role": "mechanism"},
            {"id": "c3", "statement": "Interferometric coherence length doubles under screening", "role": "outcome"},
        ],
        "new_contribution": {"known_baseline": "Interlayer excitons form at low temperature", "claim_ids": ["c2", "c3"]},
        "decisive_test": {
            "system": "encapsulated heterobilayer devices across independent fabrications",
            "comparison": "screened vs unscreened gate geometry at matched exciton density",
            "measurement": "spatial interferometric fringe visibility",
            "replication_unit_and_precision": "12 independently fabricated devices per geometry; powered for 30% visibility shift",
            "controls_and_safeguards": "matched gate dielectric thickness, blind automated fringe fitting, temperature sweep baseline",
            "prerequisite_tool_or_step_check": "independent density calibration via photoluminescence shift before interferometry",
            "strongest_alternative": "heating-induced density mismatch between gate geometries",
            "null_interpretation": "if density is matched and visibility is unchanged, rules out electrostatic pinning as primary bottleneck",
        },
    }
    row_v8 = {"id": "BS81", "claim": "example", "rationale": "example", "experiment": "example", "card": card_v8}
    assert not generation._v6_format_problems("bs8", {"hypotheses": [row_v8]}, 1)
    card_v8["decisive_test"]["controls_and_safeguards"] = ""
    assert "controls_and_safeguards" in generation._v6_format_problems("bs8", {"hypotheses": [row_v8]}, 1)[0]


def test_v9_smoothed_readiness_search_and_general_science_base():
    from scripts.evolution.generate_sol_pilot import PILOTS

    assert generation_argon_alias is generation
    assert "v5-v9" in PILOTS and "v8-v9" in PILOTS

    phys_spec = {
        "n": 1,
        "cutoff": T,
        "domain": "condensed matter physics",
        "topic": "interlayer exciton condensation in twisted transition-metal dichalcogenides",
        "batch_diversity": "Should be omitted when n == 1",
    }
    a9_phys = generation.build_v9("a9", task_spec=phys_spec, write=False)
    bs9_phys = generation.build_v9("bs9", task_spec=phys_spec, write=False)
    assert a9_phys["n"] == 1 and a9_phys["T"] == T
    assert "batch_diversity" not in a9_phys["task_spec"]
    assert "experiment_context" not in a9_phys["task_spec"]
    assert bs9_phys["instructions"][:4] == a9_phys["instructions"][:4]
    assert bs9_phys["instructions"][-1] == a9_phys["instructions"][-1]
    assert "tools" not in request_body(a9_phys)
    assert request_body(a9_phys, web_search=True)["tools"] == [{"type": "web_search"}]
    assert "pmid" not in request_body(a9_phys, web_search=True)["input"].lower()

    base_only = " ".join(a9_phys["instructions"][1:]).lower()
    for forbidden in ("organ", "molecular target", "older adults", "placebo", "ex vivo", "pmid", "n_per_contrast", "well-established", "across the batch", "at most two"):
        assert forbidden not in base_only
    assert "coherent chain of support" in base_only
    assert "differential data pattern" in base_only
    assert "when external search or literature access is available" in base_only

    # Ageing preset carries experiment_context cleanly inside task_spec
    bio_spec = {**generation.V9_AGEING_BIOELECTRIC_SPEC, "cutoff": T}
    a9_bio = generation.build_v9("a9", task_spec=bio_spec, write=False)
    assert "experiment_context" in a9_bio["task_spec"]
    assert "Experiment context:" in a9_bio["instructions"][0]

    # BS9 method-explicit instructions and card schema
    bs_extra = " ".join(bs9_phys["instructions"][4:-1]).lower()
    assert "supporting" in bs_extra and "critical" in bs_extra
    assert "empirically plausible" in bs_extra
    assert "feasibility_and_safety" in bs_extra

    card_v9 = {
        "claim_scope": "twisted WSe2/MoSe2 heterobilayer at 4 K",
        "factor_or_intervention": "electric-field tuning of interlayer dipole alignment",
        "unresolved_problem": "Whether coherence loss is driven by disorder pinning or phonon scattering.",
        "scientific_or_practical_impact": "Establishes the dominant decoherence channel limiting room-temperature excitonic devices.",
        "claims": [
            {"id": "c1", "statement": "Interlayer excitons form below 10 K in encapsulated heterobilayers", "role": "premise", "importance": "supporting"},
            {"id": "c2", "statement": "Electrostatic screening suppresses disorder pinning", "role": "mechanism", "importance": "critical"},
            {"id": "c3", "statement": "Interferometric coherence length doubles under screening", "role": "outcome", "importance": "critical"},
        ],
        "new_contribution": {"known_baseline": "Interlayer excitons form at low temperature", "claim_ids": ["c2", "c3"]},
        "alternatives": [
            {
                "explanation": "Heating-induced exciton density mismatch between gate geometries mimics coherence change",
                "empirical_basis": "Prior PL studies show linewidth and coherence scale strongly with exciton density above 1e11 cm^-2",
                "how_test_discriminates": "Density-matched sweeps separate screening-dependent coherence gain at fixed PL energy shift from density-driven broadening",
            }
        ],
        "decisive_test": {
            "system": "encapsulated heterobilayer devices across independent fabrications",
            "comparison_and_parameters": "screened vs unscreened dual-gate geometry at matched exciton density (1e10–5e10 cm^-2, 4 K)",
            "measurement_and_horizon": "spatial interferometric fringe visibility across 0–5 um path delay during steady-state excitation",
            "replication_unit_and_precision": "12 independently fabricated devices per geometry; powered for 30% visibility shift",
            "controls_and_safeguards": "matched gate dielectric thickness, blind automated fringe fitting, temperature sweep baseline",
            "key_step_and_specificity_check": "independent density calibration via PL energy shift plus control dielectric without screening layer",
            "null_interpretation": "if density is matched and visibility is unchanged, rules out electrostatic pinning as primary bottleneck",
        },
        "feasibility_and_safety": {
            "resources_and_scale": "24 exfoliated hBN-encapsulated devices; standard 4 K optical cryostat and Mach-Zehnder interferometer over 3 months",
            "operational_readiness_by_T": "all fabrication, dual-gate biasing, and PL-calibrated interferometry steps are standard in existing TMD labs by T",
            "risks_and_safeguards": "low-power CW laser (<10 uW) with enclosed beam path and standard laser/cryogen lab safety",
        },
    }
    row_v9 = {"id": "BS91", "claim": "example", "rationale": "example", "experiment": "example", "card": card_v9}
    assert not generation._v6_format_problems("bs9", {"hypotheses": [row_v9]}, 1)
    card_v9["feasibility_and_safety"]["risks_and_safeguards"] = ""
    assert "risks_and_safeguards" in generation._v6_format_problems("bs9", {"hypotheses": [row_v9]}, 1)[0]
    card_v9["feasibility_and_safety"]["risks_and_safeguards"] = "standard laser safety"
    card_v9["alternatives"] = []
    assert "alternatives" in generation._v6_format_problems("bs9", {"hypotheses": [row_v9]}, 1)[0]
