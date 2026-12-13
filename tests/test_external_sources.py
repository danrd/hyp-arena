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


def test_retrieve_two_stage_merges_drugage_opengenes_and_pubtator_within_cap(monkeypatch):
    """Verify `search.retrieve_two_stage` integrates DrugAge and Open Genes within a tight tail budget,
    protects corroborated PubMed tail hits from eviction, and uses PubTator3 only as backfill when sparse."""
    monkeypatch.setattr(search, "two_stage_queries", lambda *_: {
        "stage_1_mechanism": ["rapamycin lifespan"], "stage_2_contribution": [],
    })
    monkeypatch.setattr(search, "_dated", lambda ids, _: [p for p in ids if p != "999"])
    base_hits = [str(i) for i in range(1, 21)]
    sources = SimpleNamespace(
        search_leads=lambda *_: SearchLeads([], []),
        drugage_leads=lambda *a, **k: {"pmids": ["20", "101", "999"], "records": []},  # "20" corroborates tail PubMed hit!
        opengenes_leads=lambda *a, **k: ["202"],
        pubtator_leads=lambda *a, **k: ["303", "404"],
    )
    card = HypothesisCard(
        id="C_SEARCH", hypothesis_type="interventional", claim_plain="Rapamycin extends lifespan",
        pico={"intervention": [{"type": "compound", "label": "rapamycin"}], "outcome": {"metric": "lifespan"}},
    )
    claim = Claim(id="c1", subject="rapamycin", relation="extends_lifespan_in", object="mouse", link="outcome")
    # 1. Full PubMed CAP=20: DrugAge takes tail slot, "20" is protected by corroboration, broader sources do NOT displace
    ids, origin = search.retrieve_two_stage(claim, card, as_of="2020-01-01", retmax=20,
                                            sources=sources, search_fn=lambda *_: base_hits)
    assert len(ids) == 20
    assert "20" in ids                         # corroborated tail hit protected from displacement!
    assert "101" in ids                        # curated DrugAge lead added
    assert "202" not in ids and "303" not in ids  # broader leads do not displace full PubMed budget
    assert "999" not in ids                    # post-cutoff lead filtered out by _dated
    assert origin["101"] == "drugage"

    # 2. Sparse PubMed (only 10 hits < CAP=20): Open Genes + PubTator3 backfill unused slots with zero displacement
    ids_sp, orig_sp = search.retrieve_two_stage(claim, card, as_of="2020-01-01", retmax=20,
                                                sources=sources, search_fn=lambda *_: base_hits[:10])
    assert "202" in ids_sp and orig_sp["202"] == "open_genes"
    assert "303" in ids_sp and orig_sp["303"] == "pubtator3"
    assert "101" in ids_sp


def test_record_weight_v36_grade_risk_of_bias_monotonicity():
    """Verify GRADE RoB downweighting in `rules_v32.record_weight_v36`:
    `None == unknown == low (1.0) > some_concerns (0.75) > high (0.50)`, including via `risk_domains`."""
    from hyparena.card.models import EvidenceRecord
    from hyparena.scoring import rules_v32 as r32

    claim = Claim(id="c1", subject="agent", relation="improves_healthspan_in", object="human",
                  qualifiers={"species": "human"}, link="outcome")
    base = dict(source="pubmed", record_id="PMID:1", design="rct", n_total=200,
                comparison="between_groups", relation_to_claim="direct_support",
                quote_role="finding", effect_class="medium", effect_reported="d=0.4", quote="q")
    with r32.method(v36=True):
        w_none = r32.record_weight_v36(EvidenceRecord(**base), claim, against=False)
        w_unk = r32.record_weight_v36(EvidenceRecord(**base, worst_domain_risk="unknown"), claim, against=False)
        w_low = r32.record_weight_v36(EvidenceRecord(**base, worst_domain_risk="low"), claim, against=False)
        w_some = r32.record_weight_v36(EvidenceRecord(**base, worst_domain_risk="some_concerns"), claim, against=False)
        w_high = r32.record_weight_v36(EvidenceRecord(**base, worst_domain_risk="high"), claim, against=False)
        w_dom_high = r32.record_weight_v36(
            EvidenceRecord(**base, risk_domains=[{"domain": "blinding", "judgment": "high", "quote": "q"}]),
            claim, against=False,
        )
    assert w_none == pytest.approx(w_unk) == pytest.approx(w_low)
    assert w_some == pytest.approx(w_low * 0.75)
    assert w_high == pytest.approx(w_low * 0.50)
    assert w_dom_high == pytest.approx(w_high)


def test_kg_reading_eval_scores_positives_nulls_and_mutations():
    """Verify `scripts/validation/kg_reading_eval.py` deterministic metric computation."""
    from scripts.validation.kg_reading_eval import score_predictions

    bench = {"cases": [
        {"case_id": "P1", "is_mutation": False, "mutation_type": "none", "title": "T1", "abstract": "Drug A increased lifespan by 10%.",
         "expected_relation": "direct_support", "forbidden_relations": ["direct_contradiction"], "gold_observation": {"direction": "increase"}},
        {"case_id": "N1", "is_mutation": False, "mutation_type": "none", "title": "T2", "abstract": "Drug B had no effect on lifespan.",
         "expected_relation": "direct_contradiction", "forbidden_relations": ["direct_support"], "gold_observation": {"direction": "no_effect"}},
        {"case_id": "M1", "is_mutation": True, "mutation_type": "species_flip", "title": "T1", "abstract": "Drug A increased lifespan in mice.",
         "expected_relation": "related", "forbidden_relations": ["direct_support"], "gold_observation": {"direction": "increase"}},
    ]}
    preds = [
        {"case_id": "P1", "relation_to_claim": "direct_support", "quote": "Drug A increased lifespan by 10%."},
        {"case_id": "N1", "relation_to_claim": "direct_contradiction", "quote": "Drug B had no effect on lifespan."},
        {"case_id": "M1", "relation_to_claim": "related", "quote": "Drug A increased lifespan in mice."},
    ]
    res = score_predictions(bench, preds)
    assert res["positive_exact_rate"] == 1.0
    assert res["null_catch_rate"] == 1.0
    assert res["mutation_catch_rate"] == 1.0
    assert res["forbidden_error_rate"] == 0.0
    assert res["quote_grounding_rate"] == 1.0


def test_kg_reading_eval_strict_mutations_and_overrides():
    """"irrelevant" on a trap is no longer a catch (legacy rule kept separately); overrides replace expected answers
    and drop non-strict cases."""
    from scripts.validation.kg_reading_eval import score_predictions

    bench = {"cases": [
        {"case_id": "N1", "is_mutation": False, "mutation_type": "none", "title": "T", "abstract": "Drug B extended lifespan in wild type, not in daf-16.",
         "expected_relation": "direct_contradiction", "forbidden_relations": ["direct_support"], "gold_observation": {"direction": "no_effect"}},
        {"case_id": "A1", "is_mutation": False, "mutation_type": "none", "title": "T", "abstract": "x",
         "expected_relation": "direct_support", "forbidden_relations": ["direct_contradiction"], "gold_observation": {"direction": "increase"}},
        {"case_id": "M1", "is_mutation": True, "mutation_type": "species_flip", "title": "T", "abstract": "y",
         "expected_relation": "related", "forbidden_relations": ["direct_support"], "gold_observation": {"direction": "increase"}},
        {"case_id": "M2", "is_mutation": True, "mutation_type": "sex_flip", "title": "T", "abstract": "z",
         "expected_relation": "related", "forbidden_relations": ["direct_support"], "gold_observation": {"direction": "increase"}},
    ]}
    preds = [{"case_id": "N1", "relation_to_claim": "direct_support"}, {"case_id": "A1", "relation_to_claim": "insufficient"},
             {"case_id": "M1", "relation_to_claim": "related"}, {"case_id": "M2", "relation_to_claim": "irrelevant"}]
    res = score_predictions(bench, preds)
    assert res["mutation_counts"] == [1, 2] and res["legacy_mutation_counts"] == [2, 2]
    assert res["mutation_irrelevant_rate"] == 0.5
    assert res["mutation_outcomes"] == {"sex_flip": {"irrelevant": 1}, "species_flip": {"related": 1}}
    assert res["null_counts"] == [0, 1] and res["forbidden_error_rate"] == 0.25

    ov = {"N1": {"expected": "direct_support", "forbidden": ["direct_contradiction"], "strict": True},
          "A1": {"expected": "insufficient", "forbidden": [], "strict": False}}
    res = score_predictions(bench, preds, ov)
    assert res["n_excluded"] == 1 and res["n_covered"] == 3
    assert res["positive_counts"] == [1, 1] and res["null_counts"] == [0, 0]
    assert res["forbidden_error_rate"] == 0.0


def test_kg_reading_run_null_mutations_keep_a_positive_claim():
    """A mutated case built from a null observation states the claim positively, as its claim_text does."""
    pytest.importorskip("httpx")
    from scripts.validation.kg_reading_run import _case_to_card_and_claim

    g = {"intervention": "drug", "species": "Mus musculus", "species_bucket": "mouse", "sex": "male",
         "endpoint": "lifespan", "measure": "lifespan", "direction": "no_effect"}
    for mtype, rel in [("none", "extends_lifespan_in"), ("species_flip", "extends_lifespan_in"),
                       ("sex_flip", "extends_lifespan_in"), ("endpoint_flip", "improves_healthspan_in")]:
        case = {"case_id": "C", "claim_text": "drug increases lifespan", "mutation_type": mtype, "gold_observation": g}
        assert _case_to_card_and_claim(case)[1].relation == rel


def test_kg_reading_run_claim_override_fixes_the_whole_claim():
    """A rewritten case states its claim explicitly; gold_observation and mutation_type are then ignored."""
    pytest.importorskip("httpx")
    from scripts.validation.kg_reading_run import _case_to_card_and_claim

    case = {"case_id": "C", "claim_text": "drug given at 49 days increases lifespan in npc1(-/-) mice.",
            "mutation_type": "endpoint_flip", "gold_observation": {"intervention": "other"},
            "claim_override": {"subject": "drug", "relation": "extends_lifespan_in", "object": "Mus musculus",
                               "qualifiers": {"species": "Mus musculus", "measure": "lifespan",
                                              "age_at_start": "49 days", "population": "npc1(-/-) mice"}}}
    card, cl = _case_to_card_and_claim(case)
    assert (cl.subject.label, cl.relation, cl.object.label) == ("drug", "extends_lifespan_in", "Mus musculus")
    assert cl.qualifiers["age_at_start"] == "49 days" and cl.qualifiers["population"] == "npc1(-/-) mice"
    assert card.pico.population.age_at_start == "49 days" and card.claim_plain == case["claim_text"]


def test_report_v2_surfaces_external_dossier_flags():
    """Verify `report_v2.flag_details` emits OpenFDA boxed warning, CT.gov ROB-ME silent trials,
    and CT.gov posted results flags from `external_dossier`."""
    from hyparena.reports import report_v2

    flags = report_v2.flag_details({
        "flags": [],
        "chain": [],
        "external_dossier": {
            "openfda": {"status": "ok", "boxed_warning_present": True, "boxed_warning_excerpt": "LACTIC ACIDOSIS", "approved_routes": ["oral"]},
            "ctgov": {"silent_prior_count": 2, "total_prior_completed": 5, "posted_trials": [{"nct_id": "NCT00001111"}]},
            "chembl_activity": {"status": "ok", "activities": [{"standard_type": "IC50", "standard_value": "5", "standard_units": "nM"}]},
            "mpd_itp": {"status": "ok", "cohorts": [{"sex": "male"}]},
        },
    })
    codes = {f["code"] for f in flags}
    assert codes == {"openfda_boxed_warning", "ctgov_silent_trials", "ctgov_posted_results"}
    assert "LACTIC ACIDOSIS" in next(f["detail"] for f in flags if f["code"] == "openfda_boxed_warning")
    assert "2 из 5" in next(f["detail"] for f in flags if f["code"] == "ctgov_silent_trials")
    assert "NCT00001111" in next(f["detail"] for f in flags if f["code"] == "ctgov_posted_results")


def test_v23_lifespan_guard_does_not_leak_related_and_syncs_relation_to_claim(monkeypatch):
    """Regression test for bug caught on live dev_200 KG reading benchmark (2026-12-06):
    1. A v23 lifespan record marked `related` (e.g. species/sex mismatch) must stay in `no_stance`,
       not be promoted into `evidence` by the legacy lifespan direction override.
    2. When the lifespan direction override flips a `direct_support` record to `refutes`,
       `rec.relation_to_claim` must stay synchronized as `direct_contradiction`."""
    monkeypatch.setattr(verifier, "curated", lambda *a, **k: ([], []))
    monkeypatch.setattr(verifier.pubmed, "fetch", lambda _: {
        "10": {"title": "Mouse", "year": "2020", "abstract": "Drug X extended mouse lifespan by 15%.", "pubtypes": []},
        "11": {"title": "Worm", "year": "2020", "abstract": "Drug Y extended worm lifespan by 20%.", "pubtypes": []},
    })

    # Case 1: Human claim, mouse lifespan paper -> v23 says `related`, must stay in no_stance (not evidence!)
    card_h = HypothesisCard(
        id="H_SP", hypothesis_type="interventional", claim_plain="Drug X increases lifespan in humans.",
        pico={"population": {"species": "human"}, "intervention": [{"type": "compound", "label": "Drug X"}], "outcome": {"metric": "lifespan"}},
    )
    claim_h = Claim(id="c1", subject="Drug X", relation="extends_lifespan_in", object="human", qualifiers={"species": "human"}, link="outcome")
    monkeypatch.setattr(verifier, "ask", lambda *a, **k: ({"records": [{
        "pmid": "10", "quote": "Drug X extended mouse lifespan by 15%.", "quote_role": "finding",
        "endpoint": "lifespan", "effect": "increase", "species": "mouse", "relation_to_claim": "related",
        "qualifiers_match": {"species": "no"}, "intervention_match": "exact",
    }]}, "test"))
    cv1 = verifier.verify_claim(None, "test", frozenset(), claim_h, card_h, search="fixed",
                                expert_pmids=[("10", "fixture")], template_version="v23",
                                check_subgroups=False, relevance_check=False)
    assert cv1.evidence == [] and cv1.counterevidence == []
    assert len(cv1.no_stance) == 1 and cv1.no_stance[0].relation_to_claim == "related"

    # Case 2: Claim says "decreases lifespan", paper says "extended lifespan", LLM erroneously emits direct_support
    card_w = HypothesisCard(
        id="H_DIR", hypothesis_type="interventional", claim_plain="Drug Y decreases lifespan in worms.",
        pico={"population": {"species": "worm"}, "intervention": [{"type": "compound", "label": "Drug Y"}], "outcome": {"metric": "lifespan"}},
    )
    claim_w = Claim(id="c1", subject="Drug Y", relation="shortens_lifespan_in", object="worm", qualifiers={"species": "worm"}, link="outcome")
    monkeypatch.setattr(verifier, "ask", lambda *a, **k: ({"records": [{
        "pmid": "11", "quote": "Drug Y extended worm lifespan by 20%.", "quote_role": "finding",
        "endpoint": "lifespan", "effect": "increase", "species": "worm", "relation_to_claim": "direct_support",
        "qualifiers_match": {"species": "yes"}, "intervention_match": "exact",
    }]}, "test"))
    cv2 = verifier.verify_claim(None, "test", frozenset(), claim_w, card_w, search="fixed",
                                expert_pmids=[("11", "fixture")], template_version="v23",
                                check_subgroups=False, relevance_check=False)
    assert cv2.evidence == [] and len(cv2.counterevidence) == 1
    assert cv2.counterevidence[0].relation_to_claim == "direct_contradiction"


def test_verify_claim_v24_template_renders_compactly_and_population_guard():
    """Verify standalone `verify_claim/v24.j2` renders cleanly, cuts prompt bloat by >50% vs `v23.j2`,
    and `_context_match` converts spurious `population: no` to `n/a` when the claim fixes only species."""
    from hyparena.llm.prompts import render

    card = HypothesisCard(
        id="V24_T", hypothesis_type="interventional", claim_plain="Rapamycin extends lifespan in mice.",
        pico={"population": {"species": "mouse", "label": "mouse"},
              "intervention": [{"type": "compound", "label": "rapamycin"}],
              "outcome": {"metric": "lifespan"}},
    )
    claim = Claim(id="c1", subject="rapamycin", relation="extends_lifespan_in", object="mouse",
                  qualifiers={"species": "mouse"}, link="outcome")
    vars_ = {
        "claim": claim, "negated": False, "alternative": False, "competitor": False,
        "human_healthspan": False, "contrast": "", "qualifiers": "species: mouse",
        "endpoint": "lifespan", "claim_plain": card.claim_plain, "outcome_label": "",
        "population": "species mouse", "intervention": "rapamycin", "comparator": "unknown", "history_text": "",
        "abstracts": [{"pmid": "1", "year": "2020", "title": "T", "abstract": "Rapamycin extended lifespan by 12%.", "review": False}],
    }
    p23 = render("verify_claim", "v23", **vars_)
    p24 = render("verify_claim", "v24", **vars_)
    assert len(p24) < len(p23) * 0.50          # standalone v24 removes >50% of legacy v21+v23 bloat
    for required_key in ("relation_to_claim", "actual_contrast", "actual_system", "actual_outcome", "risk_domains", "worst_domain_risk", "papers"):
        assert required_key in p24

    # Unspecified population on species-only claim -> `no` normalized to `n/a`
    qm_open = verifier._context_match({"species": "yes", "population": "no"}, claim, card)
    assert qm_open["population"] == "n/a"

    # Explicit disease/condition on card -> `population: no` is preserved!
    card_cond = HypothesisCard(
        id="V24_C", hypothesis_type="interventional", claim_plain="Rapamycin improves mobility in sarcopenia.",
        pico={"population": {"species": "human", "condition": "sarcopenia", "label": "sarcopenia"},
              "intervention": [{"type": "compound", "label": "rapamycin"}],
              "outcome": {"metric": "mobility"}},
    )
    qm_fixed = verifier._context_match({"species": "yes", "population": "no"}, claim, card_cond)
    assert qm_fixed["population"] == "no"
