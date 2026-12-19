import pytest

from hyparena.normalization import disease


def test_descriptor_uses_the_whole_category_c_name_or_exact_typed_id():
    assert disease.descriptor("Heart Failure") == disease.descriptor("heart failure") == "MeSH:D006333"
    assert disease.descriptor("MeSH:D006333") == "MeSH:D006333"
    assert disease.descriptor("Diabetes Mellitus, Type 1") == "MeSH:D003922"
    assert disease.descriptor("Diabetes Mellitus, Type 2") == "MeSH:D003924"


@pytest.mark.parametrize("value", [
    None, 3, "", "unknown", " diabetes mellitus", "Heart Failure!", "Hеart Failure", "Heart Failuer",
    "MeSH:D0063330", "D006333", "MeSH:D００６３３３", "MeSH:d006333", "Heart Failure and Obesity",
    "without hypertension", "no hypertension", "Hypertension\u200b", "Syndrome Z9",
])
def test_unknowns_do_not_converge_even_with_identical_spellings(value):
    assert disease.descriptor(value) is None
    assert disease.audit(value, value, model=True, support=value, quote=str(value),
                         confirmed=True)["status"] in {"missing_request", "unresolved_descriptor"}


def audit(**kwargs):
    params = dict(requested="MeSH:D006333", observed="Heart Failure", support="Heart Failure",
                  model=True, quote="Ω (Heart Failure).", confirmed=True)
    return disease.audit(**dict(params, **kwargs))


def test_scope_and_role_are_required_separately():
    result = audit()
    assert result["status"] == "same_descriptor" and result["scoring_eligible"] is False
    assert "Ω (Heart Failure)."[result["start"]:result["end"]] == result["observed"]
    assert audit(confirmed=False, quote="without Heart Failure.")["status"] == "role_unconfirmed"
    assert audit(confirmed=1)["status"] == "role_unconfirmed"
    assert audit(model=None)["status"] == "model_unconfirmed"
    assert audit(support="Ω (Heart Failure).")["status"] == "support_mismatch"
    assert audit(quote="Heart Failure, Systolic")["status"] == "fragment"
    assert audit(quote="Heart Failure and Heart Failure")["status"] == "missing_or_repeated"
    assert audit(quote="Obesity")["status"] == "missing_or_repeated"
    assert audit(requested="Heart Failure, Systolic")["status"] == "different_descriptor"


def test_vocab_change_stops_lookup(tmp_path, monkeypatch):
    path = tmp_path / "vocab.json"
    path.write_text("{}")
    monkeypatch.setattr(disease, "VOCAB", path)
    disease._index.cache_clear()
    with pytest.raises(ValueError, match="vocabulary changed"):
        disease.descriptor("Heart Failure")
