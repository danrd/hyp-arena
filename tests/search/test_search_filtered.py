"""Search mode "filtered" (hyparena/search/search.py, retrieve_filtered; search benchmark 2026-11-14)."""
from hyparena.search import search, search_rank as rank
from hyparena.card.models import HypothesisCard


def test_select_threes_then_fill_with_twos_capped():
    order = [f"p{i}" for i in range(40)]
    scores = {p: 2 for p in order}
    for p in order[5:8]:
        scores[p] = 3
    got = rank.select(order, scores)
    assert got[:3] == ["p5", "p6", "p7"] and len(got) == 10 and got[3:] == ["p0", "p1", "p2", "p3", "p4", "p8", "p9"]
    many = {p: 3 for p in order}
    assert len(rank.select(order, many)) == 20                       # cap 20
    assert rank.select(order, {p: 1 for p in order}) == []           # nothing rated 2 or 3: nothing read


def test_bm25_orders_by_query_words():
    docs = {"a": rank.tokens("squat exercise improves physical performance in older adults"),
            "b": rank.tokens("cardiac surgery outcomes"), "c": rank.tokens("squat training")}
    assert rank.bm25(rank.query_terms(['("squat exercise"[tiab]) AND (physical performance[tiab])']), docs)[0] == "a"


def test_retrieve_filtered_reads_the_rated(monkeypatch):
    from hyparena.llm.fake import FakeLLMClient as FakeClient
    from hyparena.tools import pubmed
    card = HypothesisCard.model_validate({"id": "T", "hypothesis_type": "interventional", "claim_plain": "squats help",
                                          "pico": {"intervention": [{"label": "squat exercise"}]},
                                          "claims": [{"id": "c1", "subject": {"label": "squat exercise"}, "relation": "promotes",
                                                      "object": {"label": "physical performance"}, "source_span": "x",
                                                      "role": "outcome"}]})
    ids = [str(10000 + i) for i in range(60)]
    monkeypatch.setattr(search, "model_queries", lambda *a, **k: ["squat[tiab]"])
    monkeypatch.setattr(search, "_dated", lambda p, as_of: list(p))
    monkeypatch.setattr(search, "_links", lambda p, n: [])
    monkeypatch.setattr(pubmed, "search", lambda q, retmax=8, as_of=None: ids[:retmax])
    monkeypatch.setattr(pubmed, "fetch", lambda p: {x: {"title": f"squat study {x}", "abstract": "squat exercise", "year": "2010"} for x in p})
    log: list = []
    got = search.retrieve_filtered(FakeClient(seed=1), "google", frozenset(), card.claims[0], card, "2020-01-01", log=log)
    assert 0 < len(got) <= 20 and set(got) <= set(ids)
    f = [x for x in log if x.get("kind") == "search_filter"][0]
    assert f["candidates"] == 60 and f["rated"] == 60 and f["selected"] == got


def test_retrieve_filtered_merges_ctgov_and_drugage_into_rated_pool(monkeypatch):
    """Curated external leads (CT.gov prior-trial RESULT PMIDs, DrugAge) must join the candidate pool
    and get guaranteed slots in the top-100 rated pool even when >100 PubMed hits outrank them by BM25."""
    from types import SimpleNamespace
    from hyparena.llm.fake import FakeLLMClient as FakeClient
    from hyparena.tools import pubmed

    card = HypothesisCard.model_validate({
        "id": "T_CT", "hypothesis_type": "interventional", "claim_plain": "Sirolimus improves gait speed",
        "pico": {"intervention": [{"label": "sirolimus"}], "population": {"who": "older adults", "condition": "frailty"}},
        "claims": [{"id": "c1", "subject": {"label": "sirolimus"}, "relation": "improves_healthspan_in",
                    "object": {"label": "human"}, "qualifiers": {"measure": "gait speed"},
                    "source_span": "x", "role": "outcome"}],
    })
    pm_ids = [str(20000 + i) for i in range(120)]
    monkeypatch.setattr(search, "model_queries", lambda *a, **k: ["sirolimus gait speed[tiab]"])
    monkeypatch.setattr(search, "_dated", lambda p, as_of: [x for x in p if x != "99999"])
    monkeypatch.setattr(search, "_links", lambda p, n: [])
    monkeypatch.setattr(pubmed, "search", lambda q, retmax=8, as_of=None: pm_ids[:retmax])
    monkeypatch.setattr(
        pubmed, "fetch",
        lambda p: {
            x: {
                "title": "sirolimus gait speed study" if x in pm_ids else "rapamycin trial",
                "abstract": "sirolimus gait speed" if x in pm_ids else "mTOR clinical trial",
                "year": "2020",
            }
            for x in p
        },
    )
    rated_seen: list[str] = []

    def fake_rel(client, avoid, claim, card, qs, top, recs, log=None, family="deepseek"):
        rated_seen.extend(top)
        return {p: (3 if p in ("88881", "88882") else 1) for p in top}

    monkeypatch.setattr(search, "relevance", fake_rel)
    sources = SimpleNamespace(
        ctgov_trial_leads=lambda *a, **k: ["88881", "99999"],
        drugage_leads=lambda *a, **k: {"pmids": ["88882"], "records": []},
        opengenes_leads=lambda *a, **k: [],
        pubtator_leads=lambda *a, **k: [],
    )
    log: list = []
    got = search.retrieve_filtered(
        FakeClient(seed=1), "google", frozenset(), card.claims[0], card, "2022-01-01", log=log, sources=sources
    )
    assert len(rated_seen) == 100
    assert "88881" in rated_seen and "88882" in rated_seen
    assert "99999" not in rated_seen
    assert got == ["88881", "88882"]
    f = [x for x in log if x.get("kind") == "search_filter"][0]
    assert f["external_selected"] == {"88881": "ctgov", "88882": "drugage"}


def test_ctgov_posted_results_extracts_result_pmids_and_feeds_novelty_v52(tmp_path):
    """CT.gov prior completed trials yield RESULT/DERIVED PMIDs for search AND feed posted-results
    NCT records directly into `assess_novelty_v52` so unpublished posted trials count as precedents."""
    import httpx
    from hyparena.novelty.novelty_v52 import _packet_from_live, verify_and_reduce_novelty_v52
    from hyparena.tools.external_sources import ExternalSources
    from hyparena.tools.source_cache import SourceCache

    def respond(request):
        return httpx.Response(200, json={"studies": [
            {
                "hasResults": True,
                "protocolSection": {
                    "identificationModule": {"nctId": "NCT05660538", "briefTitle": "NAD+ precursor RCT in aging"},
                    "conditionsModule": {"conditions": ["Aging"]},
                    "statusModule": {
                        "overallStatus": "COMPLETED",
                        "studyFirstPostDateStruct": {"date": "2020-01-15"},
                        "lastUpdatePostDateStruct": {"date": "2021-10-15"},
                        "primaryCompletionDateStruct": {"date": "2021-05-01"},
                        "resultsFirstPostDateStruct": {"date": "2021-10-01"},
                    },
                    "referencesModule": {"references": [
                        {"pmid": "34567890", "type": "RESULT"},
                        {"pmid": "34567891", "type": "BACKGROUND"},
                        {"pmid": "34567892", "type": "DERIVED"},
                    ]},
                },
                "resultsSection": {"outcomeMeasuresModule": {"outcomeMeasures": [
                    {"type": "PRIMARY", "title": "6-minute walk distance", "unitOfMeasure": "meters"},
                ]}},
            },
            {
                "hasResults": False,
                "protocolSection": {
                    "identificationModule": {"nctId": "NCT09999999", "briefTitle": "Future trial"},
                    "statusModule": {
                        "overallStatus": "COMPLETED",
                        "primaryCompletionDateStruct": {"date": "2025-01-01"},
                    },
                    "referencesModule": {"references": [{"pmid": "40000001", "type": "RESULT"}]},
                },
            },
        ]})

    card = HypothesisCard.model_validate({
        "id": "H_NEW", "hypothesis_type": "interventional", "claim_plain": "NR improves walking in older adults",
        "pico": {"intervention": [{"label": "nicotinamide riboside"}], "population": {"condition": "aging"}},
        "claims": [{"id": "c1", "subject": {"label": "nicotinamide riboside"}, "relation": "improves_healthspan_in",
                    "object": {"label": "human"}, "source_span": "x", "role": "outcome"}],
    })
    trace: list[dict] = []
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        src = ExternalSources(SourceCache(tmp_path, client), as_of="2022-01-01")
        ct = src.ctgov_posted_results(card, trace)
        assert ct["result_pmids"] == ["34567890", "34567892"]  # RESULT + DERIVED only; BACKGROUND & future 2025 excluded
        assert src.ctgov_trial_leads(card.claims[0], card, trace) == ["34567890", "34567892"]

    packet = _packet_from_live([], {}, posted_trials=ct["posted_trials"])
    assert len(packet) == 1 and packet[0]["source_id"] == "NCT05660538" and packet[0]["has_results"] is True
    out = verify_and_reduce_novelty_v52(
        {
            "claim_system": "human_in_vivo",
            "closest_precedent": {
                "source_id": "NCT05660538",
                "prior_system": "human_in_vivo",
                "prior_condition_match": "same_condition",
                "prior_factor_match": "exact_or_partial",
                "precedent_maturity": "early_or_preliminary",
                "precedent_quote": "6-minute walk distance",
            },
        },
        papers=packet,
    )
    assert out["closest_precedent"]["source_id"] == "NCT05660538"
    assert out["total_gap"] == 1
    assert not out["guards_triggered"]


def test_pubtator_cutoff_pagination_europe_pmc_and_drugage_priority(tmp_path, monkeypatch):
    """Verify:
    1. `pubtator_leads` skips post-cutoff hits and paginates to page 2 instead of returning [] on historical T;
    2. `europe_pmc_leads` embeds native `FIRST_PDATE:[1800-01-01 TO T]` and filters post-cutoff rows;
    3. `drugage_leads` prioritizes mammalian/ITP cohorts over invertebrate rows on human/mouse cards;
    4. `mpd_itp_lookup` resolves compound aliases (e.g. sirolimus -> rapamycin) and exposes `pmids`;
    5. `search._synonyms` surfaces local compound aliases without MeSH identifiers."""
    import httpx
    from hyparena.tools import drugage
    from hyparena.tools.external_sources import ExternalSources
    from hyparena.tools.source_cache import SourceCache

    def respond(request):
        host = request.url.host
        path = request.url.path
        if "pubtator3" in path:
            page = request.url.params.get("page", "1")
            if page == "1":
                return httpx.Response(200, json={
                    "total_pages": 2,
                    "results": [
                        {"pmid": 900001, "date": "2025-02-01T00:00:00Z"},
                        {"pmid": 900002, "date": "2024-06-15T00:00:00Z"},
                    ],
                })
            return httpx.Response(200, json={
                "total_pages": 2,
                "results": [
                    {"pmid": 310001, "date": "2019-03-10T00:00:00Z"},
                    {"pmid": 310002, "date": "2020-01-05T00:00:00Z"},
                ],
            })
        if "ebi.ac.uk" in host and "europepmc" in path:
            q = request.url.params.get("query", "")
            assert "FIRST_PDATE:[1800-01-01 TO 2021-01-01]" in q
            return httpx.Response(200, json={"resultList": {"result": [
                {"pmid": "290001", "firstPublicationDate": "2018-04-01"},
                {"pmid": "999999", "firstPublicationDate": "2023-05-01"},
            ]}})
        if "ebi.ac.uk" in host and "molecule/search" in path:
            return httpx.Response(200, json={"molecules": [{"pref_name": "RAPAMYCIN", "max_phase": 4}]})
        return httpx.Response(404)

    fake_rows = [
        {"compound_name": "Rapamycin", "species": "Caenorhabditis elegans", "strain": "N2", "gender": "Hermaphrodites",
         "avg_lifespan_change": "15", "significance": "S", "pubmed_id": "11111111", "bibliographic_details": "Worm 2012", "year": "2012"},
        {"compound_name": "Rapamycin", "species": "Mus musculus", "strain": "UM-HET3", "gender": "Female",
         "avg_lifespan_change": "14", "significance": "S", "pubmed_id": "19587680", "bibliographic_details": "Harrison et al. 2009", "year": "2009"},
    ]
    monkeypatch.setattr(drugage, "rows", lambda: fake_rows)

    card = HypothesisCard.model_validate({
        "id": "H_EXT2", "hypothesis_type": "interventional", "claim_plain": "Sirolimus improves frailty in older adults",
        "pico": {"population": {"who": "older adults", "taxon": "human"}, "intervention": [{"label": "sirolimus"}]},
        "claims": [{"id": "c1", "subject": {"label": "sirolimus"}, "relation": "improves_healthspan_in",
                    "object": {"label": "human"}, "qualifiers": {"measure": "frailty"}, "source_span": "x", "role": "outcome"}],
    })
    trace: list[dict] = []
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        src = ExternalSources(SourceCache(tmp_path, client), as_of="2021-01-01")
        pt = src.pubtator_leads(card.claims[0], card, trace, limit=2)
        assert pt == ["310001", "310002"]

        ep = src.europe_pmc_leads(card.claims[0], card, trace, limit=5)
        assert ep == ["290001"]

        da = src.drugage_leads(card, trace, limit=1)
        assert da["pmids"] == ["19587680"]  # Mouse ITP prioritized ahead of C. elegans row!

        itp = src.mpd_itp_lookup("sirolimus", trace)
        assert itp["status"] == "ok" and itp["pmids"] == ["19587680"]

        syn_txt = search._synonyms(card, card.claims[0], sources=src)
        assert "rapamycin" in syn_txt.lower()

    # Offline alias expansion from configs/reference/compound_aliases.yaml works without any client
    card_alias = HypothesisCard.model_validate({
        "id": "H_AL", "hypothesis_type": "interventional", "claim_plain": "17α-E2 extends lifespan",
        "pico": {"intervention": [{"label": "17α-E2"}]},
        "claims": [{"id": "c1", "subject": {"label": "17α-E2"}, "relation": "extends_lifespan_in",
                    "object": {"label": "mouse"}, "source_span": "x", "role": "outcome"}],
    })
    assert "17-alpha-estradiol" in search._synonyms(card_alias, card_alias.claims[0]).lower()
