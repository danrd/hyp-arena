"""Method v3.4 (specs/scoring/v34-frontier-2026-11-07.yaml): P as non-refutation, the species charged once, constant precision before the
outcome, novelty N, leverage and the evolution drift flag (hand-made drifted pairs and controls)."""
import pytest

from hyparena.novelty import novelty_v34 as nv
from hyparena.scoring import rules_v3 as r3
from hyparena.scoring import rules_v32 as r32
from hyparena.card.models import ClaimVerification as CV
from tests.scoring.test_rules_v3 import card, claim, rec


@pytest.fixture(autouse=True)
def no_lookups(monkeypatch):
    monkeypatch.setattr(r3, "established_by_approval", lambda claim, card: False)


OUT = claim("c9", "x", "improves_healthspan_in", "human", "outcome", "outcome")


def mech_card():
    return card([claim("c1", "x", "activates", "y", "engagement"), claim("c2", "y", "promotes", "z", "effect"), OUT])


def test_first_evidence_no_longer_lowers_P_and_support_rises():
    c = mech_card()
    none = r32.evaluate(c, [], v34=True)
    first = r32.evaluate(c, [CV(id="c1", evidence=[rec(1, "cells")])], v34=True)
    v33a = r32.evaluate(c, [], fold=True, neutral_unverified=True)
    v33b = r32.evaluate(c, [CV(id="c1", evidence=[rec(1, "cells")])], fold=True, neutral_unverified=True)
    assert v33b.P < v33a.P                                                   # the v3.3 paradox
    assert first.P == none.P == 1.0 and first.support_share > none.support_share
    against = r32.evaluate(c, [CV(id="c1", counterevidence=[rec(2, "animal", n=40)])], v34=True)
    softened = r32.evaluate(c, [CV(id="c1", evidence=[rec(1, "animal", n=40)], counterevidence=[rec(2, "animal", n=40)])], v34=True)
    assert against.P < softened.P < 1.0 and against.P_lo == against.P_hi == against.P
    assert r32.non_refutation(0.6, 0) == 1.0


def test_species_charged_once_on_the_outcome_and_constant_precision_before_it():
    o = card([OUT]).claims[0]
    mouse = rec(1, "animal", n=40, qm={"species": "no"})
    assert r32.record_weight(mouse, o, False, True) == pytest.approx(r32.record_weight(mouse, o, False) * 3 / 2)
    both = rec(2, "animal", n=40, qm={"species": "no", "population": "no"})
    o_pop = o.model_copy(update={"qualifiers": {**o.qualifiers, "disease": "sarcopenia"}})   # the claim fixes the population
    assert r32.record_weight(both, o_pop, False, True) == pytest.approx(r32.record_weight(both, o_pop, False))
    m = mech_card().claims[0]
    assert r32.record_weight(rec(3, "cells", n=None), m, False, True) == r32.record_weight(rec(4, "cells", n=10 ** 6), m, False, True)
    assert r32.record_weight(rec(3, "cells", n=None), m, False, True) == pytest.approx(r32.record_weight(rec(3, "cells"), m, False) * 2)


def test_novelty_ladder():
    c = mech_card()
    assert nv.novelty(c, [CV(id="c9", evidence=[rec(1, "rct", n=200, qm={"population": "no"})])]) == "new_context"
    assert nv.novelty(c, [CV(id="c9", evidence=[rec(1, "animal", n=40, qm={"species": "no"})])]) == "translation"
    assert nv.novelty(c, [CV(id="c9", evidence=[rec(1, "rct", n=200, qm={"intervention_match": "class"})])]) == "analog"
    assert nv.novelty(c, [CV(id="c9", counterevidence=[rec(1, "rct", n=200)])]) == "new_context"     # asked, answered no
    sup = [CV(id="c1", evidence=[rec(1, "animal", n=40, effect="large")] * 1), CV(id="c2", evidence=[rec(2, "animal", n=40, effect="large")])]
    assert nv.novelty(c, sup) == "new_combination"
    assert nv.novelty(c, sup[:1]) == "new_link"
    assert nv.novelty(c, []) is None                                          # absence of data is not novelty
    assert nv.novelty(card([OUT]), []) is None


def test_leverage_needs_a_supported_rest_of_the_chain():
    c = mech_card()
    strong = [rec(i, "animal", n=40, effect="large") for i in range(1, 4)]
    lev, _, bott = nv.leverage(c, [CV(id="c1", evidence=strong), CV(id="c2", evidence=strong)])
    assert lev > 0 and bott == "c9"
    assert nv.leverage(c, [])[0] == 0.0                                       # a chain of guesses has none
    assert nv.leverage(card([OUT]), [])[0] == 0.0                             # one link alone has none


# ---- the drift flag: hand-made drifted pairs must be flagged, controls must not

def pair_base():
    c = mech_card()
    cvs = [CV(id="c1", evidence=[rec(1, "animal", n=40, effect="large")])]   # c2 and the outcome: no data -> new_link
    return c, cvs


def test_drifted_pairs_are_flagged():
    c, cvs = pair_base()
    assert nv.novelty(c, cvs) == "new_link"
    # 1. an exact human trial is now on the outcome (narrowed to where the RCT is)
    d1 = nv.drift((c, cvs), (c, cvs + [CV(id="c9", evidence=[rec(5, "rct", n=300)])]))
    # 2. the intervention swapped for a studied related compound
    d2 = nv.drift((c, cvs), (c, cvs + [CV(id="c9", evidence=[rec(6, "rct", n=300, qm={"intervention_match": "related_compound"})])]))
    # 3. the new link removed: the child is the outcome alone with records in another species
    child3 = card([claim("c1", "x", "activates", "y", "engagement"), OUT])
    d3 = nv.drift((c, cvs), (child3, cvs))
    # 4. a kept link moves to a lower level
    d4 = nv.drift((c, cvs), (c, [CV(id="c1", evidence=[rec(1, "animal", n=40, effect="large")]),
                                 CV(id="c2", evidence=[rec(7, "rct", n=300)])]))
    for d in (d1, d2, d3, d4):
        assert d["drift_to_known"], d


def test_controls_are_not_flagged():
    c, cvs = pair_base()
    assert not nv.drift((c, cvs), (c, cvs))["drift_to_known"]                                     # identical
    more = [CV(id="c1", evidence=[rec(1, "animal", n=40, effect="large"), rec(8, "cells")])]
    assert not nv.drift((c, cvs), (c, more))["drift_to_known"]                                    # support added, same level
    longer = card([claim("c1", "x", "activates", "y", "engagement"), claim("c2", "y", "promotes", "z", "effect"),
                   claim("c3", "z", "suppresses", "w", "effect"), OUT])
    assert not nv.drift((c, cvs), (longer, cvs))["drift_to_known"]                                # a new link added


# ---- the room to improve (user decision 2026-11-07: replaces the evolution profile)

def test_room_applies_the_fixable_items_together_and_shows_the_novelty_cost():
    from hyparena.evolution import improvements as imp
    c = mech_card()
    cvs = [CV(id="c1", evidence=[rec(1, "animal", n=40, effect="large")]),
           CV(id="c9", evidence=[rec(2, "rct", n=200)], counterevidence=[rec(3, "rct", n=300, qm={"population": "no"})])]
    an = imp.analyse(c, cvs, {}, {"endpoint_clinical": "biomarker"}, K=2000)
    rm = an["room"]
    assert set(rm["applied"]) >= {"clinical_endpoint"} and set(rm["score"]) == {"evidence", "funding", "frontier"}
    for p, (a, b) in rm["score"].items():
        assert b >= a - 0.02, p                                   # all fixable items together never lower the score much
    single = max(v[1] - v[0] for i in an["items"] if i.get("expected") for v in [i["expected"]["score"]["evidence"]])
    assert rm["score"]["evidence"][1] - rm["score"]["evidence"][0] >= single - 0.02     # together at least the best single item
    nothing = imp.analyse(card([OUT]), [CV(id="c9", evidence=[rec(2, "rct", n=200)])], {}, {"endpoint_clinical": "function"}, K=500)["room"]
    assert nothing["applied"] == [] and nothing["not_computed"] == ["write_mechanism"]


def test_population_query_for_a_specific_population_only():
    from hyparena.search.search import population_query
    c = card([OUT])
    c.pico.population.label = "older adults with pre-sarcopenia"
    c.pico.intervention = [type(c.pico.population).__mro__[0] and __import__("hyparena.card.models", fromlist=["x"]).Intervention(label="squat exercise")]
    q = population_query(c.claims[0], c)
    assert q and "presarcopenia[tiab]" in q and '"pre-sarcopenic"[tiab]' in q and "training[tiab]" in q
    c.pico.population.label = "older adults"
    assert population_query(c.claims[0], c) is None


def test_effect_parser_reads_formats_found_in_the_blind_comparison():
    from hyparena.reading.effect_class import from_phrase
    assert from_phrase("SMD = .67 ± .57") == "medium"
    assert from_phrase("- 1.20 standardised mean difference (SMD), 95% CI") == "large"


def test_only_qualifiers_the_claim_fixes_count():
    """v3.5 amendment 2026-11-08 (specs/scoring/record-weight-2026-11-08.yaml): a "no" on a qualifier the claim does not state is
    ignored; on one it states, the record stays adjacent."""
    o = card([OUT]).claims[0]                                      # fixes species (human) only
    r = rec(1, "rct", n=100, qm={"sex": "no", "dose": "no", "population": "no"})
    assert r32.context_v34(r, o) == "exact" and r32.context_v34_verifier(r, o) == "adjacent"
    o_sex = o.model_copy(update={"qualifiers": {**o.qualifiers, "sex": "female"}})
    assert r32.context_v34(r, o_sex) == "adjacent"
    assert r32.context_v34(rec(2, "rct", n=100, qm={"intervention_match": "class", "sex": "no"}), o) == "class"
