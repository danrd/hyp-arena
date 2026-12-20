from hyparena.reports import analyze
from hyparena.scoring import rules_v3 as r3
from hyparena.card.models import ClaimVerification
from tests.scoring.test_rules_v3 import card, claim, rec


def _case():
    c = card([claim("c1", "x", "activates", "AMPK", "engagement"),
              claim("c2", "AMPK", "suppresses", "senescent cells", "pathway", hallmark="cellular_senescence"),
              claim("c3", "x", "improves_healthspan_in", "human", "outcome", "outcome")],
             [{"id": "p1", "subject": {"label": "exercise"}, "relation": "other", "object": {"label": "function"},
               "support_pmids": ["9"], "on_positive": "eliminated", "on_negative": "unchanged"}])
    cvs = [ClaimVerification(id="c1", evidence=[rec(1, "animal", n=40, effect="large"), rec(2, "animal", n=40, effect="large")]),
           ClaimVerification(id="c3", evidence=[rec(3, "rct", n=120)])]
    alts = {"p1": ClaimVerification(id="p1", evidence=[rec(9, "observational", n=300)])}
    return c, cvs, alts


def test_report_explains_the_scores_and_points_at_the_weakest_link(monkeypatch):
    monkeypatch.setattr(r3, "established_by_approval", lambda claim, card: False)
    c, cvs, alts = _case()
    rep = analyze.build(c, cvs, alts, variant="v3.1", unit="U1", pool={"U1": 0.0, "U2": 1.0})
    res = r3.evaluate(c, cvs, alts, variant="v3.1")
    assert rep["summary"]["V"] == res.V and rep["summary"]["rank"] == {"place": 2, "of": 2}
    assert [r["id"] for r in rep["chain"]] == ["c1", "c2", "c3"]
    assert rep["chain"][0]["records"][0]["pmid"] in ("1", "2")
    assert any("weakest link is c2" in w for w in rep["why"])
    gain = rep["improve"][0]
    assert "c2" in gain["action"] and gain["V_if_done"] > res.V
    md = analyze.markdown(rep)
    for h in ("## 1. Summary", "## 2. Mechanism chain", "## 3. Why this score", "## 4. What to improve", "## 5. Limitations",
              "## 6. Provenance"):
        assert h in md


def test_analyze_v6_build_and_from_run_autodetect(monkeypatch):
    from hyparena import METHOD_V5_VERSION
    from hyparena.scoring import rules_v5 as r5

    monkeypatch.setattr(r3, "established_by_approval", lambda claim, card: False)
    c, cvs, alts = _case()
    v5_res = r5.evaluate(c, cvs, alts, as_of="2026-12-01")
    rep = analyze.build(c, cvs, alts, variant="v6", unit="U1", meta={"as_of": "2026-12-01"})
    assert rep["variant"] == METHOD_V5_VERSION == "v6.0"
    assert rep["summary"]["method_version"] == "v6.0"
    assert rep["summary"]["adequacy"] == v5_res.adequacy
    assert rep["summary"]["chain_state"] == v5_res.chain_state
    assert rep["summary"]["feasibility"] == v5_res.feasibility
    assert rep["summary"]["gate"] == v5_res.gate
    assert "rules_v5" in rep["provenance"]["rules"]
    md = analyze.markdown(rep)
    assert "Balance =" in md and "adequacy =" in md and "feasibility =" in md
    for h in ("## 1. Summary", "## 2. Mechanism chain", "## 3. Why this score", "## 4. What to improve", "## 5. Limitations",
              "## 6. Provenance"):
        assert h in md

    # Auto-detection from a saved v6.0 pipeline run
    saved_run = {
        "meta": {"method": "v5", "method_version": "v6.0", "as_of": "2026-12-01"},
        "items": [{
            "id": "H01",
            "text": "Randomized trial of x in older adults.",
            "card": c.model_dump(by_alias=True),
            "verification": {"claims": [cv.model_dump(by_alias=True) for cv in cvs]},
            "v3_alternatives": {k: v.model_dump(by_alias=True) for k, v in alts.items()},
            "v5": v5_res.as_dict(),
            "novelty_v52": {"novelty_label": "new_combination", "novelty_score": 0.65, "total_gap": 3},
        }],
    }
    reps = analyze.from_run(saved_run)  # default variant="auto"
    assert len(reps) == 1
    assert reps[0]["variant"] == "v6.0"
    assert reps[0]["summary"]["N"] == "new_combination"
    assert reps[0]["summary"]["rank"] == {"place": 1, "of": 1}
