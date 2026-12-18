"""P1: explicit survival and activity predicates in an independently pinned statement or pair.

The source role comes from the caller. A past-tense result and a declared
hypothesis use different grammars. This module never fills a card field.
"""
from dataclasses import dataclass
import re
import unicodedata

from . import endpoints, facts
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
# Full labels must use the language of the assertion. Shared field rules
# supply the canonical value. Grammatical gender alone is never used.
_SEX_FIELDS = {
    "en": ("sex", ("female", "male"), ("female sex", "male sex")),
    "ru": ("пол", ("женский", "мужской"), ("женский пол", "мужской пол")),
    "de": ("geschlecht", ("weiblich", "männlich"), ("weibliches geschlecht", "männliches geschlecht")),
    "es": ("sexo", ("femenino", "masculino"), ("sexo femenino", "sexo masculino")),
}
_SCOPED = re.compile(r"(?P<base>[^()]*[^()\s])[ \u00a0]+\((?:(?P<key>\w+):[ \u00a0]+)?(?P<value>[^():]+)\)")
_NEUTRAL = {
    "en": "Supplementary material is available online.",
    "ru": "Дополнительные материалы доступны онлайн.",
    "de": "Ergänzendes Material ist online verfügbar.",
    "es": "El material suplementario está disponible en línea.",
}
_SPACE = r"[ \u00a0]+"
# Only the metric between these exact participant markers is a candidate.
_PARTICIPANTS = {
    "en": ("the", "of study participants"),
    "ru": ("", "у участников исследования"),
    "de": ("die", "der Studienteilnehmer"),
    "es": ("la", "de los participantes del estudio"),
}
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


def _distance(raw, lang):
    """Keep offsets in raw text even when the comparison form changes length."""
    prefix, suffix = _PARTICIPANTS[lang]
    words = list(re.finditer(r"[^ \u00a0]+", raw))
    first, end = len(prefix.split()), len(words) - len(suffix.split())
    if first >= end:
        return None
    a, b = words[first].start(), words[end - 1].end()
    if (_surface(raw[:a]) != (prefix + " " if prefix else "")
            or _surface(raw[b:]) != " " + _surface(suffix)):
        return None
    metric = _surface(raw[a:b])
    if lang == "ru":
        # Direct object in the accusative. The field grammar uses the nominative.
        if not metric.startswith("дистанцию "):
            return None
        metric = "дистанция " + metric.removeprefix("дистанцию ")
    parsed = endpoints.match(endpoints.ACTIVITY, metric)
    if not parsed or not parsed[1].endswith("." + lang):
        return None
    return parsed[0], parsed[1], (a, b)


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
        distance_verb = role == "result" and lang == "ru" and verb in ("увеличил", "уменьшил")
        if distance_verb:
            up, down = ("увеличил",), ("уменьшил",)
        if verb not in up + down:
            continue
        spans = {k: list(match.span(k)) for k in ("subject", "verb", "object")}
        frame = dict(language=lang, direction="increase" if verb in up else "decrease",
                     endpoint="survival", role=role, quote_sha256=digest(text), spans=spans)
        for label, level in zip(objects, ("cellular", "organismal"), strict=True):
            if not distance_verb and obj == _surface(label):
                return dict(frame, level=level)
        scoped = _SCOPED.fullmatch(match["object"])
        if not scoped:
            continue
        outcome = scoped.span("base")
        if distance_verb or _surface(scoped["base"]) != _surface(objects[1]):
            distance = _distance(scoped["base"], lang)
            if distance is None:
                continue
            activity, rule, outcome = distance
            frame.update(endpoint="distance_at_six_minutes", activity=activity, activity_rule=rule)
        key, labels, phrases = _SEX_FIELDS[lang]
        if scoped["key"] is not None and _surface(scoped["key"]) != key:
            continue
        allowed = labels if scoped["key"] is not None else phrases
        if _surface(scoped["value"]) not in allowed:
            continue
        fact = facts.parse("organism.sex", scoped["value"])
        if fact.status == "resolved":
            for field, interval in (("sex", scoped.span("value")), ("outcome", outcome)):
                spans[field] = [match.start("object") + n for n in interval]
            return dict(frame, level="organismal", sex=fact.value, sex_rule=fact.version)
    return None


def reported_direction(frame, quote, value, support):
    """Check a supplied result code against its own parsed quote. Never supply a code."""
    if frame["role"] != "result" or frame["quote_sha256"] != digest(quote):
        raise ValueError("expected the original parsed result")
    if value is None:
        return "missing"
    if not support:
        return "direction_support_missing"
    if support != quote[slice(*frame["spans"]["verb"])]:
        return "direction_support_mismatch"
    if value not in ("increase", "decrease", "no_effect"):
        return "direction_not_specific"
    if value != frame["direction"]:
        return "direction_contradicted_in_quote"
    return "verified"


def matches_outcome(frame, text, label):
    """Match the whole object or its exact outcome when scope is checked separately."""
    spans = frame["spans"]
    if label == text[slice(*spans["object"])]:
        return True
    return ("sex" in frame and "outcome" in spans
            and label == text[slice(*spans["outcome"])])


def matches_measure(frame, text, label):
    """Survival cards also use the whole scoped outcome. Activity has a separate metric."""
    if frame["endpoint"] == "survival":
        return matches_outcome(frame, text, label)
    return label == text[slice(*frame["spans"]["outcome"])]


def paired_context(text, quote, subject, *, role):
    """Require full coverage of two sentences and disjoint or neutral context.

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
    raw = text[slice(*other)]
    context = dict(selected=list(selected), neighbor=list(other), neighbor_sha256=digest(raw))
    if _surface(raw) == _surface(_NEUTRAL[focus["language"]]):
        return dict(context, version="supplement-note-1")
    neighbor = parse(raw, subject, role=role)
    if neighbor is None or neighbor["language"] != focus["language"]:
        return None
    if "activity" in focus or "activity" in neighbor:
        if ({focus.get("activity"), neighbor.get("activity")} != {"walking", "cycling"}
                or focus["sex"] != neighbor["sex"]):
            return None
        context.update(version="paired-activities-1", neighbor_activity=neighbor["activity"],
                       neighbor_sex=neighbor["sex"])
    elif "sex" in focus or "sex" in neighbor:
        if {focus.get("sex"), neighbor.get("sex")} != {"female", "male"}:
            return None
        context.update(version="paired-strata-1", neighbor_sex=neighbor["sex"])
    elif neighbor["level"] == focus["level"]:
        return None
    else:
        context["version"] = "paired-survival-1"
    return dict(context, neighbor_level=neighbor["level"], neighbor_direction=neighbor["direction"])


def _scope_matches(claim, population, frame, text):
    if claim.sex_scope != "unspecified":
        return False
    if "sex" not in frame:
        return "sex" not in claim.qualifiers and population.sex == "unknown"
    if population.span != text[slice(*frame["spans"]["sex"])]:
        return False
    for value in (claim.qualifiers.get("sex"), population.sex):
        fact = facts.parse("organism.sex", value)
        if fact.status != "resolved" or fact.value != frame["sex"]:
            return False
    return True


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
    if (claim.object.label != card.pico.outcome.span
            or not matches_outcome(frame, source.text, claim.object.label)):
        return stop("unbound_outcome")
    metric = card.pico.outcome.metric
    if ((metric != "unknown" and not matches_measure(frame, source.text, metric))
            or ("measure" in claim.qualifiers
                and not matches_measure(frame, source.text, claim.qualifiers["measure"]))):
        return stop("unbound_measure")
    if "activity" in frame:
        if card.pico.outcome.endpoint != "unknown":
            return stop("unsupported_endpoint_class")
        if (card.pico.time != "unknown" or "time_point" in claim.qualifiers
                or (card.expected_effect or {}).get("time_point") not in (None, "unknown")):
            return stop("unbound_visit")
    if not _scope_matches(claim, card.pico.population, frame, source.text):
        return stop("unbound_population_scope")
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
