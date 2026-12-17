"""Resolve a scoped reading against caller-verified source fields, without rewriting text."""
from dataclasses import asdict, dataclass
from datetime import date
import json

from .statements import read
from .protection import protect
from .suggestions import suggest

VERSION = "scoped-support-3"


@dataclass(frozen=True)
class Scope:
    study: str
    arm: str
    subject: str
    contrast: str
    phase: str
    endpoint: str
    visit: str

    def __post_init__(self):
        if not all(isinstance(s, str) and s.strip() for s in asdict(self).values()):
            raise ValueError("incomplete scope")


@dataclass(frozen=True)
class Source:
    field: str
    raw: str | None
    scope: Scope
    document: str
    revision: str
    path: str
    lineage: str
    origin: str
    start: date
    end: date | None = None

    def __post_init__(self):
        if not isinstance(self.scope, Scope) or not all(isinstance(s, str) and s.strip() for s in
                (self.field, self.document, self.revision, self.path, self.lineage, self.origin)):
            raise ValueError("incomplete source")
        if type(self.start) is not date or (self.end is not None and
                (type(self.end) is not date or self.end <= self.start)):
            raise ValueError("invalid version interval")

    @property
    def ref(self):
        return json.dumps([self.document, self.revision, self.path], ensure_ascii=False)

    def active(self, cutoff):
        return self.start <= cutoff and (self.end is None or cutoff < self.end)

    def metadata(self):
        return dict(ref=self.ref, field=self.field, lineage=self.lineage, origin=self.origin,
                    scope=asdict(self.scope), start=self.start.isoformat(),
                    end=self.end.isoformat() if self.end else None)


def _inspect(source):
    scan = protect(source.field, source.raw) if source.raw is not None else None
    reading = read(source.field, source.raw)
    if scan and scan.sha256 != reading.sha256:
        raise ValueError("reading detached from original field")
    return reading, dict(**source.metadata(), reading=asdict(reading),
                         protection=asdict(scan) if scan else None)


def resolve(primary: Source, sources, *, cutoff: date):
    """Caller attests origin and lineage. Never use a derived or proposed string as a source."""
    if type(cutoff) is not date or not primary.active(cutoff):
        raise ValueError("primary outside requested snapshot")
    if primary.origin not in {"source_field", "reviewed_field"}:
        raise ValueError("unverified primary")
    direct, inspected = _inspect(primary)
    proposals = suggest(primary.field, primary.raw)
    refs = {primary.ref: primary}
    evidence = {primary.ref: inspected}
    excluded = {}
    confirmed = {}
    same_source = {}
    if direct.status == "resolved":
        confirmed[primary.ref] = direct.value
    for other in sources:
        if other.ref in refs:
            if refs[other.ref] != other:
                raise ValueError("two different records at one versioned field path")
            continue
        refs[other.ref] = other
        if not other.active(cutoff):
            excluded[other.ref] = "outside_snapshot"
        elif other.scope != primary.scope or other.field != primary.field:
            excluded[other.ref] = "different_scope_or_field"
        elif other.origin != "reviewed_field":
            excluded[other.ref] = "unverified_origin"
        else:
            reading, evidence[other.ref] = _inspect(other)
            if reading.status != "resolved":
                excluded[other.ref] = "no_direct_reading"
            elif other.document == primary.document or other.lineage == primary.lineage:
                same_source[other.ref] = reading.value
                excluded[other.ref] = "same_source"
            else:
                confirmed[other.ref] = reading.value

    def result(status, reason, value=None, chosen=()):
        return dict(status=status, reason=reason, value=value, refs=sorted(chosen),
                    primary=primary.ref, evidence=evidence, excluded=excluded,
                    suggestions=[asdict(p) for p in proposals], version=VERSION,
                    cutoff=cutoff.isoformat(), applied=False)

    # Copies cannot corroborate an edit. Contradictions within and across
    # documents must still block a decision, even for an unparsed primary.
    explicit_fields = {**confirmed, **same_source}
    values = {json.dumps(v, sort_keys=True) for v in explicit_fields.values()}
    if len(values) > 1:
        for ref in same_source:
            del excluded[ref]
        return result("conflict", "incompatible_explicit_fields", chosen=explicit_fields)
    if direct.status == "resolved":
        return result("resolved", "direct", direct.value, [primary.ref])
    if not confirmed and len({p.value for p in proposals}) > 1:
        return result("ambiguous", "multiple_candidate_values")
    if not proposals or not confirmed:
        return result(direct.status, "no_candidate" if not proposals else "no_independent_evidence")
    explicit = next(iter(confirmed.values()))
    if any(p.value == explicit for p in proposals):
        return result("resolved", "independent_field", explicit, confirmed)
    return result("ambiguous", "suggestion_disagrees", chosen=confirmed)


def check_plan(left: Source, right: Source, *, cutoff: date):
    """Check two explicit plan constraints in a shared scope. Never fill in missing N."""
    import re
    from hashlib import sha256

    if (left.ref == right.ref or left.scope != right.scope or left.scope.phase != "planned"
            or left.field != right.field or type(cutoff) is not date):
        raise ValueError("two different planned fields in one scope required")
    evidence = {}
    for source in (left, right):
        if not source.active(cutoff) or source.origin != "reviewed_field":
            raise ValueError("unverified plan constraint")
        raw = source.raw
        parsed = None
        if raw and source.field == "plan.monitoring":
            m = re.fullmatch(r"validated monitoring=(present|absent)", raw)
            if m:
                parsed = {"planned": m[1] == "present"}
            m = re.fullmatch(r"(No )?[Mm]onitoring planned(?: in the same arm)?\.?", raw)
            if m:
                parsed = {"planned": not bool(m[1])}
        elif raw and source.field == "plan.allocation":
            m = re.fullmatch(r"([1-9][0-9]{0,8}) total in (two|[2-9]|[1-9][0-9]) equal arms", raw)
            if m:
                parsed = {"total": int(m[1]), "equal_arms": 2 if m[2] == "two" else int(m[2])}
            m = re.fullmatch(r"([1-9][0-9]{0,8}) per arm(?: for the same contrast)?", raw)
            if m:
                parsed = {"per_arm": int(m[1])}
        evidence[source.ref] = dict(**source.metadata(), raw=raw, constraint=parsed,
                                    sha256=sha256(raw.encode()).hexdigest() if raw is not None else None)
    a, b = [v["constraint"] for v in evidence.values()]
    status = "unparsed"
    if a is not None and b is not None:
        if a.keys() == b.keys():
            compatible = a == b
        else:
            constraints = {**a, **b}
            compatible = constraints["total"] == constraints["per_arm"] * constraints["equal_arms"]
        status = "compatible" if compatible else "conflict"
    return dict(status=status, evidence=evidence, refs=sorted(evidence), value=None,
                cutoff=cutoff.isoformat(), version=VERSION, applied=False)
