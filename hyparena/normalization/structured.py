"""Experimental comparison with one independently attested structured field.

The caller supplies provenance, scope, validity interval and an independent
digest. This does not authenticate a source or select among competing records.
"""
from dataclasses import asdict
from datetime import date
import hashlib
import json
import re

from .statements import read
from .suggestions import suggest
from .support import Scope, Source
from .taxon_terms import candidate
from ..tools.trials import outcome_snapshot

VERSION = "structured-support-1"
PATHS = {
    "planned.total_n": "/protocolSection/designModule/enrollmentInfo/count",
    "masked_role": "/protocolSection/designModule/designInfo/maskingInfo/whoMasked",
    "organism.species": "/organism/taxon",
}
ROLES = {"OUTCOMES_ASSESSOR": "assessors", "PARTICIPANT": "participants"}


def study_scope(nct):
    return Scope(nct, "all", "participants", "study", "planned", "all", "plan")


def digest(raw):
    return hashlib.sha256(raw.encode("utf-8")).hexdigest() if raw is not None else None


def _unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate JSON field")
    return result


def _protocol(source, cutoff, *, masking_info=False):
    nct = source.scope.study
    if not re.fullmatch(r"NCT[0-9]{8}", nct) or source.scope != study_scope(nct):
        return "wrong_scope", None
    try:
        study = json.loads(source.raw, object_pairs_hook=_unique)
        snap = outcome_snapshot(study, as_of=cutoff)
        if snap["nct_id"] != nct:
            return "wrong_study", None
        if (snap["status"] not in {"protocol_only", "posted_results"}
                or snap["snapshot_posted"] != source.revision
                or snap["record_first_posted"] > snap["snapshot_posted"]):
            return "outside_snapshot", None
        if source.field == "planned.total_n":
            entry = snap["enrollment"]
            if entry.get("type") != "ESTIMATED":
                return "wrong_type", None
            n = entry.get("count")
            return (None, n) if type(n) is int and n > 0 else ("invalid_count", None)
        mask = snap["design"].get("maskingInfo", {})
        if masking_info:
            return None, mask
        who = mask.get("whoMasked")
        if (mask.get("masking") == "SINGLE" and isinstance(who, list) and len(who) == 1
                and isinstance(who[0], str) and who[0] in ROLES):
            return None, ROLES[who[0]]
        return "unsupported_masking", None
    except (ValueError, AttributeError, TypeError):
        return "invalid_record", None


def compare(primary: Source, other: Source, *, cutoff: date, expected_sha256: str | None):
    field = primary.field
    report = dict(version=VERSION, cutoff=cutoff.isoformat(),
                  primary=dict(**primary.metadata(), sha256=digest(primary.raw)),
                  support=dict(**other.metadata(), sha256=digest(other.raw)))

    def finish(status, value=None):
        return dict(**report, status=status, value=value)

    if type(cutoff) is not date or not primary.active(cutoff) or not other.active(cutoff):
        return finish("outside_snapshot")
    if any(s.origin not in {"source_field", "reviewed_field"} for s in (primary, other)):
        return finish("unverified")
    if primary.lineage == other.lineage or primary.document == other.document:
        return finish("same_source")
    if other.scope != primary.scope or other.field != field:
        return finish("wrong_scope")
    if field not in PATHS or other.path != PATHS[field]:
        return finish("wrong_path")
    taxon = field == "organism.species"
    if other.raw is None:
        return finish("missing_code" if taxon else "missing_record")
    if report["support"]["sha256"] != expected_sha256:
        return finish("unverified")
    if taxon:
        if not re.fullmatch(r"NCBITaxon:[1-9][0-9]*", other.raw):
            return finish("invalid_code")
        code = candidate(other.raw)
        if code.value is None:
            return finish("unsupported_code")
        term = candidate(primary.raw)
        report["reading"] = asdict(term)
        if term.named_taxon:
            if term.named_taxon != other.raw:
                return finish("conflict")
            return finish("confirmed", other.raw)
        if term.value is None:
            return finish("unparsed")
        if term.value != code.value:
            return finish("ambiguous")
        return finish("supported", other.raw)

    error, value = _protocol(other, cutoff)
    if error:
        return finish(error)
    direct = read(field, primary.raw)
    report["reading"] = asdict(direct)
    if direct.status == "resolved":
        return finish("confirmed", value) if direct.value == value else finish("conflict")
    edits = suggest(field, primary.raw, include_roles=True)
    report["proposals"] = [asdict(e) for e in edits]
    if not edits:
        return finish("unparsed")
    if {e.value for e in edits} != {value}:
        return finish("ambiguous")
    return finish("supported", value)
