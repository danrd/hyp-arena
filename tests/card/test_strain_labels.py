"""One explicitly scoped designation, without any animal data."""
import pytest

from hyparena.normalization.strain import audit


@pytest.mark.parametrize("name", ["Линия Ж", "系統甲", "Σειρά Α", "Q-1.2", "Q/22", "Q_22"])
def test_scoped_name(name):
    quote = f"({name}) measured."
    result = audit(name, name, quote)
    assert result["status"] == "same_label" and not result["scoring_eligible"]
    assert quote[result["start"]:result["end"]] == name


def test_preserve_nfc_offsets():
    label = "N\u0303"
    result = audit("Ñ", label, f"({label})")
    assert result["rule"] == "NFC" and (result["start"], result["end"]) == (1, 3)


@pytest.mark.parametrize("label", [None, "", "unknown", "N/A", "unspecified", "123", "___",
                                   "Q\u200dW", "Аlpha", "AB²", "Q１２", "QK", "Q\nR"])
def test_identical_unsafe_or_missing_is_unresolved(label):
    assert audit(label, label, label)["status"] == "unresolved_label"


@pytest.mark.parametrize("a,b", [("Ж", "Щ"), ("Q", "Qx"), ("AB", "Ab"),
                                  ("A/B", "A-B"), ("A12", "A 12"), ("mouse", "mice")])
def test_no_alias_or_substring(a, b):
    for x, y in ((a, b), (b, a)):
        assert audit(x, y, f"({y})")["status"] == "different_label"


@pytest.mark.parametrize("quote", ["Q-1", "Q.1", "Q/12", "Q_1", "Q2", "2Q", "X/Q", "Q+"])
def test_no_fragment(quote):
    assert audit("Q", "Q", quote)["status"] == "fragment"


def test_unique_raw_occurrence():
    assert audit("AA", "AA", "AAA")["status"] == "ambiguous_label"
    assert audit("Ñ", "Ñ", "N\u0303")["status"] == "missing_label"
