"""Method v3, step 2: templates render, v3 extraction fields are checked against the abstract, alternatives keep only real support."""
import json

from hyparena.card.llm import render
from hyparena.card.models import EvidenceRecord, HypothesisCard
from hyparena.reading.verifier import v3_fields
from tests.whole_system.test_benchmark_run import PILOT_CARD

ABSTRACT = "In this randomized double-blind study, patients were assigned either to treatment (n = 35) or placebo (n = 36). Treatment improved IS (+11.5 ± 17.2; p = 0.041)."


def test_templates_render():
    card = HypothesisCard.model_validate(json.loads(json.dumps(PILOT_CARD)))
    assert "link (method v3)" in render("normalize_card", "v7", text="x", relations="a", hallmarks="b", hint="", history_text="")
    assert "reports_trial" in render("verify_claim", "v6", claim=card.claims[0], claim_plain="x", population="p", intervention="i",
                                     comparator="c", qualifiers="", alternative=False, contrast="", negated=False, endpoint="",
                                     human_healthspan=False, abstracts=[], history_text="")
    out = render("propose_alternatives", "v1", as_of="2018-01-01", claim_plain="x", chain=card.claims, experiment="rct",
                 abstracts=[{"pmid": "1", "year": "2010", "title": "t", "abstract": "a"}], relations="other", history_text="")
    assert "[PMID 1]" in out and "eliminated | weakened | unchanged" in out


def test_v3_fields_keep_only_verbatim_numbers():
    rec = EvidenceRecord(source="PubMed", record_id="PMID:1")
    v3_fields(rec, {"design": "rct", "n_total": 71, "n_quote": "treatment (n = 35) or placebo (n = 36)", "comparison": "between_groups",
                    "effect_reported": "+11.5 ± 17.2", "effect_class": "small", "reports_trial": ""}, ABSTRACT)
    assert rec.design == "rct" and rec.effect_reported == "+11.5 ± 17.2" and rec.comparison == "between_groups"
    assert rec.n_total is None and rec.n_quote                       # 71 is not written in the phrase: the number is dropped
    rec2 = EvidenceRecord(source="PubMed", record_id="PMID:1")
    v3_fields(rec2, {"design": "meta", "n_total": 35, "n_quote": "(n = 35)", "effect_reported": "+99 kg", "effect_class": "huge"}, ABSTRACT)
    assert rec2.n_total == 35 and rec2.design == "unknown" and rec2.effect_reported == "" and rec2.effect_class == "unclear"


def test_proposed_alternatives_keep_only_listed_support():
    from hyparena.alternatives.alternatives_v3 import propose
    from hyparena.llm.fake import FakeLLMClient
    card = HypothesisCard.model_validate(json.loads(json.dumps(PILOT_CARD)))
    alts = propose(FakeLLMClient(0), "deepseek", card, {"123": {"title": "t", "abstract": "a", "year": "2010"}}, "2018-01-01")
    assert len(alts) == 1 and alts[0].support_pmids == ["123"]       # 99999999 was not read; p2 eliminated by both is dropped


def test_v3_pipeline_runs_with_the_fake_llm(monkeypatch):
    from hyparena.pipeline import run
    from hyparena.tools import pubmed
    monkeypatch.setattr(pubmed, "search", lambda *args, **kwargs: [])
    text = "Older adults will store more heat than younger adults during a prolonged simulated heatwave, because sweating declines."
    res = run([text], writer="human_registry", config="configs/runs/v3-flash.yaml", fake=True, as_of="2020-01-01", max_calls=60,
              verifiers=["deepseek"])
    assert res["meta"]["method"] == "v3"
    assert res["meta"]["method_version"] == "v3.13"
    roles = {c.get("role") for c in res["calls"] if c.get("kind") == "llm"}
    assert any(c.get("template") == "normalize_card/v7" for c in res["calls"] if c.get("kind") == "llm")
    assert "propose_alternatives" in roles or res["items"][0]["outcome"] != "ranked"


def test_numbers_written_in_words_are_accepted():
    from hyparena.reading.verifier import words_to_numbers
    assert 163 in words_to_numbers("One hundred and sixty-three outpatients with stable chronic heart failure")
    assert 2290 in words_to_numbers("two thousand two hundred ninety residents")
    rec = EvidenceRecord(source="PubMed", record_id="PMID:1")
    v3_fields(rec, {"n_total": 163, "n_quote": "One hundred and sixty-three outpatients"},
              "METHODS: One hundred and sixty-three outpatients with stable chronic heart failure were enrolled.")
    assert rec.n_total == 163


def test_generation_v4_extends_v3_cleanly():
    from scripts.argon.generation_tasks import _pmids, build_v3, build_v4, format_problems

    a3 = build_v3("a3", "2026-11-27", write=False)
    bs3 = build_v3("bs3", "2026-11-27", write=False)
    a4 = build_v4("a4", "2026-11-27", write=False)
    bs4 = build_v4("bs4", "2026-11-27", write=False)

    # v3 baseline remains free of v4 unresolved_problem field
    assert "unresolved_problem" not in a3["answer_format"]["hypotheses"][0]
    assert "unresolved_problem" not in bs3["answer_format"]["hypotheses"][0]

    # v4 adds exactly the 2 shared requirements (pool diversity + unresolved problem) identically to A4 and BS4
    a4_extra = [x for x in a4["instructions"] if x not in a3["instructions"]]
    bs4_extra = [x for x in bs4["instructions"] if x not in bs3["instructions"]]
    assert len(a4_extra) == 2 and a4_extra == bs4_extra
    assert "fundamentally different" in a4_extra[0]
    assert "unresolved_problem" in a4_extra[1]

    # BS4 differs from A4 solely by the BS card+check block
    assert "card" not in a4["answer_format"]["hypotheses"][0]
    assert "card" in bs4["answer_format"]["hypotheses"][0] and "check" in bs4["answer_format"]["hypotheses"][0]

    # Validator checks unresolved_problem fields and extracts PMIDs
    sample = {
        "hypotheses": [
            {
                "id": f"A4{i}",
                "claim": "c",
                "rationale": "r",
                "experiment": "e",
                "relies_on": [],
                "unresolved_problem": {
                    "problem": "p",
                    "why_unsolved_before_T": "w",
                    "how_this_helps": "h",
                    "papers": [{"pmid": "24866862", "title": "LIFE study"}],
                },
            }
            for i in range(1, 6)
        ]
    }
    assert format_problems("a4", sample) == []
    assert ("24866862", "LIFE study", "unresolved_problem") in _pmids(sample["hypotheses"][0])


def test_generation_v5_extends_v3_cleanly():
    from scripts.argon.generation_tasks import build_v3, build_v5, format_problems

    a3 = build_v3("a3", "2026-11-27", write=False)
    bs3 = build_v3("bs3", "2026-11-27", write=False)
    a5 = build_v5("a5", "2026-11-27", write=False)
    bs5 = build_v5("bs5", "2026-11-27", write=False)

    a5_extra = [x for x in a5["instructions"] if x not in a3["instructions"]]
    bs5_extra = [x for x in bs5["instructions"] if x not in bs3["instructions"]]
    assert len(a5_extra) == 5 and a5_extra == bs5_extra
    assert "same species and biological system" in a5_extra[2]
    assert "n_per_contrast" in a5_extra[3]
    assert "free of inline URLs, PMIDs, or PMCIDs" in a5_extra[4]
    assert "card" not in a5["answer_format"]["hypotheses"][0]
    assert "card" in bs5["answer_format"]["hypotheses"][0] and "check" in bs5["answer_format"]["hypotheses"][0]

    clean_sample = {
        "hypotheses": [
            {
                "id": f"A5{i}",
                "claim": "c",
                "rationale": "r",
                "experiment": "e",
                "relies_on": [],
                "unresolved_problem": {
                    "problem": "p",
                    "why_unsolved_before_T": "w",
                    "how_this_helps": "h",
                    "papers": [{"pmid": "24866862", "title": "LIFE study"}],
                },
            }
            for i in range(1, 6)
        ]
    }
    assert format_problems("a5", clean_sample) == []
    dirty = json.loads(json.dumps(clean_sample))
    dirty["hypotheses"][0]["rationale"] = "Prior work (PMID: 24866862) showed..."
    assert any("inline URL/PMID/PMCID" in msg for msg in format_problems("a5", dirty))


