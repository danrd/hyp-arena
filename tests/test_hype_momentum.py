"""Regression tests for 3-pillar `hype_momentum` and `_target_entities` procedure-fallback guard."""
from hyparena.card.models import Claim, HypothesisCard
from hyparena.scoring import trend_genetics as tg


def test_procedure_card_does_not_inherit_disease_target_fallback():
    """Behavioral/exercise/hospital programmes must NOT fall back to generic disease outcomes
    like `sarcopenia` or `frailty` in `attention_queries`."""
    card = HypothesisCard(
        id="H_PROC",
        hypothesis_type="interventional",
        claim_plain="Standard hospital physiotherapy reduces sarcopenia in older adults",
        pico={
            "population": {"who": "older adults", "condition": "sarcopenia"},
            "intervention": [{"type": "procedure", "label": "standard hospital physiotherapy"}],
            "outcome": {"label": "sarcopenia"},
        },
        claims=[
            Claim(id="c1", subject="standard hospital physiotherapy", relation="suppresses", object="sarcopenia", link="step", role="mechanism"),
            Claim(id="c2", subject="standard hospital physiotherapy", relation="improves_healthspan_in", object="human", link="outcome", role="outcome"),
        ],
    )
    assert tg._target_entities(card) == []
    qs = tg.attention_queries(card)
    assert all('"sarcopenia"[tiab]' != q[0].lower() for q in qs)


def test_hype_entity_aliases_strips_salts_and_greek():
    card = HypothesisCard(
        id="H_HMB",
        hypothesis_type="interventional",
        claim_plain="Calcium β-hydroxy-β-methylbutyrate improves muscle strength",
        pico={"intervention": [{"type": "compound", "label": "calcium β-hydroxy-β-methylbutyrate"}]},
    )
    term, aliases, _ = tg.hype_entity_aliases(card)
    assert term == "calcium β-hydroxy-β-methylbutyrate"
    assert any("beta-hydroxy-beta-methylbutyrate" in a.lower() for a in aliases)


def test_hype_momentum_equal_pillars_wiki_rename_guard_and_zero_fill(monkeypatch):
    card = HypothesisCard(
        id="H_OMEGA",
        hypothesis_type="interventional",
        claim_plain="Omega-3 improves cardiovascular health",
        pico={"intervention": [{"type": "compound", "label": "omega-3"}]},
    )
    monkeypatch.setattr(tg, "attention_momentum", lambda *a, **k: (0.12, {"score": 0.12}))
    monkeypatch.setattr(
        tg, "nih_reporter_count",
        lambda q, fys: (100000, 0.0) if not q else ((300, 0.04) if max(fys) == 2026 else (300, 0.0)),
    )
    monkeypatch.setattr(
        tg, "hn_algolia_count",
        lambda q, lo, hi: 1000000 if not q else (8 if lo.startswith("2023") else 0),
    )
    monkeypatch.setattr(tg, "wiki_resolve_title", lambda aliases: "Omega−3 fatty acid")
    # Renamed Wikipedia page: 0 views in window B, 136k in window A -> must be blocked!
    monkeypatch.setattr(tg, "wiki_pageviews_sum", lambda t, lo, hi: 136000 if lo.startswith("2023") else 0)

    raw, diag = tg.hype_momentum(card, "2026-11-06")
    assert raw is not None
    assert diag["community"]["wiki"].get("flag") == "rename_or_new_page_blocked"
    assert "growth" not in diag["community"]["wiki"]
    # HN 0->8 with Laplace +5 smoothing gives log(13/5) = ~0.955 (not +2.20!)
    assert 0.85 < diag["community"]["hn"]["growth"] < 1.05
    assert diag["n_pillars"] == 3
    assert 0.5 < diag["hype_01"] < 0.7

    # Missing P2 & P3 -> zero-fill divides by 3 instead of letting P1 alone dominate
    monkeypatch.setattr(tg, "nih_reporter_count", lambda *a, **k: (0, 0.0))
    monkeypatch.setattr(tg, "hn_algolia_count", lambda *a, **k: 0)
    monkeypatch.setattr(tg, "wiki_resolve_title", lambda aliases: "")
    raw_p1_only, diag_p1 = tg.hype_momentum(card, "2026-11-06")
    assert diag_p1["n_pillars"] == 1
    assert raw_p1_only == round(0.12 / 3.0, 4)
