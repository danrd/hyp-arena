from dataclasses import replace

import pytest

from hyparena.normalization import key, relate


@pytest.mark.parametrize("text", ["NCT0000123", "NCT000012345", "NCT00001O23", "NСT00000123",
                                  "NCT０００００１２３", "NCT00 000123", "NCT00000123\n",
                                  "NCT0000\u200b0123", "PMID:NCT00000123",
                                  "ISRCTN1234567", "ISRCTN123456789", "ISRCTN12 345678",
                                  "DRKS0001234", "ACTRN1234567890123", "UMIN00012345",
                                  "EudraCT: 1999-001234-56", "CTIS: 2022-400123-45-00",
                                  "PMID:ISRCTN12345678"])
def test_no_id_repair(text):
    parsed = key("registry", text)
    assert parsed.raw == text and parsed.status == "invalid" and parsed.value is None


def test_valid_syntax_is_not_registry_verification():
    x = key("registry", " CT.gov:nct 00000123 ")
    assert x.value == "NCT00000123" and x.status == "valid_syntax"
    assert key("registry", x.value).value == x.value
    assert x.transforms == ("trim_boundary_spaces", "nct_format")


@pytest.mark.parametrize("raw,canonical,rule,transform", [
    (" ISRCTN: isrctn 12345678 ", "ISRCTN12345678", "isrctn_ascii_8", "isrctn_format"),
    ("drks00012345", "DRKS00012345", "drks_ascii_8", "drks_format"),
    ("ANZCTR: actrn 12620000123456", "ACTRN12620000123456", "actrn_ascii_14", "actrn_format"),
    ("JPRN-UMIN000012345", "UMIN000012345", "umin_ascii_9", "umin_format"),
    ("EudraCT: 2020-001234-56", "EUCTR2020-001234-56", "euctr_ascii", "euctr_format"),
    ("2020-001234-56", "EUCTR2020-001234-56", "euctr_ascii", "euctr_format"),
    ("CTIS: 2023-501234-56-00", "EUCT2023-501234-56-00", "euct_ctis_ascii", "euct_format"),
    ("EUCT 2023-501234-56-00", "EUCT2023-501234-56-00", "euct_ctis_ascii", "euct_format"),
])
def test_non_nct_registry_keys_are_canonical_and_idempotent(raw, canonical, rule, transform):
    parsed = key("registry", raw)
    assert parsed.value == canonical and parsed.status == "valid_syntax" and parsed.rule == rule
    assert transform in parsed.transforms
    again = key("registry", canonical)
    assert again.value == canonical and again.status == "valid_syntax" and again.transforms == ()


def test_typed_names_and_abstention():
    assert key("taxon", "human").value == "NCBITaxon:9606"
    for label in ["patients", "men", "female mice", "human fibroblasts", "Drosophila", "unknown"]:
        a = key("taxon", label)
        assert a.status == "unparsed" and relate(a, a) == "unresolved"
    assert key("taxon", None).status == "missing"
    a = key("taxon", "MUS  MUSCULUS")
    assert a.status == "candidate" and a.value == "NCBITaxon:10090"
    assert relate(a, key("taxon", "mouse")) == "same"
    assert relate(a, replace(a, dictionary="modified")) == "unresolved"
    assert relate(a, key("label", a.value)) == "unresolved"
    assert relate(key("gene", "Abc"), key("gene", "ABC")) == "distinct"
    assert relate(key("label", "A+B"), key("label", "A-B")) == "distinct"
    assert relate(key("label", "m²"), key("label", "m2")) == "distinct"
    assert relate(key("label", "ä"), key("label", "a\u0308")) == "name_only"
    with pytest.raises(ValueError):
        key("general", "X")
