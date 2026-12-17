from dataclasses import replace
from hashlib import sha256

import pytest

from hyparena.normalization import endpoints as ep
from hyparena.normalization.protection import protect, locate_quote
from hyparena.normalization.statements import read, SAFETY, ATTRIBUTION
from hyparena.normalization.suggestions import suggest
from scripts.validation import protected_p1 as bench


def test_span_integrity_and_exact_offsets():
    text = "β–блокатор: 1.5\u00a0mg/kg/day, HR 0.9, p ≤ 0.05; NCT12345678, не было роста"
    scan = protect("text", text)
    assert scan.tokens("number") == ("1.5", "0.9", "0.05", "12345678")
    assert scan.tokens("statistic") == ("HR",)
    assert scan.tokens("unit") == ("mg", "kg", "day")
    assert scan.tokens("negation") == ("не",)
    assert scan.tokens("identifier") == ("NCT12345678",)
    assert scan.tokens("operator") == ("–", "/", "/", "≤")
    assert all(text[s.start:s.end] == s.text for s in scan.spans)
    assert scan.verify(text) and not scan.verify(text.replace("\u00a0", " "))
    assert not replace(scan, spans=scan.spans[:-1]).verify(text)


@pytest.mark.parametrize("kind,text", [
    ("quote", "exact words"), ("gene", "RAPTOR"), ("registry.nct", "NCT"),
    ("text", "nicht"), ("text", "μg"), ("text", "disminuyó"), ("text", "rose"),
    ("text", "PMID:45"), ("text", "нет"), ("text", "increased"), ("text", "OR")])
def test_no_protected_rewrite(kind, text):
    scan = protect(kind, text)
    assert not scan.permits(text, 0, len(text), "replacement")


def test_proposals_cannot_create_or_erase_protected_content():
    text = "no monitring 5 mg"
    scan = protect("text", text)
    assert scan.permits(text, 3, 12, "monitoring")
    for value in ("not", "mg", "HR", "increased", "NCT1", "", "two words"):
        assert not scan.permits(text, 3, 12, value)
    assert not scan.permits(text, 0, 2, "yes")
    assert not scan.permits(text + "!", 3, 12, "monitoring")
    assert not suggest("quote", "malee")
    assert protect("text", "NСT01234567").tokens("identifier")  # Cyrillic C, protected even if invalid
    assert protect("text", "3\u200bmg").tokens("unsafe")


@pytest.mark.parametrize("source,quote,result", [
    ("A\nβ+2\nB", "β+2", "exact"), ("A\r\nβ+2\r\nB", "β+2", "exact"),
    ("a\na", "a", "quote_ambiguous"), ("aaa", "aa", "quote_ambiguous"),
    ("No increase", "increase", "partial_field"), ("x", "X", "quote_missing"),
    ("cafe\u0301", "café", "quote_missing"), ("x\ny", "x\ny", "partial_field"),
    ("x\u200by", "x\u200by", "unsafe_text"), (" ", " ", "quote_missing")])
def test_literal_quote(source, quote, result):
    status, span = locate_quote(source, sha256(source.encode()).hexdigest(), quote)
    assert status == result
    assert (span is not None) == (result == "exact")
    if span:
        assert source[span.start:span.end] == quote
    assert locate_quote(source, "bad", quote) == ("snapshot_mismatch", None)


@pytest.mark.parametrize("field,raw,expected", [
    (ep.ROLE, "The participants were blinded.", "participants"),
    (ep.ROLE, "Оценщики исходов были ослеплены.", "assessors"),
    (ep.ROLE, "Die Teilnehmer waren maskiert.", "participants"),
    (ep.ROLE, "Los evaluadores de resultados fueron cegados.", "assessors"),
    (ep.ACTIVITY, "Distance cycled in 6 minutes", "cycling"),
    (ep.ACTIVITY, "Дистанция езды на велосипеде за 6 минут", "cycling"),
    (ep.COMPARATOR, "Compared to usual care", "usual_care"),
    (ep.COMPARATOR, "Frente a atención habitual", "usual_care"),
    (ep.DIRECTION, "Handgrip strength fell.", "decrease"),
    (ep.DIRECTION, "Сила сжатия кисти уменьшилась.", "decrease"),
    (ep.DIRECTION, "Ein Rückgang der Handgriffkraft wurde beobachtet.", "decrease"),
    (ep.DIRECTION, "Disminuyó la fuerza de prensión.", "decrease"),
    (ATTRIBUTION, "We used paired observations in this study.", "current"),
    (SAFETY, "We will not monitor safety.", "absent")])
def test_complete_predicate(field, raw, expected):
    fact = read(field, raw)
    assert fact.status == "resolved" and fact.value == expected
    assert fact.verify(raw) and not fact.verify(raw + " ")


@pytest.mark.parametrize("field,raw", [
    (ep.ROLE, "Assessors were not blinded."), (ep.ROLE, "Allocation concealed."),
    (ep.ROLE, "Assessors were blinded, participants were not."),
    (ep.ROLE, "Previous studies masked outcome assessors."),
    (ep.DIRECTION, "Grip strength did not decrease."), (ep.DIRECTION, "Walking speed rose."),
    (ep.DIRECTION, "Grip strength increased in one arm only."),
    (ep.DIRECTION, "Сила кисти увеличилась."), (ep.DIRECTION, "Grip strength might increase."),
    (ep.COMPARATOR, "placebo-controlled studies"), (ep.COMPARATOR, "versus placebo or usual care"),
    (ep.ACTIVITY, "12-minute walking distance"), (ep.ACTIVITY, "Six-minute walking speed"),
    (ep.ACTIVITY, "Walking and cycling distance in 6 minutes"),
    (SAFETY, "Die Sicherheit wird überwacht."), (ATTRIBUTION, "We used paired observations.")])
def test_do_not_extend_the_claim(field, raw):
    assert read(field, raw).status == "unparsed"


def test_lexical_candidates_do_not_assert_a_test():
    assert ep.activity_candidates("walking and cycling") == ["cycling", "walking"]
    assert ep.activity_candidates("sleepwalking") == []


def test_tampering(tmp_path):
    p = tmp_path / "fake"
    p.write_text("{}")
    with pytest.raises(ValueError, match="baseline"):
        bench.report(p)
