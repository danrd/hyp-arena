"""Coarse S3 terms in an explicit animal field. Never use as species or node IDs."""
from dataclasses import dataclass

from .keys import key

VERSION = "animal-terms-1"
_COMMON = {
    "mouse": {"en": ("mouse", "mice"), "ru": ("мышь", "мыши"), "de": ("maus", "mäuse"),
              "es": ("ratón", "ratones")},
    "rat": {"en": ("rat", "rats"), "ru": ("крыса", "крысы"), "de": ("ratte", "ratten"),
            "es": ("rata", "ratas")},
}
_SCIENTIFIC = {"mus musculus": ("mouse", "NCBITaxon:10090"),
               "rattus norvegicus": ("rat", "NCBITaxon:10116")}
_IDS = {identifier: term for term, identifier in _SCIENTIFIC.values()}


@dataclass(frozen=True)
class Term:
    raw: str | None
    value: str | None
    rule: str
    named_taxon: str | None = None
    version: str = VERSION


def candidate(raw):
    label = key("label", raw)
    if label.value is None:
        return Term(raw, None, label.status)
    name = label.value.lower()
    if name in _SCIENTIFIC:
        term, identifier = _SCIENTIFIC[name]
        return Term(raw, term, "scientific_name", identifier)
    if name.startswith("ncbitaxon:"):
        identifier = key("taxon", raw)
        if identifier.status == "valid_syntax":
            return Term(raw, _IDS.get(identifier.value), "explicit_identifier", identifier.value)
    for term, forms in _COMMON.items():
        for language, words in forms.items():
            if name in words:
                return Term(raw, term, "common_name." + language)
    return Term(raw, None, "outside_dictionary")
