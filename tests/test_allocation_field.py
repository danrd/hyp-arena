import pytest

from hyparena.normalization import allocation as a


@pytest.mark.parametrize("value,expected", [
    ("RANDOMIZED", True), ("NON_RANDOMIZED", False), ("NA", None), (None, None),
    ("randomized", None), ("NON RANDOMIZED", None), ("not randomized", None),
])
def test_codes_are_exact(value, expected):
    result = a.read(value, field=a.CTGOV)
    assert result["randomized"] is expected
    assert result["status"] == ("resolved" if expected is not None else
                                "not_applicable" if value == "NA" else "missing" if value is None else "invalid")


@pytest.mark.parametrize("value", ["nonrandomised", "non randomized", "Not Randomized", "нерандомизированное",
                                   "не рандомизированное", "nicht zufa\u0308llig", "no aleatoria"])
def test_negative_field(value):
    result = a.read(value, field="allocation")
    assert result["raw"] == value and result["randomized"] is False


@pytest.mark.parametrize("value", ["randomzied", "randomized, non randomized", "non\u200brandomized",
                                   "not stated", "randomized trial", False, "", None, "rаndomized"])
def test_unknown_is_not_negative(value):
    assert a.read(value, field="allocation")["randomized"] is None


def test_scope_and_conflicting_entries(monkeypatch):
    with pytest.raises(ValueError):
        a.read("randomized", field="title")
    monkeypatch.setitem(a._LABELS, "conflict", {False: ("randomized",)})
    result = a.read("randomized", field="allocation")
    assert result["randomized"] is None and result["status"] == "ambiguous"
