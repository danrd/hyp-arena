"""Profile-specific lexical candidates. Keys never verify a biological claim."""
from dataclasses import dataclass
import re
import unicodedata

PROFILE = "shadow-keys-1"
TAXON_VERSION = "taxon-labels-2026-12-17.1"

# Scoped to explicit species fields. Never search prose for these strings.
# Common names are candidates, not an assertion of the species of a study.
_NAMES = {
    "10090": ("Mus musculus", "mouse", "mice"),
    "10116": ("Rattus norvegicus", "rat", "rats"),
    "9606": ("Homo sapiens", "human", "humans"),
    "6239": ("Caenorhabditis elegans", "C. elegans"),
    "7227": ("Drosophila melanogaster", "D. melanogaster"),
}
_TAXA = {name.casefold(): f"NCBITaxon:{number}" for number, names in _NAMES.items() for name in names}
if len(_TAXA) != sum(map(len, _NAMES.values())):
    raise ValueError("ambiguous taxon label in versioned dictionary")

# Explicit ASCII digits and letters. Do not repair mixed scripts or strip
# arbitrary punctuation, separators, format controls or zeros inside IDs.
_NCT = re.compile(r"(?:(?:CT\.?GOV|CLINICALTRIALS|REG|REGISTRY):[ ]*)?NCT[ ]?([0-9]{8})",
                  re.ASCII | re.IGNORECASE)
_TAXON_ID = re.compile(r"NCBITaxon:([1-9][0-9]*)", re.ASCII | re.IGNORECASE)


@dataclass(frozen=True)
class Key:
    profile: str
    raw: str | None
    value: str | None
    status: str
    rule: str
    transforms: tuple[str, ...] = ()
    version: str = PROFILE
    dictionary: str | None = None


def key(profile: str, raw: str | None) -> Key:
    if profile not in {"registry", "taxon", "gene", "label"}:
        raise ValueError(f"unsupported profile: {profile}")
    if raw is not None and not isinstance(raw, str):
        raise TypeError("expected a string or None")
    steps = []

    def result(value, status, rule):
        return Key(profile, raw, value, status, rule, tuple(steps),
                   dictionary=TAXON_VERSION if profile == "taxon" else None)

    if raw is None or not raw.strip():
        return result(None, "missing", "empty")
    if any(unicodedata.category(c) in {"Cf", "Cc", "Cs"} for c in raw):
        return result(None, "invalid", "control_character")
    surface = raw.strip(" \u00a0")
    if surface != raw:
        steps.append("trim_boundary_spaces")
    if profile == "registry":
        match = _NCT.fullmatch(surface)
        if not match:
            return result(None, "invalid", "nct_syntax")
        value = "NCT" + match[1]
        if surface != value:
            steps.append("nct_format")
        return result(value, "valid_syntax", "nct_ascii_8")
    if profile == "gene":
        # A symbol without species and stable ID can never confirm identity.
        return result(surface, "name_only", "literal_symbol")
    text = unicodedata.normalize("NFC", surface)
    if text != surface:
        steps.append("NFC")
    if profile == "label":
        return result(text, "name_only", "case_and_punctuation_preserved")
    taxon = _TAXON_ID.fullmatch(surface)
    if taxon:
        return result(f"NCBITaxon:{taxon[1]}", "valid_syntax", "explicit_taxon_id")
    if not text.isascii():
        return result(None, "unparsed", "outside_taxon_dictionary")
    name = text.casefold()
    name = re.sub(" +", " ", name)
    if name != text:
        steps.append("taxon_case_spaces")
    if name not in _TAXA:
        return result(None, "unparsed", "outside_taxon_dictionary")
    return result(_TAXA[name], "candidate", "taxon_alias")


def declared_species_id(raw: str | None) -> str | None:
    """Only listed IDs or full scientific names in a dedicated species field."""
    if not isinstance(raw, str):
        return None
    candidate = key("taxon", raw)
    if candidate.value is None:
        return None
    names = _NAMES.get(candidate.value.removeprefix("NCBITaxon:"))
    if names and (candidate.status == "valid_syntax" or
                  " ".join(raw.split()).casefold() == names[0].casefold()):
        return candidate.value
    return None


def relate(a: Key, b: Key) -> str:
    """Compare proposed keys, never use this relation alone to merge records."""
    if (a.profile, a.version, a.dictionary) != (b.profile, b.version, b.dictionary):
        return "unresolved"
    if a.value is None or b.value is None:
        return "unresolved"
    if a.value != b.value:
        return "distinct"
    return "name_only" if "name_only" in {a.status, b.status} else "same"
