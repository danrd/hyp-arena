"""Reader v18 (specs/reading/class-findings-2026-11-15.yaml): the three answers per abstract checked against the finding,
the outcome match, the effect numbers and the standardised difference code computes from them."""
import pytest

from hyparena.card.models import EvidenceRecord
from hyparena.reading import effect_class as ec
from hyparena.reading import verifier as vf
from hyparena.scoring import rules_v32 as r32

ABS = {"1": {"title": "Balance training in older adults", "abstract":
             "Sixty participants were randomised. SPPB improved by 0.86 points (95% CI 0.32 to 1.41) over control. "
             "Gait speed was 1.10 ± 0.20 m/s after training and 0.98 ± 0.22 m/s in controls (p < 0.01)."}}


def _reply(paper, records=()):
    return {"papers": [{"pmid": "1", **paper}], "records": list(records)}


def _rec(**k):
    return {"pmid": "1", "quote": "SPPB improved by 0.86 points (95% CI 0.32 to 1.41) over control.", "stance": "supports", **k}


def test_weight_quotes_keep_only_verbatim_fragments_from_the_abstract():
    abstract = ABS["1"]["abstract"]
    rec = EvidenceRecord(source="PubMed", record_id="PMID:1", quote=_rec()["quote"])
    vf.v3_fields(
        rec, {"weight_quotes": {"design": "Sixty participants were randomised", "comparison": "over control",
                                "effect": "1.86 points", "context": ABS["1"]["title"], "extra": "over control"}},
        ABS["1"]["title"] + " " + abstract, abstract=abstract,
    )
    assert {key: item.model_dump() for key, item in rec.weight_quotes.items()} == {
        "design": {"text": "Sixty participants were randomised", "location": "abstract"},
        "comparison": {"text": "over control", "location": "abstract"},
    }


def test_a_fitting_abstract_called_none_goes_back_to_the_reader():
    v = _reply({"intervention": "same_kind", "outcome": "narrower", "own_result": "yes", "finding": "none"})
    assert any("rule 1d" in p for p in vf.paper_problems(v, ABS))
    assert vf.paper_problems(v, ABS, own_part_only=True) == []          # a competing explanation may still say none


def test_a_finding_needs_three_fitting_answers_and_a_record():
    ok = {"intervention": "component", "outcome": "same", "own_result": "yes", "finding": "for"}
    assert vf.paper_problems(_reply(ok, [_rec()]), ABS) == []
    assert any("no record" in p for p in vf.paper_problems(_reply(ok), ABS))
    wide = {**ok, "outcome": "broader"}
    assert any('it is "none"' in p for p in vf.paper_problems(_reply(wide, [_rec()]), ABS))
    assert vf.paper_problems(_reply({"intervention": "other", "outcome": "other", "own_result": "no", "finding": "none"}), ABS) == []


def test_every_abstract_needs_an_entry_and_closed_values():
    assert any("no entry" in p for p in vf.paper_problems({"papers": [], "records": []}, ABS))
    bad = _reply({"intervention": "class", "outcome": "same", "own_result": "yes", "finding": "for"}, [_rec()])
    assert any("needs intervention" in p for p in vf.paper_problems(bad, ABS))


def test_numbers_not_in_the_abstract_are_dropped():
    src = ABS["1"]["title"] + " " + ABS["1"]["abstract"]
    got = ec.clean_numbers({"difference": "0.86", "ci_low": "0.32", "ci_high": "1.41", "p": "<0.01", "smd": "0.5",
                            "unit": "points"}, src)
    assert got == {"difference": "0.86", "ci_low": "0.32", "ci_high": "1.41", "p": "<0.01", "unit": "points"}
    assert ec.clean_numbers({"difference": "86"}, src) == {}             # "86" is not "0.86"


def test_d_from_numbers_by_kind():
    assert ec.d_from_numbers({"smd": "-0.45"}, None, "between_groups") == (0.45, "smd")
    d, kind = ec.d_from_numbers({"ratio": "0.5"}, None, "between_groups")
    assert kind == "ratio" and d == pytest.approx(0.382, abs=0.001)
    d, kind = ec.d_from_numbers({"difference": "0.86", "ci_low": "0.32", "ci_high": "1.41"}, 188, "between_groups")
    assert kind == "interval" and d == pytest.approx(0.45, abs=0.01)
    d, kind = ec.d_from_numbers({"intervention": "1.10", "control": "0.98", "sd_intervention": "0.20", "sd_control": "0.22"},
                                60, "between_groups")
    assert kind == "means" and d == pytest.approx(0.57, abs=0.01)
    assert ec.d_from_numbers({"difference": "0.86"}, 188, "between_groups") == (None, "")
    assert ec.d_from_numbers({"p": "<0.01"}, 60, "between_groups") == (None, "")


def test_fields_reach_the_record_and_only_the_named_kinds_reach_the_weight():
    src = ABS["1"]["title"] + " " + ABS["1"]["abstract"]
    rec = EvidenceRecord(source="PubMed", record_id="PMID:1", quote="q", n_total=60, comparison="between_groups",
                         qualifiers_match={"intervention_match": "exact"})
    vf.v18_fields(rec, {"outcome_match": "narrower", "outcome_measure": "Gait speed", "effect_numbers": {
        "intervention": "1.10", "control": "0.98", "sd_intervention": "0.20", "sd_control": "0.22"}},
        {"intervention": "component", "outcome": "narrower"}, src)
    assert (rec.outcome_match, rec.outcome_measure, rec.effect_d_kind) == ("narrower", "Gait speed", "means")
    assert rec.qualifiers_match["intervention_match"] == "class"        # one part of a combined intervention
    assert r32.effect_weight(rec, False) == 0.5                         # "means" is on the record, not in the weight
    rec.effect_d, rec.effect_d_kind = 0.6, "interval"
    assert r32.effect_weight(rec, False) >= r32.EFFECT_FULL_FROM
    vf.v18_fields(rec, {"outcome_measure": "frailty index"}, {}, src)
    assert rec.outcome_measure == ""                                    # not the abstract's words


def test_the_template_renders_with_the_three_answers():
    from hyparena.card.llm import render
    from hyparena.card.models import Claim, Entity
    claim = Claim(id="c1", subject=Entity(label="squat exercise"), relation="promotes", object=Entity(label="physical performance"),
                  source_span="x", link="outcome")
    text = render("verify_claim", "v18", claim=claim, claim_plain="h", population="older adults", intervention="squats",
                  comparator="usual care", qualifiers="", alternative=False, competitor=False, contrast="", negated=False,
                  endpoint="", human_healthspan=False, history_text="", abstracts=[{"pmid": "1", "year": "2020", "title": "t", "abstract": "a", "review": False}])
    for needle in ("1c. ONE PART OF A COMBINED INTERVENTION", "1d. DECIDE THREE THINGS", '"own_result": "yes | no"',
                   '"effect_numbers": {}', "outcome_match"):
        assert needle in text


def test_v19_keeps_the_fields_without_the_three_answers():
    from pathlib import Path
    text = (Path(vf.__file__).parents[1] / "prompts" / "verify_claim" / "v19.j2").read_text()
    assert "effect_numbers" in text and "outcome_match" in text and "1d." not in text and "own_result" not in text


def test_v20_names_the_outcome_of_an_organism_claim_by_its_measure():
    from hyparena.card.llm import render
    from hyparena.card.models import Claim, Entity
    claim = Claim(id="c1", subject=Entity(label="protein mixture"), relation="improves_healthspan_in", object=Entity(label="human"),
                  qualifiers={"measure": "quality of life"}, source_span="x", link="outcome")
    assert vf.outcome_label(claim) == "quality of life"
    named = Claim(id="c2", subject=Entity(label="squats"), relation="promotes", object=Entity(label="muscle strength"), source_span="x", link="outcome")
    assert vf.outcome_label(named) == ""
    kw = dict(claim_plain="h", population="older adults", intervention="mixture", comparator="placebo", qualifiers="measure: quality of life",
              alternative=False, competitor=False, contrast="", negated=False, endpoint="", human_healthspan=False, history_text="",
              abstracts=[{"pmid": "1", "year": "2020", "title": "t", "abstract": "a", "review": False}])
    text = render("verify_claim", "v20", claim=claim, outcome_label="quality of life", **kw)
    assert "THE OUTCOME OF THIS CLAIM IS: quality of life" in text and "the outcome the claim names (quality of life)" in text
    assert "ONE PART OF A COMBINED INTERVENTION" not in text
    v21 = render("verify_claim", "v21", claim=claim, outcome_label="quality of life", **kw)
    v22 = render("verify_claim", "v22", claim=claim, outcome_label="quality of life", **kw)
    assert "ONE PART OF A COMBINED INTERVENTION" in v21 and '"weight_quotes"' not in v21
    assert "ONE PART OF A COMBINED INTERVENTION" in v22 and '"weight_quotes": {}' in v22
    plain = render("verify_claim", "v20", claim=named, outcome_label="", **kw)
    assert "THE OUTCOME OF THIS CLAIM IS" not in plain and "the outcome the claim names (muscle strength)" in plain


@pytest.mark.parametrize("source,value", [
    ("SMD 5.2", "5"), ("SMD 15", "5"), ("SMD 0.53", "0.5"), ("SMD .5", "5"),
    ("SMD 1e-5", "5"), ("SMD 1e-5", "1"), ("SMD 1·25", "1"), ("SMD 1,25", "1"),
    ("SMD 1e999", "1e999"),
])
def test_partial_number_cannot_supply_weight(source, value):
    rec = EvidenceRecord(source="PubMed", record_id="PMID:1")
    vf.v18_fields(rec, {"effect_numbers": {"smd": value, "unit": "points"}}, {}, source)
    assert rec.effect_numbers == {} and rec.effect_d is None and not rec.effect_d_kind


@pytest.mark.parametrize("source,quote,n,expected", [
    ("15 participants", "15 participants", 5, None),
    ("15 participants", "5 participants", 5, None),
    ("five participants", "five participants", 5, 5),
    ("1,215 participants", "1,215 participants", 1215, 1215),
    ("15 20", "15 20", 1520, None),
    ("1e-5", "1e-5", 5, None),
    ("n=50. n=50.", "n=50", 50, 50),
])
def test_sample_size_requires_whole_count_and_phrase(source, quote, n, expected):
    rec = EvidenceRecord(source="PubMed", record_id="PMID:1")
    vf.v3_fields(rec, {"n_total": n, "n_quote": quote}, source)
    assert rec.n_total == expected


def test_effect_phrase_cannot_crop_ratio_or_exponent():
    for source in ("HR 2.45", "HR 2e-3"):
        rec = EvidenceRecord(source="PubMed", record_id="PMID:1")
        vf.v3_fields(rec, {"effect_reported": "HR 2"}, source)
        assert not rec.effect_reported and rec.effect_class == "unclear"


@pytest.mark.parametrize("quote", ["", "   ", None, "male", "5%", "0.5", "HR 2"])
def test_claim_quotes_must_have_intact_words_and_numbers(quote):
    abstracts = {"1": {"title": "Title", "abstract": "Female participants. 15% above 0.53. HR 2.45."}}
    assert vf._validate({"records": [{"pmid": "1", "quote": quote}]}, abstracts)


def test_claim_quote_membership_preserves_existing_normalization_and_repetition():
    assert vf._has_quote("Female mice. Male   mice. Male mice.", "male mice")
    assert vf._has_quote("Mean 2–3 weeks.", "mean 2-3 weeks")


def test_compact_confidence_interval_with_two_decimal_points():
    source = "Mean change: 0.31 (95% CI:0.21,0.41)."
    assert ec.clean_numbers({"difference": "0.31", "ci_low": "0.21", "ci_high": "0.41", "smd": "0.21"}, source) == {
        "difference": "0.31", "ci_low": "0.21", "ci_high": "0.41",
    }
    assert ec.clean_numbers({"ci_low": "21", "ci_high": "0.4"}, source) == {}
    assert ec.clean_numbers({"ci_low": "211", "ci_high": "1000"}, "95% CI: 211,1000).") == {}
