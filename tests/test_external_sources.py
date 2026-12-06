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


def test_package1_review_deduplication_and_3d_proximity():
    """Verify `rules_v5.deduplicate_reviews_with_primary` and `proximity.hybrid_similarity` / `is_new_after_3d`."""
    from hyparena.card.models import ClaimVerification
    from hyparena.novelty import proximity
    from hyparena.scoring import rules_v5

    # 1. Review deduplication drops reviews only when primary studies exist on the same link
    cv_mixed = ClaimVerification.model_validate({
        "id": "c1",
        "evidence": [
            {"record_id": "PMID:1", "source": "pubmed", "design": "rct", "quote": "q1"},
            {"record_id": "PMID:2", "source": "pubmed", "design": "meta_analysis", "quote": "q2"},
            {"record_id": "PMID:3", "source": "pubmed", "design": "review", "quote": "q3"},
        ],
        "counterevidence": [],
    })
    cv_rev_only = ClaimVerification.model_validate({
        "id": "c2",
        "evidence": [{"record_id": "PMID:4", "source": "pubmed", "design": "meta_analysis", "quote": "q4"}],
        "counterevidence": [],
    })
    deduped, dropped = rules_v5.deduplicate_reviews_with_primary([cv_mixed, cv_rev_only])
    assert dropped == 2
    assert [r.record_id for r in deduped[0].evidence] == ["PMID:1"]
    assert [r.record_id for r in deduped[1].evidence] == ["PMID:4"]

    # 2. 3D hybrid proximity catches near-duplicate wording even when exact card entities don't match
    a = HypothesisCard(
        id="A", hypothesis_type="interventional",
        claim_plain="Endothelial Kir2.1 channel restoration improves cerebral neurovascular coupling and memory.",
        pico={"intervention": [{"type": "gene", "label": "Kir2.1 endothelial overexpression"}], "outcome": {"metric": "neurovascular coupling"}},
    )
    b = HypothesisCard(
        id="B", hypothesis_type="interventional",
        claim_plain="Restoring endothelial Kir2.1 channels enhances cerebral neurovascular coupling and memory.",
        pico={"intervention": [{"type": "compound", "label": "Kir2.1 endothelial activator"}], "outcome": {"metric": "neurovascular coupling"}},
    )
    c = HypothesisCard(
        id="C", hypothesis_type="interventional",
        claim_plain="Dietary taurine supplementation improves cardiac systolic ejection fraction.",
        pico={"intervention": [{"type": "compound", "label": "taurine"}], "outcome": {"metric": "ejection fraction"}},
    )
    pairs = proximity.hybrid_similarity([a, b, c], tfidf_threshold=0.25, jaccard_threshold=0.20)
    assert any({p["a"], p["b"]} == {"A", "B"} and p["semantic_cosine"] >= 0.40 for p in pairs)
    verdict_ab = proximity.is_new_after_3d(a, b)
    assert verdict_ab["new_after"] is False
    assert verdict_ab["semantic_cosine"] > 0.30  # smooth IDF ensures non-zero cosine on 2-doc pairs
    verdict_ac = proximity.is_new_after_3d(a, c)
    assert verdict_ac["new_after"] is True
    assert verdict_ac["semantic_cosine"] < 0.10


def test_package2_ctgov_chembl_openfda_and_pubtator_respect_cutoff(tmp_path):
    """Offline mock tests for Package 2 connectors: CT.gov posted results + ROB-ME, ChEMBL potency,
    OpenFDA boxed warnings/routes, and PubTator3 / Open Genes leads."""
    def respond(request):
        host = request.url.host
        path = request.url.path
        if "clinicaltrials.gov" in host:
            return httpx.Response(200, json={"studies": [
                {
                    "hasResults": True,
                    "protocolSection": {
                        "identificationModule": {"nctId": "NCT00001111"},
                        "statusModule": {
                            "overallStatus": "COMPLETED",
                            "studyFirstPostDateStruct": {"date": "2019-06-01"},
                            "primaryCompletionDateStruct": {"date": "2020-05-01"},
                            "resultsFirstPostDateStruct": {"date": "2021-02-01"},
                            "lastUpdatePostDateStruct": {"date": "2021-02-01"},
                        },
                        "referencesModule": {"references": []},
                    },
                    "resultsSection": {"outcomeMeasuresModule": {"outcomeMeasures": [
                        {"type": "PRIMARY", "title": "Gait speed", "unitOfMeasure": "m/s"},
                    ]}},
                },
                {
                    "hasResults": False,
                    "protocolSection": {
                        "identificationModule": {"nctId": "NCT00002222"},
                        "statusModule": {
                            "overallStatus": "COMPLETED",
                            "primaryCompletionDateStruct": {"date": "2019-08-01"},
                        },
                        "referencesModule": {"references": []},
                    },
                },
                {
                    "hasResults": True,
                    "protocolSection": {
                        "identificationModule": {"nctId": "NCT00003333"},
                        "statusModule": {
                            "overallStatus": "COMPLETED",
                            "primaryCompletionDateStruct": {"date": "2024-01-01"},
                            "resultsFirstPostDateStruct": {"date": "2024-06-01"},
                        },
                    },
                },
            ]})
        if "api.fda.gov" in host:
            return httpx.Response(200, json={"results": [{
                "effective_time": "20200601",
                "boxed_warning": ["WARNING: LACTIC ACIDOSIS"],
                "contraindications": ["Severe renal impairment"],
                "openfda": {"route": ["ORAL"]},
            }]})
        if "ebi.ac.uk" in host and ("molecule.json" in path or "molecule/search" in path):
            return httpx.Response(200, json={"molecules": [{"molecule_chembl_id": "CHEMBL413", "pref_name": "SIROLIMUS"}]})
        if "ebi.ac.uk" in host and "target/search" in path:
            return httpx.Response(200, json={"targets": [{"target_chembl_id": "CHEMBL2842", "target_type": "SINGLE PROTEIN"}]})
        if "ebi.ac.uk" in host and "activity.json" in path:
            return httpx.Response(200, json={"activities": [
                {"standard_type": "IC50", "standard_relation": "=", "standard_value": "0.1", "standard_units": "nM",
                 "pchembl_value": "10.0", "assay_type": "B", "target_organism": "Homo sapiens", "document_year": 2018, "document_chembl_id": "CHEMBL1"},
                {"standard_type": "IC50", "standard_relation": "=", "standard_value": "0.2", "standard_units": "nM",
                 "pchembl_value": "9.7", "assay_type": "B", "target_organism": "Homo sapiens", "document_year": 2025, "document_chembl_id": "CHEMBL2"},
            ]})
        if "pubtator3" in path:
            return httpx.Response(200, json={"results": [{"pmid": 123456}, {"pmid": 789012}]})
        if "open-genes.com" in host:
            return httpx.Response(200, json={"researches": {"lifespan": [{"pmid": "19587680"}]}})
        return httpx.Response(404)

    card = HypothesisCard(
        id="T_EXT", hypothesis_type="interventional", claim_plain="Sirolimus inhibits MTOR in older adults",
        pico={"population": {"species": "human", "condition": "frailty"}, "intervention": [{"type": "compound", "label": "sirolimus"}], "outcome": {"metric": "gait speed"}},
        claims=[Claim(id="c1", subject="sirolimus", relation="inhibits", object="MTOR", mechanism_facets={"target": "MTOR"})],
    )
    trace: list[dict] = []
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        src = ExternalSources(SourceCache(tmp_path, client), as_of="2022-01-01")
        ct = src.ctgov_posted_results(card, trace)
        assert ct["total_prior_completed"] == 2
        assert [t["nct_id"] for t in ct["posted_trials"]] == ["NCT00001111"]
        assert ct["silent_prior_count"] == 1

        fda = src.openfda_safety("metformin", trace)
        assert fda["status"] == "ok"
        assert fda["boxed_warning_present"] is True
        assert fda["approved_routes"] == ["oral"]

        ch = src.chembl_target_activity("sirolimus", "MTOR", trace)
        assert ch["status"] == "ok"
        assert len(ch["activities"]) == 1  # 2025 activity strictly filtered by cutoff 2022-01-01!
        assert ch["activities"][0]["document_year"] == 2018

        assert src.pubtator_leads(card.claims[0], card, trace) == ["123456", "789012"]
        assert src.opengenes_leads(card.claims[0], card, trace) == ["19587680"]


def test_package2_chembl_parent_openfda_rx_and_opengenes_doi(tmp_path):
    """Regression tests for bugs caught on live Task 1 benchmark (2026-12-06):
    1. ChEMBL resolves parent_chembl_id over salt forms and filters standard_type__in;
    2. OpenFDA picks an eligible Rx label with boxed_warning when OTC labels precede it;
    3. Open Genes resolves DOI-only entries via batched Europe PMC lookup respecting cutoff."""
    seen_chembl_mol: list[str] = []

    def respond(request):
        host = request.url.host
        path = request.url.path
        qstr = str(request.url)
        if "api.fda.gov" in host:
            if "cholecalciferol" in qstr.lower():
                return httpx.Response(200, json={"results": [
                    {"effective_time": "20210101", "boxed_warning": ["IRON OVERDOSE WARNING"],
                     "openfda": {"generic_name": ["ASCORBIC ACID, CHOLECALCIFEROL, IRON"], "route": ["ORAL"]}},
                ]})
            return httpx.Response(200, json={"results": [
                {"effective_time": "20200101", "openfda": {"generic_name": ["IBUPROFEN"], "route": ["ORAL"]}},
                {"effective_time": "20210601", "boxed_warning": ["CARDIOVASCULAR THROMBOTIC EVENTS"],
                 "openfda": {"generic_name": ["IBUPROFEN"], "route": ["ORAL"]}},
            ]})
        if "ebi.ac.uk" in host and "molecule.json" in path:
            return httpx.Response(200, json={"molecules": [
                {"molecule_chembl_id": "CHEMBL_SALT", "pref_name": "CANAGLIFLOZIN",
                 "max_phase": 4, "molecule_hierarchy": {"parent_chembl_id": "CHEMBL_PARENT"}},
            ]})
        if "ebi.ac.uk" in host and "target/search" in path:
            return httpx.Response(200, json={"targets": [
                {"target_chembl_id": "CHEMBL3884", "target_type": "SINGLE PROTEIN", "organism": "Homo sapiens",
                 "target_components": [{"target_component_synonyms": [{"component_synonym": "SLC5A2"}]}]},
            ]})
        if "ebi.ac.uk" in host and "activity.json" in path:
            seen_chembl_mol.append(request.url.params.get("molecule_chembl_id", ""))
            assert "IC50" in (request.url.params.get("standard_type__in") or "")
            return httpx.Response(200, json={"activities": [
                {"standard_type": "IC50", "standard_relation": "=", "standard_value": "2.7", "standard_units": "nM",
                 "pchembl_value": "8.57", "assay_type": "B", "target_organism": "Homo sapiens", "document_year": 2015},
            ]})
        if "open-genes.com" in host:
            return httpx.Response(200, json={"researches": {
                "increaseLifespan": [
                    {"pmid": "", "doi": "10.1126/science.1112766"},
                    {"pmid": "", "doi": "10.1038/future.2025"},
                ],
            }})
        if "europepmc" in qstr:
            return httpx.Response(200, json={"resultList": {"result": [
                {"pmid": "16186101", "firstPublicationDate": "2005-09-09"},
                {"pmid": "99999999", "firstPublicationDate": "2025-02-01"},
            ]}})
        return httpx.Response(404)

    card = HypothesisCard(
        id="T_REG", hypothesis_type="interventional", claim_plain="Klotho extends lifespan",
        pico={"population": {"species": "mouse"}, "intervention": [{"type": "gene", "label": "KL"}], "outcome": {"metric": "lifespan"}},
        claims=[Claim(id="c1", subject="KL", relation="extends_lifespan_in", object="mouse", mechanism_facets={"target": "KL"})],
    )
    trace: list[dict] = []
    with httpx.Client(transport=httpx.MockTransport(respond)) as client:
        src = ExternalSources(SourceCache(tmp_path, client), as_of="2022-01-01")
        ch = src.chembl_target_activity("canagliflozin", "SLC5A2", trace)
        assert ch["status"] == "ok" and ch["mol_id"] == "CHEMBL_PARENT"
        assert seen_chembl_mol == ["CHEMBL_PARENT"]

        fda = src.openfda_safety("ibuprofen", trace)
        assert fda["status"] == "ok" and fda["boxed_warning_present"] is True

        fda_combo = src.openfda_safety("cholecalciferol", trace)
        assert fda_combo["boxed_warning_present"] is False  # multi-ingredient combo boxed warning ignored!

        og = src.opengenes_leads(card.claims[0], card, trace, limit=5)
        assert og == ["16186101"]  # 2025 DOI strictly excluded by cutoff 2022-01-01!
