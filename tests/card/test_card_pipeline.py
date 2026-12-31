"""Pipeline machinery with the fake LLM and stubbed sources (no network)."""
from hyparena import pipeline
from hyparena.reading import sources, verifier
from hyparena.tools import pubmed

ABSTRACT = {"pmid": "1", "title": "A fake compound extends lifespan in mice.", "year": "2020", "pubtypes": ["Journal Article"],
            "abstract": "We show that the fake compound extends median lifespan of mice by 12%.", "first_author": "X", "journal": "J"}


def test_pipeline_fake(monkeypatch):
    monkeypatch.setattr(pubmed, "search", lambda q, retmax=8, as_of=None: ["1"])
    monkeypatch.setattr(pubmed, "fetch", lambda ids: {"1": ABSTRACT})
    monkeypatch.setattr(verifier, "drugage_records", lambda claim, allowed=None, cid=None: ([], []))
    res = pipeline.run(["The fake compound extends the lifespan of mice.", "Another fake compound helps old mice."],
                       fake=True, K=2000, dedup=False)        # the fake normalizer gives the same card twice
    assert [x["outcome"] for x in res["items"]] == ["ranked", "ranked"]
    assert set(res["ranking"]) == {"evidence_first", "cheap_feasible", "fundamental"}
    x = res["items"][0]
    assert x["card"]["claims"][0]["source_span"] in x["text"]
    assert x["extra"] == {"human_safety": True} and x["indicators"]["path_to_human"] in ("0", "1")
    assert res["outcome_counts"]["ranked"] == 2 and res["awaiting_refinement"] == [] and res["unparsed"] == []
    assert any(c["kind"] == "search" for c in res["calls"]) and any(c.get("role") == "normalize_card" for c in res["calls"])


def test_quote_must_be_verbatim():
    probs = verifier._validate({"records": [{"pmid": "1", "quote": "extends median lifespan of mice by 12%"},
                                            {"pmid": "1", "quote": "doubles lifespan"}]}, {"1": ABSTRACT})
    assert len(probs) == 1 and "verbatim" in probs[0]


def _fixture_card(name):
    from pathlib import Path

    import yaml

    from hyparena.card.models import HypothesisCard
    d = yaml.safe_load((Path(__file__).parents[1] / "fixtures" / "cards" / f"{name}.yaml").read_text(encoding="utf-8"))
    return HypothesisCard.model_validate(d["card"])


def _stub(monkeypatch, records):
    monkeypatch.setattr(pubmed, "search", lambda q, retmax=8, as_of=None: ["1"])
    monkeypatch.setattr(pubmed, "fetch", lambda ids: {"1": ABSTRACT})
    monkeypatch.setattr(verifier, "drugage_records", lambda claim, allowed=None, cid=None: ([], []))
    monkeypatch.setattr(verifier, "ask", lambda *a, **k: ({"records": records}, "fake"))


def _record(**kw):
    return {"pmid": "1", "quote": "extends median lifespan of mice by 12%", "quote_role": "finding", "stance": "supports",
            "endpoint": "lifespan", "species": "mouse", **kw}


def test_rejected_alternative_is_verified(monkeypatch):
    card = _fixture_card("ex3_rapamycin_mechanism")
    qs = verifier.queries(card.declared_alternatives[0], card)
    assert qs[0] == "rapamycin slows aging mice NOT review[pt]" and "rapamycin slows aging mice" in qs
    asked = []
    monkeypatch.setattr(pubmed, "search", lambda q, retmax=8, as_of=None: (asked.append(retmax), [])[1])
    monkeypatch.setattr(verifier, "drugage_records", lambda claim, allowed=None, cid=None: ([], []))
    verifier.verify_claim(None, "google", frozenset(), card.declared_alternatives[0], card)
    assert set(asked) == {verifier.ALTERNATIVE_RETMAX}           # Y is searched wider (spec 7, 2026-10-21)
    _stub(monkeypatch, [])
    ver = verifier.verify(None, ["google"], "openai", card)
    assert [cv.id for cv in ver.claims] == ["c1", "c2", "a1"]
    assert all(cv.claim is None for cv in ver.claims)


def test_inherited_mismatch_is_a_soft_refusal(monkeypatch):
    card = _fixture_card("ex2_senolytics_function")
    c1 = card.claims[0]                                   # species human inherited from PICO
    _stub(monkeypatch, [_record(qualifiers_match={"species": "no"})])
    cv = verifier.verify_claim(None, "google", frozenset(), c1, card)
    assert not cv.evidence and not cv.counterevidence
    assert [r.type for r in cv.refusals] == ["inherited_mismatch"]
    c4 = card.claims[3]                                   # species stated in the span (object): an ordinary record
    cv = verifier.verify_claim(None, "google", frozenset(), c4, card)
    assert len(cv.evidence) == 1 and not cv.refusals


def test_unknown_comparator_is_not_a_mismatch(monkeypatch):
    card = _fixture_card("ex5_resveratrol_endpoint")
    _stub(monkeypatch, [_record(stance="refutes", qualifiers_match={"species": "yes", "comparator": "no", "age_at_start": "no"})])
    cv = verifier.verify_claim(None, "google", frozenset(), card.claims[0], card)
    qm = cv.counterevidence[0].qualifiers_match
    assert qm["comparator"] == "n/a" and qm["age_at_start"] == "no"   # middle age is stated: a real mismatch stays


def test_truncated_reply_keeps_complete_records():
    full = '{"pmid": "1", "quote": "a", "stance": "supports"}'
    text = '```json\n{"records": [' + full + ', ' + full.replace('"1"', '"2"') + ', {"pmid": "3", "quote": "b", "sta'
    v = verifier.parse_records(text)
    assert [r["pmid"] for r in v["records"]] == ["1", "2"] and v["truncated"]
    assert verifier.parse_records('{"records": []}') == {"records": []}
    assert verifier._validate({"pmid": "1", "quote": "x"}, {"1": ABSTRACT})   # a lone record is not an answer


def test_quote_about_other_organisms_is_a_species_mismatch(monkeypatch):
    card = _fixture_card("ex5_resveratrol_endpoint")
    quote = "Resveratrol extends the lifespan of diverse species including yeast and Drosophila."
    abstract = {**ABSTRACT, "abstract": quote + " " + ABSTRACT["abstract"]}
    _stub(monkeypatch, [_record(quote=quote, qualifiers_match={"species": "yes"})])
    monkeypatch.setattr(pubmed, "fetch", lambda ids: {"1": abstract})
    cv = verifier.verify_claim(None, "google", frozenset(), card.claims[0], card)
    assert cv.evidence[0].qualifiers_match["species"] == "no"
    assert verifier.quote_organisms("in older adults and in mice") == {"human", "mouse"}


def test_cut_off_reply_goes_to_the_fallback_family(monkeypatch):
    card = _fixture_card("ex5_resveratrol_endpoint")
    _stub(monkeypatch, [])
    asked = []

    def ask(client, *, family, **kw):
        asked.append(family)
        return (None, family) if family == "google" else ({"records": [_record()]}, family)

    monkeypatch.setattr(verifier, "ask", ask)
    cv = verifier.verify_claim(None, "google", frozenset(), card.claims[0], card, fallback="zhipu")
    assert asked == ["google", "zhipu"] and len(cv.evidence) == 1


def test_stated_species_is_not_inherited():
    from hyparena.scoring.rules import mark_inherited
    card = _fixture_card("ex1_rapamycin_healthspan")
    c4 = card.claims[3]                                   # span "... in healthy older adults"
    c4.qualifiers["species"], c4.inherited_from_pico = "human", ["species"]
    assert mark_inherited(card).claims[3].inherited_from_pico == []


def test_unknown_species_is_not_a_mismatch(monkeypatch):
    card = _fixture_card("ex2_senolytics_function")
    c3 = card.claims[2]                                   # general mechanism claim: species unknown, not inherited
    _stub(monkeypatch, [_record(qualifiers_match={"species": "no"})])
    cv = verifier.verify_claim(None, "google", frozenset(), c3, card)
    assert cv.evidence[0].qualifiers_match["species"] == "n/a"


def test_inherited_species_mismatch_is_a_soft_refusal(monkeypatch):
    card = _fixture_card("ex1_rapamycin_healthspan")
    c2 = card.claims[1]                                   # species human inherited; the finding is in mice
    _stub(monkeypatch, [_record(qualifiers_match={"species": "no"})])
    cv = verifier.verify_claim(None, "google", frozenset(), c2, card)
    assert not cv.evidence and [r.type for r in cv.refusals] == ["inherited_mismatch"]


def test_v5_record_fields(monkeypatch):
    card = _fixture_card("ex1_rapamycin_healthspan")
    c4 = card.claims[3]
    _stub(monkeypatch, [_record(species="human", sex="female", strain="unknown", dose="10 mg weekly", quote="improved pain in women",
                                human_rungs=["human_clinical", "cells"], qualifiers_match={"species": "yes", "strain": "no"})])
    monkeypatch.setattr(pubmed, "fetch", lambda ids: {"1": {**ABSTRACT, "title": "Rapamycin in older adults.",
                                                            "abstract": "Rapamycin improved pain in women."}})
    cv = verifier.verify_claim(None, "google", frozenset(), c4, card)
    r = cv.evidence[0]
    assert (r.sex, r.strain, r.dose, r.human_rungs) == ("female", "", "10 mg weekly", ["human_clinical"])
    assert "strain" not in r.qualifiers_match


def _expert_file(tmp_path, decisions, hypotheses=()):
    import yaml
    f = tmp_path / "expert.yaml"
    f.write_text(yaml.safe_dump({"decisions": decisions, "hypotheses": list(hypotheses)}, allow_unicode=True))
    return str(f)


def test_pipeline_with_expert_layer(monkeypatch, tmp_path):
    fetched = []
    monkeypatch.setattr(pubmed, "search", lambda q, retmax=8, as_of=None: ["1"])
    monkeypatch.setattr(pubmed, "fetch", lambda ids: (fetched.append(list(ids)), {"1": ABSTRACT})[1])
    monkeypatch.setattr(verifier, "drugage_records", lambda claim, allowed=None, cid=None: ([], []))
    path = _expert_file(tmp_path, [
        {"id": "e1", "by": "expert A", "at": "2026-10-20", "point": "evidence_conflict", "hypothesis": "H-0001",
         "target": "c1", "decision": "accept", "source": "PMID:23863708"},
        {"id": "e2", "by": "expert A", "at": "2026-10-20", "point": "objection", "target": "H-0002",
         "decision": "reject", "rationale": "no source: an opinion only"},
        {"id": "e3", "by": "expert A", "at": "2026-10-20", "point": "pairwise", "target": ["H-0001", "H-0002"],
         "decision": "prefer H-0002", "profile": "evidence_first"}],
        hypotheses=["The expert compound extends the lifespan of mice."])
    res = pipeline.run(["The fake compound extends the lifespan of mice.", "Another fake compound helps old mice."],
                       fake=True, K=2000, expert=path, dedup=False)
    assert [x["origin"] for x in res["items"]] == ["external", "external", "expert"]
    assert any("23863708" in ids for ids in fetched)                         # the expert's source went to the verifier
    h1, h2 = res["items"][0], res["items"][1]
    assert h1["expert"][0]["kind"] == "source sent to the verifier"
    assert h2["expert"][0]["kind"] == "expert opinion"
    ef = res["ranking"]["evidence_first"]
    assert ef["meta"]["profile_version"].endswith("+expert-1") and ef["meta"]["prefer"][0]["a"] == "H-0002"
    assert ef["meta"]["prefer"][0]["approximate"]       # the fake cards leave cost, time ... unknown (spec 6a, MVP)
    assert set(res["ranking_autonomous"]) == set(res["ranking"]) and not res["criterion_gap"]


def test_preferences_from_pairwise_decisions():
    from hyparena.scoring import expert as ex
    layer = ex.ExpertLayer.model_validate({"decisions": [
        {"id": "e1", "point": "pairwise", "target": ["H-1", "H-2"], "decision": "prefer H-2"},
        {"id": "e2", "point": "pairwise", "target": ["H-1", "H-3"], "decision": "prefer H-1", "profile": "fundamental"}]})
    prefs = ex.preferences(layer)
    assert [(c.a, c.b) for c in prefs[None]] == [("H-2", "H-1")] and prefs["fundamental"][0].a == "H-1"
    bad = ex.ExpertLayer.model_validate({"decisions": [
        {"id": "e3", "point": "pairwise", "target": ["H-1", "H-2"], "decision": "prefer H-9"}]})
    try:
        ex.preferences(bad)
        assert False
    except ValueError:
        pass


def test_ladder_result_orders_by_outcome():
    res = {"meta": {"families": ["google"], "calls": 3, "as_of": None},
           "calls": [{"kind": "llm", "tokens_in": 10, "tokens_out": 5}],
           "ranking": {"evidence_first": {"expected": {"H-0002": 0.4, "H-0003": 0.6}}},
           "items": [{"id": f"H-000{i}", "outcome": o, "card": None, "verification": None}
                     for i, o in enumerate(["filtered", "ranked", "ranked", "known_result", "needs_refinement"], 1)]}
    out = pipeline.as_ladder_result(res, ["a", "b", "c", "d", "e"])
    score = {h: v["combined"] for h, v in out["hypotheses"].items()}
    assert sorted(score, key=score.get, reverse=True) == ["d", "c", "b", "e", "a"]
    assert out["tokens"]["all"] == {"tokens_in": 10, "tokens_out": 5}


LOVAZA = {**ABSTRACT, "abstract": "Results show for the first time that 4% Lovaza significantly extends both the median "
          "and maximal life span of (NZBxNZW)F1 mice."}


def _lovaza_card(relation):
    from hyparena.card.models import HypothesisCard
    return HypothesisCard.model_validate({"id": "H-1", "hypothesis_type": "interventional", "claim_plain": "",
        "pico": {"population": {"label": "mouse"}, "intervention": [{"type": "compound", "label": "Lovaza"}],
                 "outcome": {"endpoint": "lifespan"}},
        "claims": [{"id": "c1", "subject": {"label": "Lovaza"}, "relation": relation, "object": {"label": "mouse"},
                    "qualifiers": {"species": "mouse"}, "role": "outcome", "source_span": "x"}]})


def test_lifespan_stance_comes_from_the_effect_direction(monkeypatch):
    card = _lovaza_card("shortens_lifespan_in")
    quote = "4% Lovaza significantly extends both the median and maximal life span of (NZBxNZW)F1 mice."
    _stub(monkeypatch, [_record(quote=quote, stance="supports", effect="increase", qualifiers_match={"species": "yes"})])
    monkeypatch.setattr(pubmed, "fetch", lambda ids: {"1": LOVAZA})
    cv = verifier.verify_claim(None, "google", frozenset(), card.claims[0], card)
    assert not cv.evidence and len(cv.counterevidence) == 1          # "extends" refutes "shortens", whatever the extractor said
    rec = cv.counterevidence[0]
    assert rec.effect == "increase" and "stance set from the effect direction" in rec.notes
    assert "disease_model" in rec.flags and "NZB/W F1" in rec.notes  # a lupus-prone strain named in the abstract


def test_disease_model_records_do_not_set_the_effect_level(monkeypatch):
    """Context rule (2026-10-22): a lupus-prone strain named in the abstract is a disease model; for a claim about
    lifespan in mice without a stated disease the record moves to an analog and does not enter the effect level."""
    from hyparena.card.models import Verification
    from hyparena.scoring.rules import add_disease_analogs, finalize
    card = _lovaza_card("extends_lifespan_in")
    quote = "4% Lovaza significantly extends both the median and maximal life span of (NZBxNZW)F1 mice."
    _stub(monkeypatch, [_record(quote=quote, effect="increase", qualifiers_match={"species": "yes"})])
    monkeypatch.setattr(pubmed, "fetch", lambda ids: {"1": LOVAZA})
    cv = verifier.verify_claim(None, "google", frozenset(), card.claims[0], card)
    rec = cv.evidence[0]
    assert rec.model_type == "disease_model" and rec.disease and rec.disease_evidence
    ver = finalize(card, add_disease_analogs(card, Verification(card_id="H-1", claims=[cv])))
    assert ver.claims[0].status == "unverified" and ver.claims[0].refusals[0].type == "population_mismatch"
    assert ver.claims[1].id == "an1" and ver.claims[1].claim.role == "analog"
    assert ver.evidence_profile.effect_level == "none" and ver.evidence_profile.disease_models == 1


def test_a_quote_about_another_compound_does_not_count(monkeypatch):
    card = _fixture_card("ex5_resveratrol_endpoint")
    other = {**ABSTRACT, "title": "Malate and fumarate extend lifespan in mice.", "abstract": "Malate increased lifespan in mice."}
    _stub(monkeypatch, [_record(quote="Malate increased lifespan in mice.", effect="increase", qualifiers_match={"species": "yes"})])
    monkeypatch.setattr(pubmed, "fetch", lambda ids: {"1": other})
    cv = verifier.verify_claim(None, "google", frozenset(), card.claims[0], card)
    rec = cv.evidence[0]
    assert rec.qualifiers_match["intervention_match"] == "related_compound"
    from hyparena.scoring.rules import claim_status
    assert claim_status(cv, card.claims[0]) == "unverified"          # related compounds count only as analogs


def test_a_combination_needs_every_component_named(monkeypatch):
    from hyparena.card import entities
    card = _fixture_card("ex2_senolytics_function")
    entities.resolve_card(card)
    c4 = card.claims[3]
    assert verifier.names_intervention(c4, card, "Dasatinib plus quercetin improved function")
    assert not verifier.names_intervention(c4, card, "Dasatinib alone improved function")
    assert verifier.names_intervention(c4, card, "Sprycel and sophoretin")           # synonyms


# ---- nothing disappears silently (spec 5, 4a, 10; 2026-10-21) ----

def _other_outcome(card):
    out = card.outcome_claim
    out.relation, out.note = "other", "makes mice stay youthful"
    return card


def test_outcome_other_is_flagged_by_admission():
    from hyparena.scoring.rules import admit
    card = _fixture_card("ex5_resveratrol_endpoint")
    assert admit(card).flags == []
    assert admit(_other_outcome(card)).flags == ["unmapped_relation"]


def test_normalizer_reparses_an_other_outcome_once(monkeypatch):
    from hyparena.card import normalizer
    raw = "Resveratrol started in middle age extends the lifespan of mice."
    card = _fixture_card("ex5_resveratrol_endpoint")
    first = _other_outcome(card.model_copy(deep=True)).model_dump(by_alias=True, exclude={"id", "raw_id"})
    mapped = card.model_dump(by_alias=True, exclude={"id", "raw_id"})
    hints = []

    def fake(replies):
        it = iter(replies)
        return lambda *a, **k: (hints.append(k["variables"]["hint"]), (next(it), "google"))[1]
    monkeypatch.setattr(normalizer, "ask", fake([first, mapped]))
    got, _ = normalizer.normalize(None, "google", raw, "H-0006")
    assert got.outcome_claim.relation == "extends_lifespan_in"
    assert hints[0] == "" and "extends_lifespan_in" in hints[1] and len(hints) == 2
    hints.clear()
    monkeypatch.setattr(normalizer, "ask", fake([first, first]))
    got, _ = normalizer.normalize(None, "google", raw, "H-0006")
    assert got.outcome_claim.relation == "other" and len(hints) == 2      # one re-parse only


def test_nearest_relations():
    from hyparena.card.normalizer import nearest_relations
    assert nearest_relations("increases lifespan of mice")[0] == "extends_lifespan_in"
    assert nearest_relations("improves grip strength and frailty")[0] == "improves_healthspan_in"


def test_unranked_lists_account_for_every_hypothesis():
    import pytest
    items = [{"id": "H-1", "outcome": "ranked", "card": None},
             {"id": "H-2", "outcome": "needs_refinement", "card": None,
              "admission": {"missing_critical": ["pico.population"]}},
             {"id": "H-3", "outcome": "unparsed", "card": {"claims": [{"role": "outcome", "note": "n", "source_span": "s"}]}},
             {"id": "H-4", "outcome": "not_a_hypothesis", "card": None, "admission": {"reason": "no outcome"}}]
    got = pipeline.unranked_lists(items)
    assert got["awaiting_refinement"] == [{"id": "H-2", "missing_critical": ["pico.population"]}]
    assert got["unparsed"] == [{"id": "H-3", "flag": "unmapped_relation", "note": "n", "source_span": "s"}]
    assert got["outcome_counts"]["ranked"] == 1 and got["outcome_shares"]["unparsed"] == 0.25
    with pytest.raises(ValueError):
        pipeline.unranked_lists(items + [{"id": "H-5", "card": None}])


def test_pipeline_does_not_verify_a_duplicate_twice(monkeypatch):
    monkeypatch.setattr(pubmed, "search", lambda q, retmax=8, as_of=None: ["1"])
    monkeypatch.setattr(pubmed, "fetch", lambda ids: {"1": ABSTRACT})
    monkeypatch.setattr(verifier, "drugage_records", lambda claim, allowed=None, cid=None: ([], []))
    res = pipeline.run(["The fake compound extends the lifespan of mice.", "Another fake compound helps old mice."],
                       fake=True, K=2000)
    assert [x["outcome"] for x in res["items"]] == ["ranked", "duplicate"]
    assert res["items"][1]["duplicate_of"] == "H-0001" and res["items"][1]["verification"] is None
    assert res["duplicates"] == [{"id": "H-0002", "duplicate_of": "H-0001"}]
    assert res["proximity"][0]["types"] == ["duplicate"]
    assert res["items"][0]["repeats"] == 1                                   # metadata only
    assert all("H-0002" not in r["expected"] for r in res["ranking"].values())   # one entry in АСПИД
    ladder = pipeline.as_ladder_result(res, ["a", "b"])
    assert ladder["hypotheses"]["b"]["combined"] == ladder["hypotheses"]["a"]["combined"]


# ---- stage 2 findings (2026-10-21) ----

def test_generic_referent_counts_when_the_abstract_names_the_intervention():
    card = _fixture_card("ex2_senolytics_function")
    an1 = card.claims[3]
    abstract = "We treated aged mice with dasatinib plus quercetin. Intermittent oral administration of senolytics improved function."
    title = "Senolytics improve physical function and increase lifespan in old age."
    assert verifier.names_in_source(an1, card, title, abstract, "intermittent oral administration of senolytics improved function")
    assert not verifier.names_in_source(an1, card, title, "Fisetin was given.", "intermittent oral administration of senolytics")
    assert not verifier.names_in_source(an1, card, title, abstract, "malate extended lifespan")   # no generic referent


def test_one_sex_result_with_a_null_result_in_the_same_paper_is_a_subgroup():
    from hyparena.card.models import EvidenceRecord
    rec = lambda **k: EvidenceRecord(source="PubMed", record_id="PMID:40188830", epistemic_type="A_text", **k)
    sup, null = rec(sex="female"), rec(sex="unknown")
    verifier.mark_subgroup([sup], [null])
    assert "subgroup_only" in sup.flags
    both = rec(sex="both")
    verifier.mark_subgroup([both], [null])
    assert "subgroup_only" not in both.flags


def test_verifier_falls_back_to_another_family_on_an_empty_reply(monkeypatch):
    card = _fixture_card("ex5_resveratrol_endpoint")
    monkeypatch.setattr(pubmed, "search", lambda q, retmax=8, as_of=None: ["1"])
    monkeypatch.setattr(pubmed, "fetch", lambda ids: {"1": ABSTRACT})
    monkeypatch.setattr(verifier, "drugage_records", lambda claim, allowed=None, cid=None: ([], []))
    asked = []

    def fake_ask(client, *, family, **k):
        asked.append(family)
        return (None, family) if family == "deepseek" else ({"records": [_record()]}, family)   # content filter
    monkeypatch.setattr(verifier, "ask", fake_ask)
    ver = verifier.verify(None, ["deepseek"], "unknown", card, fallback_families=["deepseek", "google"])
    assert asked == ["deepseek", "google"] and ver.claims[0].evidence


# ---- the targeted subgroup check (spec 7, "Subgroup-only support") ----

PEARL = {**ABSTRACT, "pmid": "40188830", "title": "Rapamycin in healthy older adults (PEARL).",
         "abstract": "Visceral adiposity did not change significantly. Lean tissue mass improved in women. "
                     "ClinicalTrials.gov: NCT04488601."}


def _subgroup_cv(monkeypatch, results, registry="Primary outcome (registered): visceral fat by DXA.", **kw):
    from hyparena.card.models import ClaimVerification, EvidenceRecord
    from hyparena.tools import trials
    card = _fixture_card("ex1_rapamycin_healthspan")
    c4 = card.claims[3]
    sub = EvidenceRecord(source="PubMed", record_id="PMID:40188830", quote="Lean tissue mass improved in women.",
                         species="human", sex="female", endpoint="healthspan", human_rungs=["human_markers"],
                         flags=["subgroup_only"], qualifiers_match={"species": "yes", "sex": "n/a"})
    cv = ClaimVerification(id="c4", evidence=[sub])
    asked = []
    monkeypatch.setattr(pubmed, "fetch", lambda ids: {"40188830": PEARL})
    monkeypatch.setattr(trials, "registry_text", lambda nct: registry)
    monkeypatch.setattr(verifier, "ask", lambda *a, **k: (asked.append(k["variables"]), ({"results": results}, "fake"))[1])
    verifier.check_subgroup(None, "google", frozenset(), c4, card, cv, **kw)
    return cv, asked


def test_subgroup_check_finds_a_null_primary_outcome(monkeypatch):
    cv, asked = _subgroup_cv(monkeypatch, [{"source": "[PMID:40188830]", "pmid": "40188830", "result": "null",
                                            "quote": "Visceral adiposity did not change significantly.",
                                            "endpoint": "biomarker", "human_rungs": ["human_markers"]}])
    assert [s["id"] for s in asked[0]["sources"]] == ["PMID:40188830", "NCT04488601"]
    r = cv.counterevidence[0]
    assert (r.record_id, r.sex, r.flags, r.endpoint) == ("PMID:40188830", "unknown", [], "biomarker")
    assert "sex" not in r.qualifiers_match and len(cv.evidence) == 1


def test_subgroup_check_reads_the_registry(monkeypatch):
    cv, _ = _subgroup_cv(monkeypatch, [{"source": "NCT04488601", "pmid": "40188830", "result": "positive",
                                        "quote": "visceral fat by DXA", "endpoint": "biomarker"}])
    r = cv.evidence[1]
    assert (r.source, r.record_id, r.linked_pmid, r.lab_or_cohort) == ("ClinicalTrials.gov", "NCT04488601", "40188830",
                                                                       "PMID:40188830")


def test_subgroup_check_of_a_dated_run_does_not_read_todays_registry_record(monkeypatch):
    _, asked = _subgroup_cv(monkeypatch, [], registry="Primary outcome result: posted years later", as_of="2015-01-01")
    assert [s["id"] for s in asked[0]["sources"]] == ["PMID:40188830"]


def test_subgroup_check_with_nothing_found_adds_nothing(monkeypatch):
    cv, _ = _subgroup_cv(monkeypatch, [{"source": "PMID:40188830", "pmid": "40188830", "result": "not_reported", "quote": ""},
                                       {"source": "PMID:40188830", "result": "null", "quote": "a sentence not in the abstract"}])
    assert len(cv.evidence) == 1 and not cv.counterevidence
    assert "no whole-sample primary result found" in cv.notes


def test_subgroup_check_is_not_asked_when_a_null_finding_exists(monkeypatch):
    from hyparena.card.models import EvidenceRecord
    card = _fixture_card("ex1_rapamycin_healthspan")
    cv, _ = _subgroup_cv(monkeypatch, [])
    asked = []
    monkeypatch.setattr(verifier, "ask", lambda *a, **k: asked.append(1))
    cv.counterevidence = [EvidenceRecord(source="PubMed", record_id="PMID:3", quote="no change", species="human",
                                         endpoint="healthspan")]
    verifier.check_subgroup(None, "google", frozenset(), card.claims[3], card, cv)
    assert not asked


def test_dose_in_words_is_not_contradicted(monkeypatch):
    card = _fixture_card("ex1_rapamycin_healthspan")          # regimen "weekly, low-dose, intermittent"
    c4 = card.claims[3]
    assert verifier._context_match({"dose": "no"}, c4, card)["dose"] == "n/a"
    card.pico.intervention[0].regimen = "1 mg/kg weekly"
    assert verifier._context_match({"dose": "no"}, c4, card)["dose"] == "no"


def test_human_healthspan_prompt_counts_markers():
    from hyparena.card.llm import render
    card = _fixture_card("ex1_rapamycin_healthspan")
    text = lambda hh: render("verify_claim", "v5", claim=card.claims[3], endpoint="healthspan", human_healthspan=hh,
                             claim_plain="", population="", intervention="", comparator="", qualifiers="",
                             negated=False, alternative=False, contrast="",
                             abstracts=[], history_text="")
    assert "in humans, a finding on a laboratory" in text(True) and "in humans, a finding" not in text(False)


# D1/D2: a run on date T never reads a paper first public after T, and a paper without a date is dropped.

def _dated(monkeypatch, dates):
    from hyparena.tools import pubdates
    monkeypatch.setattr(pubdates, "pubdates", lambda pmids: {p: dates[p] for p in pmids if p in dates})


def test_date_guard_drops_late_and_undated_papers(monkeypatch):
    _dated(monkeypatch, {"1": "2009-05-01", "2": "2011-02-01"})
    kept, dropped = verifier.date_guard(["1", "2", "3"], "2010-12-31")
    assert kept == ["1"] and dropped == {"2": "after_T 2011-02-01", "3": "undated"}
    assert verifier.date_guard(["2"], None) == (["2"], {})            # no T: nothing to guard


def test_sources_from_an_expert_do_not_bypass_the_date(monkeypatch):
    card = _fixture_card("ex2_senolytics_function")
    _dated(monkeypatch, {"1": "2009-05-01", "9": "2015-01-01"})
    monkeypatch.setattr(pubmed, "search", lambda q, retmax=8, as_of=None: ["1", "8"])    # the search itself leaks "8"
    seen = []
    monkeypatch.setattr(pubmed, "fetch", lambda ids: (seen.extend(ids), {p: {**ABSTRACT, "pmid": p} for p in ids})[1])
    monkeypatch.setattr(verifier, "drugage_records", lambda claim, allowed=None, cid=None: ([], []))
    monkeypatch.setattr(verifier, "ask", lambda *a, **k: ({"records": []}, "fake"))
    log = []
    verifier.verify_claim(None, "google", frozenset(), card.claims[0], card, as_of="2010-12-31", log=log,
                          expert_pmids=[("9", "d1")])
    assert set(seen) == {"1"}
    assert log[-1]["date_guard_dropped"] == {"9": "after_T 2015-01-01", "8": "undated"}


def test_curated_records_without_a_date_are_excluded(monkeypatch):
    from hyparena.card.models import EvidenceRecord
    card = _fixture_card("ex2_senolytics_function")
    recs = [EvidenceRecord(source="DrugAge", record_id=f"DA:{p or 0}", linked_pmid=p, epistemic_type="B_curated",
                           species="mouse", quote="curated") for p in ("1", "2", "")]
    monkeypatch.setattr(verifier, "drugage_records", lambda claim, allowed=None, cid=None: (recs, []))
    _dated(monkeypatch, {"1": "2009-05-01", "2": "2012-01-01"})
    support, against = verifier.curated(card.claims[0], card, "2010-12-31")
    assert [r.linked_pmid for r in support] == ["1"] and not against


def _run_file(tmp_path, records, as_of="2010-12-31"):
    import json
    claims = [{"id": "c1", "evidence": records, "counterevidence": [], "refusals": []}]
    f = tmp_path / "run.json"
    f.write_text(json.dumps({"meta": {"as_of": as_of}, "items": [{"id": "H-1", "verification": {"claims": claims, "alternatives": []}}]}))
    return str(f)


def test_audit_of_a_clean_run(monkeypatch, tmp_path):
    from hyparena.system import backtest
    _dated(monkeypatch, {"1": "2009-05-01"})
    out = backtest.audit(_run_file(tmp_path, [{"record_id": "PMID:1"}]), strict=True)
    assert out["ok"] and out["undated_share"] == 0 and out["after_T"] == {}


def test_audit_fails_on_a_late_record_always_and_on_undated_ones_when_final(monkeypatch, tmp_path):
    from hyparena.system import backtest
    _dated(monkeypatch, {"1": "2009-05-01", "2": "2012-01-01"})
    late = backtest.audit(_run_file(tmp_path, [{"record_id": "PMID:2"}]))
    assert not late["ok"] and list(late["after_T"]) == ["2"]
    recs = [{"record_id": "PMID:1"}, {"record_id": "PMID:3"}, {"record_id": "NCT00000001"}]
    explore = backtest.audit(_run_file(tmp_path, recs))                 # exploratory: listed, no failure
    assert explore["ok"] and explore["undated"] == ["3"] and list(explore["undatable"]) == ["NCT00000001"]
    final = backtest.audit(_run_file(tmp_path, recs), strict=True)      # final run on T: any undated record fails
    assert not final["ok"] and final["undated_share"] > 0


def test_reader_reads_in_batches_and_merges_the_records(monkeypatch):
    card = _fixture_card("ex3_rapamycin_mechanism")
    ids = [str(i) for i in range(1, 26)]
    monkeypatch.setattr(pubmed, "search", lambda q, retmax=8, as_of=None: ids)
    monkeypatch.setattr(pubmed, "fetch", lambda pm: {p: {**ABSTRACT, "pmid": p} for p in pm})
    monkeypatch.setattr(verifier, "drugage_records", lambda claim, allowed=None, cid=None: ([], []))
    calls = []

    def ask(*a, variables=None, **k):
        got = [x["pmid"] for x in variables["abstracts"]]
        calls.append(got)
        return {"records": [_record(pmid=got[0])]}, "fake"
    monkeypatch.setattr(verifier, "ask", ask)
    monkeypatch.setattr(verifier, "READ_BATCH", 10)
    cv = verifier.verify_claim(None, "google", frozenset(), card.claims[0], card, retmax=25, check_subgroups=False)
    assert [len(c) for c in calls] == [10, 10, 5] and sum(calls, []) == ids
    assert {e.record_id for e in cv.evidence} == {"PMID:1", "PMID:11", "PMID:21"}
    calls.clear()
    monkeypatch.setattr(verifier, "READ_BATCH", 0)
    verifier.verify_claim(None, "google", frozenset(), card.claims[0], card, retmax=25, check_subgroups=False)
    assert [len(c) for c in calls] == [25]


def test_cross_link_reads_the_other_searches_papers_rated_for_the_claim(monkeypatch):
    from hyparena.card.models import ClaimVerification, Verification
    from hyparena.reading import cross_link as xl
    from hyparena.search import search as srch
    card = _fixture_card("ex3_rapamycin_mechanism")
    claim = next(c for c in card.claims if c.part != "premise")
    log = [{"kind": "search", "claim": claim.id, "pmids": ["1", "2"]},
           {"kind": "search", "claim": "p1", "pmids": ["2", "3", "4", "5"]}]
    searched = xl.searched_by_claim(log)
    assert searched == {claim.id: ["1", "2"], "p1": ["2", "3", "4", "5"]}
    monkeypatch.setattr(pubmed, "fetch", lambda pm: {p: {**ABSTRACT, "pmid": p} for p in pm})
    rated = []
    monkeypatch.setattr(srch, "relevance", lambda client, avoid, c, card, q, ids, recs, log=None: (rated.append(list(ids)), {"3": 3, "4": 1, "5": 2})[1])
    read = []

    def vc(client, family, avoid, c, card, as_of, log=None, fallback=None, expert_pmids=None, search="", template_version="", sources=None):
        read.append([p for p, _ in expert_pmids])
        cv = ClaimVerification(id=c.id)
        cv.evidence = []
        return cv
    monkeypatch.setattr(verifier, "verify_claim", vc)
    cvs, added = xl.cross_read(None, "deepseek", frozenset(), card, [ClaimVerification(id=claim.id)], searched, None, "v16")
    assert rated == [["3", "4", "5"]]                                   # only the other searches' papers, not its own
    assert read == [["3", "5"]]                                         # the 3 and the 2 (filled up to 10), not the 1
    assert added[claim.id]["read"] == ["3", "5"] and added[claim.id]["extra"] == 3
    v = xl.refinalize(card, Verification(card_id=card.id, claims=cvs, searched_pmids=[]), cvs)
    assert [c.id for c in v.claims] == [claim.id]


def test_cross_link_uses_local_medcpt_when_enabled(monkeypatch):
    from hyparena.card.models import ClaimVerification
    from hyparena.reading import cross_link as xl
    from hyparena.search import search as srch

    card = _fixture_card("ex3_rapamycin_mechanism")
    claim = next(c for c in card.claims if c.part != "premise")
    searched = {claim.id: ["1"], "p1": ["1", "2", "3", "4"]}
    monkeypatch.setattr(pubmed, "fetch", lambda pm: {p: {**ABSTRACT, "pmid": p, "title": f"Paper {p}"} for p in pm})

    def fail_llm(*a, **kw):
        raise AssertionError("LLM search_relevance must not be called when reranker='medcpt'")

    monkeypatch.setattr(srch, "relevance", fail_llm)
    read = []

    def vc(client, family, avoid, c, card, as_of, log=None, fallback=None, expert_pmids=None, search="", template_version="", sources=None):
        read.append([p for p, _ in expert_pmids])
        cv = ClaimVerification(id=c.id)
        cv.evidence = []
        return cv

    monkeypatch.setattr(verifier, "verify_claim", vc)
    # logits for ["2", "3", "4"]: 2.5 -> rating 3, 0.4 -> rating 2, -0.5 -> rating 1 (skipped)
    cvs, added = xl.cross_read(
        None, "meta", frozenset(), card, [ClaimVerification(id=claim.id)], searched, None, "v24",
        reranker="medcpt", score_fn=lambda q, docs: [2.5, 0.4, -0.5],
    )
    assert added[claim.id]["reranker"] == "medcpt"
    assert added[claim.id]["read"] == ["2", "3"]
    assert read == [["2", "3"]]


def test_pipeline_v5_ranks_with_profiles_v5_and_v6_meta(empty_literature):
    from hyparena import METHOD_V5_VERSION

    res = pipeline.run(
        [
            "Rapamycin extends lifespan in aged mice by inhibiting mTORC1 in a 24-month randomized controlled trial of 120 mice.",
            "Dasatinib plus quercetin clears senescent cells and improves physical function in older adults in a 12-month double-blind RCT of 200 participants.",
        ],
        writer="test_v6",
        config="configs/runs/v5-flash.yaml",
        fake=True,
        as_of="2025-01-01",
        K=500,
        max_calls=120,
    )
    assert res["meta"]["method"] == "v5"
    assert res["meta"]["method_version"] == METHOD_V5_VERSION == "v6.0"
    assert set(res["meta"]["profiles"]) == {"evidence", "funding", "frontier"}
    assert set(res["ranking"]) == {"evidence", "funding", "frontier"}
    ind_ids = {s["id"] for s in res["meta"]["indicators"]}
    assert {"chain_state", "I", "adequacy", "feasibility", "hype_momentum", "N", "W"} <= ind_ids
    ranked_items = [it for it in res["items"] if it["outcome"] == "ranked"]
    assert ranked_items
    for it in ranked_items:
        assert "v5" in it and it["v5"]["method_version"] == "v6.0"
        assert "adequacy" in (it.get("indicators") or {})
