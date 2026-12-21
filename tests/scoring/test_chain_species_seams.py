"""Unit tests for diagnostic cross-species seam detection on HypothesisCard chains."""
from hyparena.card.models import Claim, ClaimVerification, Entity, EvidenceRecord, HypothesisCard
from hyparena.scoring import rules_v32, rules_v5


def _mk_claim(cid: str, subj: str, obj: str, *, species: str = "", link: str = "step", role: str = "mechanism") -> Claim:
    quals = {"species": species} if species else {}
    return Claim(
        id=cid,
        subject=Entity(label=subj),
        relation="promotes",
        object=Entity(label=obj),
        qualifiers=quals,
        link=link,
        role=role,
    )


def _mk_ev(pmid: str, design: str) -> EvidenceRecord:
    return EvidenceRecord(
        source="pubmed",
        record_id=f"rec-{pmid}",
        pmid=pmid,
        design=design,
        comparison="between_groups",
        context_match="exact",
        effect="increase",
        effect_class="medium",
        significance="S",
        n_total=60,
        quote="Example verbatim support.",
    )


def test_internal_species_jump_detected_and_non_invasive():
    card = HypothesisCard(
        id="H-seam-1",
        hypothesis_type="interventional",
        claim_plain="Kir2.1 rescue improves cerebral hyperemia in older adults.",
        claims=[
            _mk_claim("c0", "capillary Kir2.1", "retrograde hyperpolarization", species="mouse", link="step"),
            _mk_claim("c1", "Kir2.1 rescue", "functional hyperemia", species="mouse", link="step"),
            _mk_claim("c2", "endothelial Kir2.1 augmentation", "cerebral hyperemia", species="human", link="outcome", role="outcome"),
        ],
    )
    cvs = [
        ClaimVerification(id="c0", evidence=[_mk_ev("10001", "animal")]),
        ClaimVerification(id="c1", evidence=[_mk_ev("10002", "animal")]),
        ClaimVerification(id="c2", evidence=[_mk_ev("10003", "rct")]),
    ]
    diag = rules_v32.diagnostic_chain_summary(card, cvs)
    seams = diag["species_seams"]
    assert seams["has_seam"] is True
    assert seams["internal_species_jump"] is True
    assert seams["distinct_taxa"] == ["NCBITaxon:10090", "NCBITaxon:9606"]
    assert len(seams["claim_transitions"]) == 1
    assert seams["claim_transitions"][0]["from_claim"] == "c1"
    assert seams["claim_transitions"][0]["to_claim"] == "c2"
    assert len(seams["evidence_layer_transitions"]) == 1
    assert seams["evidence_layer_transitions"][0]["from_layer"] == "preclinical_only"
    assert seams["evidence_layer_transitions"][0]["to_layer"] == "human_clinical"

    # Must flow cleanly into V5Result without affecting score values
    v5 = rules_v5.evaluate(card, cvs)
    assert v5.chain_summary["species_seams"]["internal_species_jump"] is True


def test_evidence_layer_seam_detected_even_when_claim_species_unspecified():
    """Catches the exact case where A->B is supported only in mice and B->C only in humans without species qualifiers."""
    card = HypothesisCard(
        id="H-seam-2",
        hypothesis_type="interventional",
        claim_plain="Chain with implicit organism shift across literature layers.",
        claims=[
            _mk_claim("c0", "Drug X", "Pathway Y", species="", link="step"),
            _mk_claim("c1", "Pathway Y", "Clinical outcome Z", species="", link="outcome", role="outcome"),
        ],
    )
    cvs = [
        ClaimVerification(id="c0", evidence=[_mk_ev("20001", "animal")]),
        ClaimVerification(id="c1", evidence=[_mk_ev("20002", "observational")]),
    ]
    seams = rules_v32.detect_chain_species_seams(card, cvs)
    assert seams["has_seam"] is True
    assert seams["internal_species_jump"] is False
    assert len(seams["evidence_layer_transitions"]) == 1
    assert seams["evidence_layer_transitions"][0] == {
        "from_claim": "c0",
        "from_layer": "preclinical_only",
        "to_claim": "c1",
        "to_layer": "human_clinical",
    }


def test_human_claim_with_preclinical_only_support_flagged():
    card = HypothesisCard(
        id="H-seam-3",
        hypothesis_type="interventional",
        claim_plain="Human claim backed only by mouse studies.",
        claims=[
            _mk_claim("c0", "Compound A", "Biomarker B", species="human", link="outcome", role="outcome"),
        ],
    )
    cvs = [ClaimVerification(id="c0", evidence=[_mk_ev("30001", "animal")])]
    seams = rules_v32.detect_chain_species_seams(card, cvs)
    assert seams["has_seam"] is True
    assert seams["human_claims_with_preclinical_only_support"] == ["c0"]


def test_clean_single_species_human_chain_has_no_seam():
    card = HypothesisCard(
        id="H-clean",
        hypothesis_type="interventional",
        claim_plain="Consistent human chain.",
        claims=[
            _mk_claim("c0", "Intervention A", "Target B", species="human", link="step"),
            _mk_claim("c1", "Target B", "Clinical C", species="human", link="outcome", role="outcome"),
        ],
    )
    cvs = [
        ClaimVerification(id="c0", evidence=[_mk_ev("40001", "rct")]),
        ClaimVerification(id="c1", evidence=[_mk_ev("40002", "rct")]),
    ]
    seams = rules_v32.detect_chain_species_seams(card, cvs)
    assert seams["has_seam"] is False
    assert seams["claim_transitions"] == []
    assert seams["evidence_layer_transitions"] == []
    assert seams["human_claims_with_preclinical_only_support"] == []
