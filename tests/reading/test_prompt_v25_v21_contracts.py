"""Tests for versioned prompts verify_claim/v25.j2 and normalize_card/v21.j2 end-to-end contracts."""
from __future__ import annotations

from pathlib import Path
from jinja2 import Template

from hyparena.card.models import (
    Claim,
    ClaimVerification,
    DecisiveExperiment,
    Entity,
    EvidenceRecord,
    HypothesisCard,
)
from hyparena.reading import effect_class, verifier
from hyparena.scoring import record_topology, rules_v5, smooth_v62
from hyparena.tools import pubmed

PROMPTS_DIR = Path(__file__).parents[2] / "hyparena" / "prompts"


def test_prompt_v25_and_v21_templates_render_cleanly():
    v25_src = (PROMPTS_DIR / "verify_claim" / "v25.j2").read_text(encoding="utf-8")
    v21_src = (PROMPTS_DIR / "normalize_card" / "v21.j2").read_text(encoding="utf-8")

    # Ensure previous frozen versions stay untouched
    assert (PROMPTS_DIR / "verify_claim" / "v24.j2").exists()
    assert (PROMPTS_DIR / "normalize_card" / "v20.j2").exists()

    claim = Claim(
        id="c1",
        subject=Entity(label="DrugX", type="intervention"),
        relation="suppresses",
        object=Entity(label="EndpointY", type="outcome"),
        role="outcome",
    )
    rendered_v25 = Template(v25_src).render(
        claim_plain="DrugX suppresses EndpointY",
        population="older adults",
        intervention="DrugX",
        comparator="placebo",
        claim=claim,
        qualifiers="species: human",
        outcome_label="",
        alternative=False,
        competitor=False,
        contrast="",
        negated=False,
        endpoint="healthspan",
        human_healthspan=True,
        abstracts=[{"pmid": "123", "year": "2025", "review": False, "title": "T", "abstract": "A"}],
        history_text="",
    )
    for token in ("result_ref", "ci_low", "ci_high", "ci_scale", "ci_orientation", '"unknown"'):
        assert token in rendered_v25

    rendered_v21 = Template(v21_src).render(
        text="Dasatinib plus Quercetin reduces senescent cell burden in older adults.",
        relations="suppresses, promotes",
        hallmarks="cellular_senescence",
        hint="",
        history_text="",
    )
    assert "premise_necessity" in rendered_v21
    assert "premise_necessity_span" in rendered_v21
    assert "multi-agent combinations" in rendered_v21.lower()


def test_v25_result_ref_and_verbatim_ci_flow_into_v62_candidate(monkeypatch):
    """End-to-end: v25 reader extracts result_ref + verbatim 95% CI (hallucinated CI dropped),
    and v62_candidate uses them directly for topology splitting and strict exclusion."""
    abstract = (
        "In a randomized trial of DrugX vs placebo (n = 240 older adults), "
        "primary endpoint showed SMD = 0.01 (95% CI -0.10 to 0.12, p = 0.85) with no effect; "
        "secondary subgroup showed SMD = -0.20 (95% CI -0.45 to 0.05)."
    )
    # 1. clean_numbers keeps verbatim CI + metadata and drops hallucinated CI
    ok_nums = effect_class.clean_numbers(
        {"smd": "0.01", "ci_low": "-0.10", "ci_high": "0.12", "ci_level": "95%", "ci_scale": "smd", "ci_orientation": "forward"},
        abstract,
    )
    assert ok_nums["ci_low"] == "-0.10" and ok_nums["ci_high"] == "0.12"
    assert (ok_nums["ci_level"], ok_nums["ci_scale"], ok_nums["ci_orientation"]) == ("95%", "smd", "forward")

    hallucinated = effect_class.clean_numbers(
        {"ci_low": "-0.99", "ci_high": "0.99", "ci_level": "95%", "ci_scale": "smd", "ci_orientation": "forward"},
        abstract,
    )
    assert "ci_low" not in hallucinated and "ci_scale" not in hallucinated

    # 2. verifier.verify_claim with template_version="v25" preserves result_ref into fields["result_ref"]
    card = HypothesisCard(
        id="H_V25",
        hypothesis_type="interventional",
        claim_plain="DrugX suppresses EndpointY in older adults",
        claims=[
            Claim(
                id="c0",
                subject=Entity(label="SenescentCells", type="pathway"),
                relation="promotes",
                object=Entity(label="EndpointY", type="outcome"),
                role="premise",
                part="premise",
                chain_roles=["background"],
                source_span="SenescentCells drive EndpointY",
                qualifiers={
                    "premise_necessity": "necessary",
                    "premise_necessity_span": "depends critically on SenescentCells driving EndpointY",
                },
            ),
            Claim(
                id="c1",
                subject=Entity(label="DrugX", type="intervention"),
                relation="suppresses",
                object=Entity(label="EndpointY", type="outcome"),
                role="outcome",
                link="outcome",
                part="chain",
            ),
        ],
        decisive_experiment=DecisiveExperiment(
            design="rct", system="human", control="placebo", n_planned=200, duration_class="months", tested_scope="direct"
        ),
    )

    abs_obj = {"pmid": "55555", "title": "DrugX trial in older adults", "year": "2025", "pubtypes": ["Randomized Controlled Trial"], "abstract": abstract}
    records_payload = [
        {
            "pmid": "55555",
            "result_ref": "primary_endpoint",
            "quote": "primary endpoint showed SMD = 0.01 (95% CI -0.10 to 0.12, p = 0.85) with no effect",
            "quote_role": "finding",
            "stance": "refutes",
            "relation_to_claim": "direct_contradiction",
            "effect": "no_effect",
            "effect_class": "none",
            "effect_reported": "SMD = 0.01 (95% CI -0.10 to 0.12)",
            "effect_numbers": {"smd": "0.01", "ci_low": "-0.10", "ci_high": "0.12", "ci_level": "95%", "ci_scale": "smd", "ci_orientation": "forward"},
            "design": "rct",
            "n_total": 240,
            "n_quote": "n = 240",
            "comparison": "between_groups",
            "outcome_match": "same",
            "intervention_match": "exact",
            "qualifiers_match": {"species": "yes", "population": "yes", "comparator": "yes"},
            "species": "human",
        },
        {
            "pmid": "55555",
            "result_ref": "secondary_subgroup",
            "quote": "secondary subgroup showed SMD = -0.20 (95% CI -0.45 to 0.05)",
            "quote_role": "finding",
            "stance": "neither",
            "relation_to_claim": "related",
            "effect": "no_effect",
            "effect_class": "none",
            "design": "rct",
            "n_total": 240,
            "n_quote": "n = 240",
            "comparison": "between_groups",
            "outcome_match": "narrower",
            "intervention_match": "exact",
            "qualifiers_match": {"species": "yes", "population": "yes", "comparator": "yes"},
            "species": "human",
        },
    ]
    monkeypatch.setattr(pubmed, "search", lambda q, retmax=8, as_of=None: ["55555"])
    monkeypatch.setattr(pubmed, "fetch", lambda ids: {"55555": abs_obj})
    monkeypatch.setattr(verifier, "drugage_records", lambda claim, allowed=None, cid=None: ([], []))
    monkeypatch.setattr(verifier, "ask", lambda *a, **k: ({"records": records_payload}, "fake"))

    cv_c1 = verifier.verify_claim(None, "google", frozenset(), card.claims[1], card, template_version="v25")
    assert cv_c1.counterevidence[0].fields["result_ref"] == "primary_endpoint"
    assert cv_c1.no_stance[0].fields["result_ref"] == "secondary_subgroup"
    assert cv_c1.counterevidence[0].effect_numbers["ci_scale"] == "smd"

    # Two estimates from same PMID with distinct result_ref stay 2 separate units in record_topology
    v = record_topology.view([cv_c1])
    assert len(v.topology.index.units) == 2

    # Auto-extracted verbatim CI + default_margin_smd fires strict exclusion via opt-in rules_v5 policy_id="v62_candidate"
    cv_only_primary = ClaimVerification(id="c1", counterevidence=[cv_c1.counterevidence[0]])
    readings = {
        "c1": {
            "PMID:55555#primary_endpoint": dict(
                fields={k: dict(state="given") for k in ("intervention", "outcome", "species", "population", "comparator")}
            )
        }
    }
    res = rules_v5.evaluate(
        card,
        [cv_only_primary],
        policy_id="v62_candidate",
        readings=readings,
        cfg=smooth_v62.SmoothConfig(default_margin_smd=0.30),
    )
    assert res.gate == "filtered"
    assert res.gate_reason == "refuted_chain"
    assert "default_margin_used:c1" in res.warnings

    # 3. v21 card-level premise_necessity="necessary" on background c0 enables background exclusion automatically
    bg_rec = EvidenceRecord(
        source="PubMed",
        record_id="PMID:66666",
        design="rct",
        n_total=240,
        effect="no_effect",
        effect_class="none",
        effect_reported="SMD = 0.01 (95% CI -0.10 to 0.12)",
        effect_numbers={"ci_low": "-0.10", "ci_high": "0.12", "ci_level": "95%", "ci_scale": "smd", "ci_orientation": "forward"},
        relation_to_claim="direct_contradiction",
        qualifiers_match={"intervention_match": "exact", "species": "yes", "population": "yes", "comparator": "yes"},
        outcome_match="same",
        comparison="between_groups",
        quote="Background trial showed SMD = 0.01 (95% CI -0.10 to 0.12).",
    )
    res_bg = rules_v5.evaluate(
        card,
        [ClaimVerification(id="c0", counterevidence=[bg_rec])],
        policy_id="v62_candidate",
        readings={"c0": {"PMID:66666": dict(fields={k: dict(state="given") for k in ("intervention", "outcome", "species", "population", "comparator")})}},
        cfg=smooth_v62.SmoothConfig(default_margin_smd=0.30),
    )
    assert res_bg.gate == "filtered"
    assert res_bg.gate_reason == "refuted_background"
