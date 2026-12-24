"""Unit tests for local ONNX `MedCPT-Cross-Encoder + BM25 RRF` unified reranking (`hyparena/search/medcpt.py`)."""
from __future__ import annotations

from types import SimpleNamespace

from hyparena.card.models import HypothesisCard
from hyparena.llm.fake import FakeLLMClient
from hyparena.search import medcpt, search


def _sample_card() -> HypothesisCard:
    return HypothesisCard.model_validate({
        "id": "T_MC",
        "hypothesis_type": "interventional",
        "claim_plain": "Sirolimus improves gait speed and extends lifespan in older adults via mTORC1 inhibition.",
        "pico": {
            "intervention": [{"label": "sirolimus"}],
            "population": {"who": "older adults", "condition": "frailty"},
            "outcome": {"label": "gait speed"},
        },
        "claims": [
            {
                "id": "c1",
                "subject": {"label": "sirolimus"},
                "relation": "improves_healthspan_in",
                "object": {"label": "human"},
                "qualifiers": {"measure": "gait speed"},
                "source_span": "x",
                "role": "outcome",
            },
            {
                "id": "c2",
                "subject": {"label": "sirolimus"},
                "relation": "suppresses",
                "object": {"label": "mTORC1"},
                "source_span": "y",
                "role": "mechanism",
            },
        ],
    })


def test_rrf_fuse_prefers_consensus_and_weights_medcpt_higher():
    bm25 = {"p1": 10.0, "p2": 5.0, "p3": 1.0}
    mc = {"p1": 0.1, "p2": 5.0, "p3": 8.0}
    # p3 is rank 0 in MedCPT (w=1.0 -> 1/31) and rank 2 in BM25 (w=0.5 -> 0.5/33) = 0.0474
    # p2 is rank 1 in MedCPT (1/32) and rank 1 in BM25 (0.5/32) = 0.0469
    # p1 is rank 2 in MedCPT (1/33) and rank 0 in BM25 (0.5/31) = 0.0464
    fused = medcpt.rrf_fuse(bm25, mc, w_medcpt=1.0, w_bm25=0.5, rrf_k=30)
    assert fused == ["p3", "p2", "p1"]


def test_select_unified_deduplicates_and_protects_curated_leads():
    bm25_orders = {
        "c1": ["101", "102", "103", "104"],
        "c2": ["102", "103", "105", "106"],  # 102 and 103 overlap with c1
    }
    recs = {p: {"title": f"Paper {p}", "abstract": f"Abstract {p}"} for p in ["101", "102", "103", "104", "105", "106", "999"]}
    scored_docs: list[str] = []

    def fake_score(query: str, docs: list[str]) -> list[float]:
        scored_docs.extend(docs)
        # Score 105 highest, 102 second, 999 lowest
        score_map = {"Paper 105": 9.0, "Paper 102": 8.0, "Paper 101": 7.0, "Paper 103": 6.0, "Paper 104": 5.0, "Paper 106": 4.0, "Paper 999": -5.0}
        return [score_map[d.split(".")[0]] for d in docs]

    selected, scores = medcpt.select_unified(
        bm25_orders, recs, "sirolimus gait speed",
        curated_pmids=["999"], top_k=3, score_fn=fake_score,
    )
    # 6 unique from orders + 1 curated = 7 unique scored (instead of 8 raw + 1)
    assert len(scored_docs) == 7
    assert len(scores) == 7
    assert len(selected) == 3
    # Curated lead 999 MUST survive inside top_k=3 even with lowest score
    assert "999" in selected
    # Top MedCPT+BM25 consensus paper (102 or 105) must lead
    assert selected[0] in ("102", "105")


def test_retrieve_unified_medcpt_deduplicates_without_llm_relevance_calls(monkeypatch):
    from hyparena.tools import pubmed

    card = _sample_card()
    monkeypatch.setattr(search, "model_queries", lambda *a, **k: ["sirolimus[tiab]"])
    monkeypatch.setattr(search, "_dated", lambda p, as_of: list(p))
    monkeypatch.setattr(search, "_links", lambda p, n: [])
    # Overlapping pools across c1 and c2
    call_n = {"n": 0}
    def fake_pm_search(q, retmax=8, as_of=None):
        call_n["n"] += 1
        return (["1001", "1002", "1003", "1004"] if call_n["n"] <= 2 else ["1002", "1003", "1005", "1006"])[:retmax]
    monkeypatch.setattr(pubmed, "search", fake_pm_search)
    monkeypatch.setattr(pubmed, "fetch", lambda ps: {p: {"title": f"sirolimus study {p}", "abstract": "sirolimus gait mTOR", "year": "2020"} for p in ps})

    # Paid relevance() MUST NEVER be called in unified_medcpt mode
    def fail_relevance(*a, **k):
        raise AssertionError("Paid relevance() must not be called in unified_medcpt mode")
    monkeypatch.setattr(search, "relevance", fail_relevance)

    sources = SimpleNamespace(
        ctgov_trial_leads=lambda *a, **k: ["88881"],
        drugage_leads=lambda *a, **k: {"pmids": [], "records": []},
        opengenes_leads=lambda *a, **k: [],
        pubtator_leads=lambda *a, **k: [],
        europe_pmc_leads=lambda *a, **k: [],
    )
    log: list = []
    per_claim = search.retrieve_unified_medcpt(
        FakeLLMClient(seed=1), "google", frozenset(), card.claims, card, "2022-01-01",
        log=log, sources=sources, top_k=4,
        score_fn=lambda q, docs: [float(len(docs) - i) for i in range(len(docs))],
    )
    assert set(per_claim.keys()) == {"c1", "c2"}
    assert "88881" in per_claim["c1"] or "88881" in per_claim["c2"]
    u_logs = [e for e in log if e.get("kind") == "search_unified_medcpt"]
    assert len(u_logs) == 1
    assert u_logs[0]["dedup_saved"] > 0
    assert u_logs[0]["external_selected"].get("88881") == "ctgov"


def test_retrieve_filtered_medcpt_falls_back_to_llm_when_unavailable(monkeypatch):
    from hyparena.tools import pubmed

    card = _sample_card()
    monkeypatch.setattr(search, "model_queries", lambda *a, **k: ["sirolimus[tiab]"])
    monkeypatch.setattr(search, "_dated", lambda p, as_of: list(p))
    monkeypatch.setattr(search, "_links", lambda p, n: [])
    monkeypatch.setattr(pubmed, "search", lambda q, retmax=8, as_of=None: ["1001", "1002", "1003"][:retmax])
    monkeypatch.setattr(pubmed, "fetch", lambda ps: {p: {"title": f"sirolimus {p}", "abstract": "sirolimus", "year": "2020"} for p in ps})
    monkeypatch.setattr(medcpt, "is_available", lambda: False)
    monkeypatch.setattr(search, "relevance", lambda *a, **k: {"1001": 3, "1002": 2, "1003": 0})

    log: list = []
    got = search.retrieve_filtered(
        FakeLLMClient(seed=1), "google", frozenset(), card.claims[0], card, "2022-01-01",
        log=log, reranker="medcpt",
    )
    assert got == ["1001", "1002"]
    f = [e for e in log if e.get("kind") == "search_filter"][0]
    assert f["reranker"] == "llm_fallback"


def test_verifier_unified_medcpt_falls_back_gracefully_when_onnx_missing(monkeypatch):
    from hyparena.reading import verifier

    card = _sample_card()
    monkeypatch.setattr(medcpt, "is_available", lambda: False)
    seen_modes: list[str] = []

    def fake_verify_claim(client, family, avoid, claim, card, as_of=None, **kw):
        seen_modes.append(kw.get("search", ""))
        from hyparena.card.models import ClaimVerification
        return ClaimVerification(id=claim.id)

    monkeypatch.setattr(verifier, "verify_claim", fake_verify_claim)
    log: list = []
    verifier.verify(FakeLLMClient(seed=1), ["google"], "openai", card, as_of="2022-01-01",
                    log=log, search="unified_medcpt", probes=False)
    assert seen_modes == ["filtered", "filtered"]
    fb = [e for e in log if e.get("kind") == "search_fallback"]
    assert len(fb) == 1 and fb[0]["from"] == "unified_medcpt" and fb[0]["to"] == "filtered"


def test_select_onnx_providers_prefers_gpu_when_available():
    assert medcpt.select_onnx_providers(["CPUExecutionProvider", "DmlExecutionProvider"]) == [
        "DmlExecutionProvider",
        "CPUExecutionProvider",
    ]
    assert medcpt.select_onnx_providers(["CPUExecutionProvider", "CUDAExecutionProvider", "DmlExecutionProvider"]) == [
        "CUDAExecutionProvider",
        "DmlExecutionProvider",
        "CPUExecutionProvider",
    ]
    assert medcpt.select_onnx_providers(["CPUExecutionProvider", "DmlExecutionProvider"], prefer_gpu=False) == [
        "CPUExecutionProvider",
    ]


def test_medcpt_rejects_broken_quantized_onnx_file():
    import pytest

    with pytest.raises(ValueError, match="model_quantized.onnx"):
        medcpt.MedCPTReranker(model_file="onnx/model_quantized.onnx")


def test_select_unified_balanced_three_way_rrf_lifts_tier0_candidates():
    bm25_orders = {"c1": ["101", "102", "103"], "c2": ["101", "104"]}
    recs = {p: {"title": f"Paper {p}", "abstract": f"Abstract {p}"} for p in ["101", "102", "103", "104", "777", "778"]}
    # Tier 0 supplies brand-new gold paper 777 at rank 0 and MedCPT scores it highest!
    score_map = {"Paper 777": 11.0, "Paper 101": 8.0, "Paper 102": 5.0, "Paper 103": 2.0, "Paper 104": 1.0, "Paper 778": -2.0}
    selected, scores = medcpt.select_unified(
        bm25_orders,
        recs,
        "sirolimus gait speed",
        tier0_pmids=["777", "778"],
        top_k=3,
        score_fn=lambda q, docs: [score_map[d.split(".")[0]] for d in docs],
    )
    assert "777" in scores and "778" in scores
    assert selected[0] == "777"
    assert "778" not in selected


def test_retrieve_unified_medcpt_merges_tier0_candidates_and_routes_to_outcome(monkeypatch):
    from hyparena.tools import pubmed

    card = _sample_card()
    monkeypatch.setattr(search, "model_queries", lambda *a, **k: ["sirolimus[tiab]"])
    monkeypatch.setattr(search, "_dated", lambda ps, as_of: [p for p in ps if p != "99999"])
    monkeypatch.setattr(search, "_links", lambda p, n: [])
    monkeypatch.setattr(pubmed, "search", lambda q, retmax=8, as_of=None: ["1001", "1002"][:retmax])
    monkeypatch.setattr(
        pubmed,
        "fetch",
        lambda ps: {p: {"title": f"sirolimus study {p}", "abstract": "sirolimus gait speed mTOR", "year": "2020"} for p in ps},
    )

    # Tier 0 returns: 77777 (new gold), 99999 (post-cutoff -> filtered by _dated), 88888 (in avoid -> dropped)
    def fake_tier0(q, as_of=None, top_k=100):
        return ["77777", "99999", "88888", "1001"][:top_k]

    log: list = []
    per_claim = search.retrieve_unified_medcpt(
        FakeLLMClient(seed=1),
        "google",
        frozenset({"88888"}),
        card.claims,
        card,
        "2022-01-01",
        log=log,
        top_k=3,
        tier0_provider=fake_tier0,
        tier0_top_k=10,
        score_fn=lambda q, docs: [12.0 if "77777" in d else 1.0 for d in docs],
    )
    # 77777 MUST enter outcome claim c1, while post-cutoff 99999 and avoided 88888 MUST be excluded
    assert "77777" in per_claim["c1"]
    assert "99999" not in per_claim["c1"]
    assert "88888" not in per_claim["c1"]
    u_log = [e for e in log if e.get("kind") == "search_unified_medcpt"][0]
    assert u_log["tier0_candidates"] == 2  # 77777 + 1001
    assert u_log["tier0_new_abstracts"] == 1  # only 77777 needed fetching
    assert set(u_log["tier0_selected"]) == {"77777", "1001"}
    assert u_log["external_selected"].get("77777") == "tier0"
