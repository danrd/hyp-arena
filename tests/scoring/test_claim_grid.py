from scripts.validation import claim_grid as G


def test_expected_rules():
    assert G.expected("exact", "same", "same_positive", "match", "unstated", "finding")[0] == "direct_support"
    assert G.expected("synonym", "same", "same_negative", "null", "same", "finding")[0] == "direct_contradiction"
    assert G.expected("exact", "other", "same_positive", "match", "unstated", "finding")[0] == "related"
    assert G.expected("exact", "same", "same_positive", "match", "other", "finding")[0] == "related"
    assert G.expected("analog", "same", "same_positive", "match", "unstated", "finding")[0] == "related"
    assert G.expected("unrelated", "same", "other", "null", "unstated", "finding")[0] == "irrelevant"
    assert "direct_support" in G.expected("exact", "same", "same_positive", "match", "unstated", "background")[2]


def test_build_is_deterministic_and_unique():
    a, b = G.build(), G.build()
    assert a == b
    assert len({c["case_id"] for c in a}) == len(a)
    assert all(c["claim_text"].startswith(G.DRUG) for c in a)
    perfect = [{"case_id": c["case_id"], "relation_to_claim": c["expected_relation"]} for c in a]
    s = G.score(a, perfect)
    assert s["all=all"]["exact"] == 1.0 and s["all=all"]["forbidden"] == 0.0


def test_unrelated_intervention_guards_in_verifier():
    """Verify production `verifier.py` deterministically maps unrelated interventions (`other`/`no`/unmentioned
    unresolved compound) to `irrelevant` while preserving `class`/`related_compound` as `related` and zero
    false drops on `exact`/`synonym`/`analog` claim_grid cases."""
    from hyparena.card.models import Claim, EvidenceRecord
    from hyparena.reading import verifier
    from scripts.validation.kg_reading_run import _case_to_card_and_claim

    claim = Claim(id="c1", subject="velutrin", relation="extends_lifespan_in", object="mice")
    for bad_im in ("other", "no", "different", "none"):
        for initial_rel in ("direct_support", "direct_contradiction", "related"):
            rec = EvidenceRecord(
                source="PubMed", record_id="PMID:1", quote="Median lifespan was 14% greater with pelafin.",
                quote_role="finding", relation_to_claim=initial_rel,
                qualifiers_match={"intervention_match": bad_im},
            )
            out = verifier.enforce_relation_to_claim(rec, claim)
            assert out.relation_to_claim == "irrelevant", (bad_im, initial_rel, out.relation_to_claim)

    # Analog / same_class still maps direct_* -> related (Rule 3, not Rule 4)
    analog_rec = EvidenceRecord(
        source="PubMed", record_id="PMID:2", quote="Median lifespan was 14% greater with lorvatrin.",
        quote_role="finding", relation_to_claim="direct_support",
        qualifiers_match={"intervention_match": "related_compound"},
    )
    assert verifier.enforce_relation_to_claim(analog_rec, claim).relation_to_claim == "related"

    # Across all 268 synthetic claim_grid cases, `unresolved_compound_unmentioned` must catch 18/18 unrelated
    # and trigger 0 false positives on exact / synonym / analog
    cases = G.build()
    for c in cases:
        card, cl = _case_to_card_and_claim(c)
        unmentioned = verifier.unresolved_compound_unmentioned(cl, card, c["title"] + " " + c["abstract"])
        if c["axes"]["intervention"] == "unrelated":
            assert unmentioned is True, c["case_id"]
        else:
            assert unmentioned is False, c["case_id"]


def test_verify_claim_drops_unrelated_intervention_to_irrelevant(monkeypatch):
    """End-to-end `verify_claim` + `_extract_prediction` on an `intervention=unrelated` grid case:
    even if the LLM mistakenly outputs `direct_support` with `intervention_match: exact` (or `other`),
    the deterministic guards drop it to `irrelevant` (not `direct_support`, not `related`)."""
    import json
    from types import SimpleNamespace
    from hyparena.reading import verifier
    from hyparena.tools import pubmed
    from scripts.validation.kg_reading_run import _case_to_card_and_claim, _extract_prediction

    case = next(c for c in G.build() if c["axes"]["intervention"] == "unrelated" and c["axes"]["direction"] == "match")
    card, claim = _case_to_card_and_claim(case)
    quote = "Median lifespan was 14% greater with pelafin than with control (p = 0.002)."
    assert quote in case["abstract"]

    monkeypatch.setattr(pubmed, "fetch", lambda pmids: {
        str(case["pmid"]): {"title": case["title"], "abstract": case["abstract"], "year": "2024", "pubtypes": []}
    })
    monkeypatch.setattr(verifier, "curated", lambda *a, **k: ([], []))
    monkeypatch.setattr(verifier, "date_guard", lambda pmids, as_of: (list(pmids), []))

    for model_im in ("exact", "other"):
        fake_reply = {
            "papers": [{"pmid": str(case["pmid"]), "intervention_match": model_im, "finding": "for", "why_none": ""}],
            "records": [{
                "pmid": str(case["pmid"]),
                "quote": quote,
                "quote_role": "finding",
                "actual_contrast": "pelafin vs control",
                "actual_system": "male mice in_vivo",
                "actual_outcome": "median lifespan",
                "effect": "increase",
                "relation_to_claim": "direct_support",
                "stance": "supports",
                "endpoint": "lifespan",
                "species": "mice",
                "qualifiers_match": {"species": "yes"},
                "intervention_match": model_im,
                "outcome_match": "same",
                "comparison": "between_groups",
            }],
        }

        class _FakeClient:
            def call(self, **kw):
                return SimpleNamespace(text=json.dumps(fake_reply), family=kw.get("family", "google"),
                                       model="fake", usage={}, latency_s=0.0)

        cv = verifier.verify_claim(
            _FakeClient(), "google", frozenset(), claim, card, as_of="2025-01-01",
            search="fixed", template_version="v24", check_subgroups=False,
            preselected_pmids=[str(case["pmid"])],
        )
        pred = _extract_prediction(case["case_id"], cv)
        assert pred["relation_to_claim"] == "irrelevant", (model_im, pred)
        assert cv.evidence == [] and cv.counterevidence == [] and cv.no_stance == []
