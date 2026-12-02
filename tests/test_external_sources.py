"""Regression tests for source provenance, temporal limits and the reader entry point."""
import json
from datetime import timedelta
from types import SimpleNamespace

import httpx
import pytest

from hyparena.card.models import Claim, HypothesisCard
from hyparena.reading import verifier
from hyparena.search import search
from hyparena.tools.external_sources import ArticleContext, ExternalSources, SearchLeads
from hyparena.tools.source_cache import SourceCache


def test_cache_replays_and_distinguishes_missing_historical_snapshot(tmp_path):
    calls = []

    def respond(request):
        calls.append(request)
        return httpx.Response(200, json={"value": 42})

    url = "https://example.test/item"
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        cache = SourceCache(tmp_path, client)
        first = cache.get("test", url)
        assert cache.get("test", url) == first
        older = cache.today - timedelta(days=1)
        assert cache.get("test", url, cutoff=older).status == "historical_snapshot_required"
        assert cache.get("test", url, cutoff=older, allow_newer_snapshot=True) == first
    assert len(calls) == 1
    assert SourceCache(tmp_path, None).get("test", url).json() == {"value": 42}


def test_mechanism_sources_keep_taxon_and_return_leads(tmp_path):
    uniprot = {"results": [{
        "organism": {"taxonId": 9606}, "primaryAccession": "P13569",
        "genes": [{"geneName": {"value": "CFTR"}}], "uniProtKBCrossReferences": [
            {"database": "Reactome", "id": "R-HSA-123", "properties": [{"key": "PathwayName", "value": "Anion transport"}]},
            {"database": "Ensembl", "properties": [{"key": "GeneId", "value": "ENSG00000001626"}]},
        ],
    }]}

    def respond(request):
        if request.method == "GET":
            return httpx.Response(200, json=uniprot)
        variables = json.loads(request.content)["variables"]
        if "name" in variables:
            return httpx.Response(200, json={"data": {"search": {"hits": [
                {"name": variables["name"], "entity": "disease", "id": "D1"},
            ]}}})
        return httpx.Response(200, json={"data": {"disease": {"id": "D1"}, "target": {
            "id": "ENSG00000001626", "evidences": {"rows": [{"literature": ["42", "42", "43"]}]},
        }}})

    claim = Claim(id="c1", subject="agent", relation="activates", object="CFTR",
                  mechanism_facets={"target": "CFTR"}, qualifiers={"species": "human", "condition": "COPD"})
    trace = []
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        sources = ExternalSources(SourceCache(tmp_path, client), None)
        leads = sources.search_leads(claim, SimpleNamespace(), "CFTR anion", trace)
        assert leads.pmids == ["42", "43"]
        assert leads.queries == [("reactome", "CFTR anion Anion transport")]
        assert any(e.get("pathway_id") == "R-HSA-123" for e in trace)
        claim.qualifiers["species"] = "mouse"
        assert sources.search_leads(claim, SimpleNamespace(), "CFTR", []).pmids == []


@pytest.mark.parametrize("linked,cutoff,expected", [
    (True, "2021-07-01", "posted_results"),
    (False, "2021-07-01", "unverified_article_link"),
    (True, "2020-07-01", "historical_version_needed"),
])
def test_article_source_checks_trial_identity_and_date(tmp_path, linked, cutoff, expected):
    def respond(request):
        if request.url.host.startswith("www.ebi"):
            return httpx.Response(200, json={"resultList": {"result": []}})
        return httpx.Response(200, json={
            "protocolSection": {
                "identificationModule": {"nctId": "NCT00000042"},
                "statusModule": {
                    "studyFirstPostDateStruct": {"date": "2019-06-01"},
                    "lastUpdatePostDateStruct": {"date": "2021-01-01"},
                    "resultsFirstPostDateStruct": {"date": "2021-01-01"},
                },
                "referencesModule": {"references": [{"pmid": "42" if linked else "9", "type": "RESULT"}]},
            },
            "resultsSection": {"outcomeMeasuresModule": {"outcomeMeasures": [
                {"type": "PRIMARY", "title": "Change in measured mobility", "unitOfMeasure": "points"},
            ]}},
        })

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        sources = ExternalSources(SourceCache(tmp_path, client), cutoff)
        context = sources.article_context("42", "The paper mentions NCT00000042 as a possible comparator.")
    assert context.provenance[-1]["status"] == expected
    assert bool(context.trial_results) == (expected == "posted_results")


def test_baseline_candidates_keep_priority_and_optional_candidate_budget(monkeypatch):
    monkeypatch.setattr(search, "two_stage_queries", lambda *_: {
        "stage_1_mechanism": ["baseline query"], "stage_2_contribution": [],
    })
    monkeypatch.setattr(search, "_dated", lambda ids, _: [p for p in ids if p != "10"])
    sources = SimpleNamespace(search_leads=lambda *_: SearchLeads([("reactome", "extra query")], ["10", "11", "12"]))
    rows = {"baseline query": ["1", "2", "3", "4", "5"], "extra query": ["2", "13", "14"]}
    ids, origin = search.retrieve_two_stage(None, None, as_of="2021-01-01", retmax=5,
                                            sources=sources, search_fn=lambda q, *_: rows[q])
    assert ids == ["1", "2", "11", "13", "12"]
    assert origin["13"] == "reactome" and origin["11"] == "open_targets"


def test_normal_reader_receives_pmc_and_rejects_registry_quote(monkeypatch):
    card = HypothesisCard(id="a", hypothesis_type="mechanistic", claim_plain="Effect on mobility",
                          pico={"intervention": [], "outcome": {"label": "mobility"}})
    claim = Claim(id="c1", subject="walking", relation="promotes", object="mobility", link="outcome")
    paper = {"title": "Walking", "year": "2021", "abstract": "We studied walking."}
    clinical_quote = "Registered a change in mobility."
    pmc_quote = "Walking improved mobility by two points."
    monkeypatch.setattr(verifier, "curated", lambda *a, **k: ([], []))
    monkeypatch.setattr(verifier.pubmed, "fetch", lambda _: {"42": paper})
    sources = SimpleNamespace(article_context=lambda *a, **k: ArticleContext(
        full_text=pmc_quote, pmcid="PMC42", trial_results=[clinical_quote], trial_ids=["NCT00000042"],
    ))

    def ask(*args, **kwargs):
        article, = kwargs["variables"]["abstracts"]
        assert pmc_quote in article["abstract"]
        assert clinical_quote in article["trial_context"]
        return {"records": [{"pmid": "42", "quote": q, "relation_to_claim": "direct_support",
                             "quote_role": "finding", "outcome_match": "same"}
                            for q in [pmc_quote, clinical_quote]]}, "test"

    monkeypatch.setattr(verifier, "ask", ask)
    result = verifier.verify_claim(None, "test", frozenset(), claim, card, sources=sources,
                                    search="fixed", expert_pmids=[("42", "fixture")], template_version="v23",
                                    check_subgroups=False)
    record, = result.evidence
    assert record.source == "PMC" and record.record_id == "PMID:42" and record.lab_or_cohort == "NCT00000042"
    assert record.quote == pmc_quote


def test_pmc_recovers_from_a_temporary_provider_failure_and_replays_it(tmp_path):
    def respond(request):
        if request.url.path.endswith("/search"):
            return httpx.Response(200, json={"resultList": {"result": [{
                "pmid": "42", "source": "MED", "pmcid": "PMC42",
                "isOpenAccess": "Y", "firstPublicationDate": "2020-01-01",
            }]}})
        if request.url.host.startswith("www.ebi"):
            return httpx.Response(503)
        return httpx.Response(200, text='<article><body><sec sec-type="results">'
                                        '<p>Mobility changed by 2 points.</p></sec></body></article>')

    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        current = ExternalSources(SourceCache(tmp_path, client), None)
        recovered = current.article_context("42", "We measured mobility.", registry=False)
    assert recovered.full_text == "Mobility changed by 2 points."
    assert [s["status"] for s in recovered.provenance] == ["ok", "http_503", "ok"]
    offline = ExternalSources(SourceCache(tmp_path, None), None)
    assert offline.article_context("42", "We measured mobility.", registry=False) == recovered
