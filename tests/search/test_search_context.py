from hyparena.card import llm
from hyparena.card.models import Claim, HypothesisCard
from hyparena.search.search import ALTERNATIVE_NOTE, model_queries
from hyparena.reading.verifier import queries

CARD = HypothesisCard.model_validate({
    "id": "H-1", "hypothesis_type": "interventional", "claim_plain": "Squats improve SPPB in pre-sarcopenia.",
    "pico": {"population": {"label": "older adults with pre-sarcopenia"}, "intervention": [{"type": "other", "label": "squat exercise"}],
             "outcome": {"endpoint": "healthspan", "metric": "SPPB; body composition"}},
    "claims": [{"id": "c1", "subject": {"label": "squat exercise"}, "relation": "improves_healthspan_in", "object": {"label": "human"},
                "role": "outcome", "link": "outcome", "source_span": "x"}]})


def _seen(monkeypatch):
    from hyparena.search import search_vocab

    # Only the context sent to the query writer is under test.
    monkeypatch.setattr(search_vocab, "mesh_terms", lambda *a, **kw: [])
    seen = {}

    def fake_ask(client, **k):
        seen.update(k["variables"])
        return {"queries": ["a"]}, "f"
    monkeypatch.setattr(llm, "ask", fake_ask)
    return seen


def test_an_alternative_is_searched_on_its_own_terms(monkeypatch):
    seen = _seen(monkeypatch)
    alt = Claim(id="p2", subject={"label": "attention and supervision"}, relation="improves_healthspan_in",
                object={"label": "physical performance"}, role="premise", source_span="", note=ALTERNATIVE_NOTE)
    model_queries(None, "f", frozenset(), alt, CARD, "2026-11-06")
    assert seen["intervention"] == "attention and supervision" and seen["outcome"] == "physical performance"
    assert "squat" not in seen["claim_plain"].lower()


def test_a_hypothesis_claim_keeps_the_hypothesis_context(monkeypatch):
    seen = _seen(monkeypatch)
    model_queries(None, "f", frozenset(), CARD.claims[0], CARD, "2026-11-06")
    assert seen["intervention"] == "squat exercise" and seen["claim_plain"].startswith("Squats")


def test_keyword_queries_add_lifespan_only_to_lifespan_claims():
    assert not any("lifespan" in q for q in queries(CARD.claims[0], CARD))
    life = Claim(id="c9", subject={"label": "squat exercise"}, relation="extends_lifespan_in", object={"label": "mouse"},
                 role="premise", source_span="")
    assert any("lifespan" in q for q in queries(life, CARD))


def test_the_outcome_line_is_the_link_own_object(monkeypatch):
    seen = _seen(monkeypatch)
    c2 = Claim(id="c2", subject={"label": "squat exercise"}, relation="changes_biomarker", object={"label": "body composition"},
               role="premise", link="outcome", source_span="x")
    model_queries(None, "f", frozenset(), c2, CARD, "2026-11-06")
    assert seen["outcome"] == "body composition"
    c1 = CARD.claims[0].model_copy(update={"qualifiers": {"measure": "physical performance"}})
    model_queries(None, "f", frozenset(), c1, CARD, "2026-11-06")
    assert seen["outcome"] == "physical performance"


def test_normalizer_v11_asks_for_a_direction_on_value_links():
    from hyparena.llm.prompts import render
    t = render("normalize_card", "v11", text="x", relations="promotes, changes_biomarker", hallmarks="", hint="", history_text="")
    assert "use changes_biomarker only when the text gives no direction" in t


def test_the_reader_is_told_a_competitor_counts_only_by_its_own_part():
    from hyparena.llm.prompts import render
    alt = Claim(id="p2", subject={"label": "attention"}, relation="improves_healthspan_in", object={"label": "human"},
                role="premise", source_span="", note=ALTERNATIVE_NOTE)
    base = dict(claim=alt, negated=False, alternative=False, human_healthspan=False, contrast="", qualifiers="", endpoint="",
                claim_plain="x", population="p", intervention="i", comparator="c", abstracts=[], history_text="")
    assert "COMPETING EXPLANATION" in render("verify_claim", "v9", competitor=True, **base)
    assert "COMPETING EXPLANATION" not in render("verify_claim", "v9", competitor=False, **base)


def test_estimand_v2_takes_the_least_clinical_of_several_primary_outcomes():
    from hyparena.llm.prompts import render
    assert "the LEAST clinical of them" in render("estimand", "v2", text="x", history_text="")
