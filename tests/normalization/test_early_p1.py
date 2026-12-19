import pytest

from hyparena.normalization.taxon_terms import candidate
from scripts.validation import early_p1


@pytest.mark.parametrize("text", ["adults", "patients", "men", "female", "Mus", "Rattus",
                                  "mouse and rat", "not a rat", "mouse cells", "mоuse", "rate", "Haus",
                                  "Mäuse?", "ratón de ordenador", "NCBITaxon:010090", "mouse\u200b"])
def test_no_species_from_context(text):
    assert candidate(text).value is None


def test_animal_term_is_not_a_species_id():
    for raw in ("КРЫСЫ", "Ratten", "ratas"):
        label = candidate(raw)
        assert label.value == "rat" and label.named_taxon is None and label.raw == raw
    exact = candidate("Rattus norvegicus")
    assert exact.value == "rat" and exact.named_taxon == "NCBITaxon:10116"
    assert candidate("NCBITaxon:10116").named_taxon == exact.named_taxon
    assert candidate("NCBITaxon:9606").value is None
    assert candidate("NCBITaxon:9606").named_taxon == "NCBITaxon:9606"


def test_changed_input(tmp_path):
    p = tmp_path / "fake"
    p.write_text("{}")
    with pytest.raises(ValueError, match="unexpected"):
        early_p1.report(p)
