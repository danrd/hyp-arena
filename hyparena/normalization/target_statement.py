"""P1: explicit survival predicates in an independently pinned statement or pair.

The source role comes from the caller. A past-tense result and a declared
hypothesis use different grammars. This module never fills a card field.
"""
from dataclasses import dataclass
import re
import unicodedata

from .evidence import digest
from .target_scope import Decision, human_target

VERSION = "target-statement-1"

# The entire grammatical object identifies the bearer of survival. Material
# in a modifier, a donor or an assay setting alone cannot satisfy this rule.
_OBJECTS = {
    "en": ("survival of isolated human fibroblasts", "survival of study participants"),
    "ru": ("выживаемость изолированных фибробластов человека", "выживаемость участников исследования"),
    "de": ("das Überleben isolierter menschlicher Fibroblasten", "das Überleben der Studienteilnehmer"),
    "es": ("la supervivencia de fibroblastos humanos aislados", "la supervivencia de los participantes del estudio"),
}
_VERBS = {
    "en": (("increases", "raises"), ("decreases", "reduces"), ("increased", "decreased")),
    "ru": (("повышает", "увеличивает"), ("снижает", "уменьшает"), ("повысил", "снизил")),
    "de": (("erhöht", "steigert"), ("senkt", "verringert"), ("erhöhte", "senkte")),
    "es": (("aumenta", "incrementa"), ("disminuye", "reduce"), ("aumentó", "disminuyó")),
}
_SPACE = r"[ \u00a0]+"
# A single named factor. Identity must be supplied separately and match verbatim.
_SENTENCE = re.compile(r"(?P<subject>[^\W_]+)" + _SPACE + r"(?P<verb>[^\s.]+)"
                       + _SPACE + r"(?P<object>[^.]+)\.")


@dataclass(frozen=True)
class Assertion:
    document: str
    text: str
    expected_sha256: str


def _surface(raw):
    return re.sub(_SPACE, " ", unicodedata.normalize("NFC", raw)).lower()


def parse(text, subject, *, role):
    """Match the whole sentence. Offsets are in the original Python string."""
    if role not in ("hypothesis", "result"):
        raise ValueError("unsupported source role")
    if not text or any(unicodedata.category(c) in {"Cf", "Cc", "Cs"} for c in text):
        return None
    match = _SENTENCE.fullmatch(text)
    if not match or match["subject"] != subject:
        return None
    verb, obj = _surface(match["verb"]), _surface(match["object"])
    for lang, objects in _OBJECTS.items():
        up, down, past = _VERBS[lang]
        if role == "result":
            up, down = (past[0],), (past[1],)
        if verb not in up + down:
            continue
        for label, level in zip(objects, ("cellular", "organismal"), strict=True):
            if obj == _surface(label):
                return dict(language=lang, level=level, direction="increase" if verb in up else "decrease",
                            endpoint="survival", role=role, quote_sha256=digest(text),
                            spans={k: list(match.span(k)) for k in ("subject", "verb", "object")})
    return None


def paired_context(text, quote, subject, *, role):
    """Recognize exactly two independent statements with distinct survival bearers.

    Positions are relative to the complete input. No sentence can contribute
    a field to the other. The grammar excludes internal periods.
    """
    focus = parse(quote, subject, role=role)
    if focus is None:
        return None
    separator = re.search(r"(?<=\.)[ \u00a0\t\r\n]+", text)
    if not separator:
        return None
    left = (0, separator.start())
    right = (separator.end(), len(text))
    if text[slice(*left)] == quote:
        selected, other = left, right
    elif text[slice(*right)] == quote:
        selected, other = right, left
    else:
        return None
    neighbor = parse(text[slice(*other)], subject, role=role)
    if (neighbor is None or neighbor["language"] != focus["language"]
            or neighbor["level"] == focus["level"]):
        return None
    return dict(version="paired-survival-1", selected=list(selected), neighbor=list(other),
                neighbor_sha256=neighbor["quote_sha256"], neighbor_level=neighbor["level"],
                neighbor_direction=neighbor["direction"])


def audit(card, source: Assertion):
    """Bind the primary claim to its own complete source sentence, never to claim_plain."""
    trace = dict(version=VERSION, document=source.document, sha256=digest(source.text))

    def stop(reason):
        return Decision("unknown", reason), trace

    if not source.document.strip() or source.document != card.raw_id:
        return stop("wrong_document")
    if trace["sha256"] != source.expected_sha256:
        return stop("unverified_snapshot")
    primary = [c for c in card.claims if c.primary is True]
    if len(primary) != 1:
        return stop("primary_not_unique")
    claim = primary[0]
    if not claim.id.strip() or sum(c.id == claim.id for c in card.claims) != 1:
        return stop("ambiguous_claim_id")
    trace["claim_id"] = claim.id
    if (claim.link != "outcome" or claim.role != "outcome" or claim.stated_as != "claimed"
            or claim.is_implicit):
        return stop("wrong_claim_role")
    if not claim.source_span:
        return stop("incomplete_assertion")
    if claim.source_span != source.text:
        context = paired_context(source.text, claim.source_span, claim.subject.label, role="hypothesis")
        if context is None:
            return stop("incomplete_assertion")
        trace["context"] = context
    factors = card.pico.intervention
    if len(factors) != 1 or factors[0].label != claim.subject.label:
        return stop("unbound_subject")
    frame = parse(claim.source_span, claim.subject.label, role="hypothesis")
    if frame is None:
        return stop("unsupported_statement")
    if "context" in trace:
        start = trace["context"]["selected"][0]
        frame["spans"] = {key: [start + a, start + b] for key, (a, b) in frame["spans"].items()}
    trace["frame"] = frame
    obj = source.text[slice(*frame["spans"]["object"])]
    if obj != claim.object.label or obj != card.pico.outcome.span:
        return stop("unbound_outcome")
    direction = frame["direction"]
    if (claim.relation != {"increase": "promotes", "decrease": "suppresses"}[direction]
            or claim.qualifiers.get("direction", direction) != direction
            or card.pico.outcome.direction != direction):
        return stop("direction_conflict")
    if human_target(card).state != "confirmed":
        return stop("unverified_population")
    cell = frame["level"] == "cellular"
    if claim.level is not None and claim.level != ("cell" if cell else "organism"):
        return stop("claim_level_conflict")
    return Decision("confirmed" if cell else "contradicted", "explicit_" + frame["level"]), trace
