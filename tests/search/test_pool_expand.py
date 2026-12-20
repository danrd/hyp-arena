"""Offline unit tests for `hyparena.search.pool_expand` (concept decomposition, primary-first + review-backfill)."""
from __future__ import annotations

from hyparena.search import pool_expand as pe


def test_decompose_query_concepts_strips_framing() -> None:
    c1 = pe.decompose_query_concepts("Explore the optimal exercise intervention subtype for sarcopenia")
    assert any("exercise" in c.lower() for c in c1)
    assert any("sarcopenia" in c.lower() for c in c1)
    assert not any("explore" in c.lower() or "optimal" in c.lower() for c in c1)

    c2 = pe.decompose_query_concepts(
        "Clinical Potential of Curcuma longa Linn. as Nutraceutical/Dietary Supplement for Metabolic Syndrome: a systematic review"
    )
    assert any("curcuma" in c.lower() for c in c2)
    assert any("metabolic syndrome" in c.lower() for c in c2)

    c3 = pe.decompose_query_concepts("Can Bisphosphonate Therapy Reduce Overall Mortality in Patients With Osteoporosis?")
    assert any("bisphosphonate" in c.lower() for c in c3)
    assert any("osteoporosis" in c.lower() for c in c3)


def test_build_pubmed_queries_primary_and_review_buckets() -> None:
    plan = pe.build_pubmed_queries("Efficacy of botanical extracts for knee osteoarthritis", use_mesh=False)
    assert len(plan["primary_queries"]) >= 2
    assert len(plan["review_queries"]) >= 1
    assert any("NOT (Review[pt]" in q for q in plan["primary_queries"])
    assert any("Randomized Controlled Trial[pt]" in q for q in plan["primary_queries"])
    assert all("Systematic Review[pt]" in q for q in plan["review_queries"])


def test_select_primary_first_with_review_backfill() -> None:
    recs = {
        "1": {"pubtypes": ["Systematic Review"]},
        "2": {"pubtypes": ["Randomized Controlled Trial"]},
        "3": {"pubtypes": ["Review"]},
        "4": {"pubtypes": ["Clinical Trial"]},
        "5": {"pubtypes": ["Meta-Analysis"]},
    }
    ranked = ["1", "2", "3", "4", "5"]

    # Primary-first fills 2 primaries, then backfills remaining 2 slots with top-ranked reviews (1, 3)
    out4 = pe.select_primary_first_with_review_backfill(ranked, recs, top_k=4)
    assert out4 == ["2", "4", "1", "3"]

    # When primaries suffice for top_k=2, no review crowds them out
    out2 = pe.select_primary_first_with_review_backfill(ranked, recs, top_k=2)
    assert out2 == ["2", "4"]

    # Optional reserved review slot keeps top-1 review alongside primary
    out2_rev = pe.select_primary_first_with_review_backfill(ranked, recs, top_k=2, min_review_slots=1)
    assert out2_rev == ["2", "1"]


def test_is_review_record() -> None:
    assert pe.is_review_record({"pubtypes": ["Journal Article", "Meta-Analysis"]}) is True
    assert pe.is_review_record({"pubtypes": ["Review"]}) is True
    assert pe.is_review_record({"pubtypes": ["Journal Article"], "title": "Exercise in frailty: a systematic review and meta-analysis"}) is True
    assert pe.is_review_record({"pubtypes": ["Randomized Controlled Trial", "Journal Article"]}) is False
    assert pe.is_review_record(None) is False


def test_external_sources_openalex_and_epmc_circuit_breaker(tmp_path) -> None:
    import httpx
    from hyparena.card.models import HypothesisCard
    from hyparena.tools.external_sources import ExternalSources
    from hyparena.tools.source_cache import SourceCache

    epmc_calls = 0

    def respond(request):
        nonlocal epmc_calls
        if "openalex.org" in request.url.host:
            assert "to_publication_date:2022-06-01" in request.url.params.get("filter", "")
            return httpx.Response(200, json={"results": [
                {"publication_date": "2020-05-01", "ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/310011"}},
                {"publication_date": "2023-01-01", "ids": {"pmid": "https://pubmed.ncbi.nlm.nih.gov/399999"}},
            ]})
        if "ebi.ac.uk" in request.url.host:
            epmc_calls += 1
            return httpx.Response(503)
        return httpx.Response(404)

    card = HypothesisCard.model_validate({
        "id": "H_OA", "hypothesis_type": "interventional", "claim_plain": "Metformin reduces frailty in humans",
        "pico": {"population": {"who": "older adults"}, "intervention": [{"label": "metformin"}]},
        "claims": [{"id": "c1", "subject": {"label": "metformin"}, "relation": "improves_healthspan_in",
                    "object": {"label": "human"}, "qualifiers": {"measure": "frailty"}, "source_span": "x", "role": "outcome"}],
    })
    trace: list[dict] = []
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        src = ExternalSources(SourceCache(tmp_path, client), as_of="2022-06-01")
        oa = src.openalex_leads(card.claims[0], card, trace, limit=10)
        assert oa == ["310011"]

        # 3 failed Europe PMC calls trip circuit breaker; 4th call skips without HTTP request
        for i in range(4):
            cl = card.claims[0].model_copy(update={"qualifiers": {"measure": f"frailty{i}"}})
            assert src.europe_pmc_leads(cl, card, trace, limit=5) == []
        assert epmc_calls == 3
        assert trace[-1]["status"] == "circuit_breaker_open"
