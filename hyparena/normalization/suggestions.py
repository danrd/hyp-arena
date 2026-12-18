"""Non-authoritative S3 proposals. No search in quotations or untyped prose."""
from dataclasses import dataclass
import re
import unicodedata

from . import facts
from .protection import protect
from .statements import SAFETY, read

VERSION = "label-edits-2"


def _words(labels):
    return {word for phrases in labels.values() for phrase in phrases
            for word in phrase.split() if len(word) >= 4}


# Positive list of editable label words, never operators, polarity, codes, units or numbers.
_LABELS = {
    "organism.sex": _words(facts._SEX),
    "comparison.pairing": _words(facts._PAIRING),
    "condition.diabetes_type": {"diabetes", "диабет", "mellitus", "сахарный"},
    "planned.total_n": {"participant", "participants", "teilnehmer", "teilnehmern",
                        "участников", "участника", "участник", "participante", "participantes"},
    SAFETY: {"monitoring", "surveillance", "мониторинг", "контроль", "sicherheitsüberwachung",
             "sicherheitskontrolle", "vigilancia", "supervisión"},
}
_NEGATORS = {"no", "not", "never", "without", "не", "нет", "без", "nicht", "kein", "sin"}
_WORD = re.compile(r"[^\W\d_]+", re.UNICODE)


@dataclass(frozen=True)
class Suggestion:
    start: int
    end: int
    token: str
    replacement: str
    operation: str
    value: str | int
    rule: str
    version: str = VERSION


def _script(word):
    scripts = {unicodedata.name(c, "").split(" ")[0] for c in word}
    return next(iter(scripts)) if len(scripts) == 1 and scripts <= {"LATIN", "CYRILLIC"} else None


def _edit(a, b):
    """Operation to get b from a. Call only for NFC single-code-point letters."""
    if len(a) == len(b):
        different = [i for i in range(len(a)) if a[i] != b[i]]
        if len(different) == 1:
            return "substitute"
        if len(different) == 2:
            i, j = different
            if j == i + 1 and a[i] == b[j] and a[j] == b[i]:
                return "transpose"
    elif abs(len(a) - len(b)) == 1:
        short, long = sorted((a, b), key=len)
        i = next((i for i, c in enumerate(short) if c != long[i]), len(short))
        if short[i:] == long[i+1:]:
            return "insert" if short == a else "delete"
    return None


def suggest(field, raw, *, include_roles=False):
    """Retain the original token and require a complete parse after ONE label edit."""
    labels = _LABELS.get(field)
    version = VERSION
    if include_roles and field == "masked_role":
        labels = {"assessors", "evaluators", "participants"}
        version = "role-label-edits-1"
    if not labels or raw is None:
        return ()
    scan = protect(field, raw)
    if read(field, raw).status != "unparsed":
        return ()
    # Combining sequences deliberately left unresolved until offsets are mapped.
    if len(raw) > 512 or raw != unicodedata.normalize("NFC", raw) or any(
            unicodedata.category(c).startswith("M") for c in raw):
        return ()
    options = []
    for m in _WORD.finditer(raw):
        token = m[0].lower()
        script = _script(token)
        if (not script or len(token) < 3 or token in _NEGATORS or token in labels
                or len(token) != len(m[0])):
            continue
        for word in sorted(labels):
            if _script(word) != script:
                continue
            operation = _edit(token, word)
            if operation is None or not scan.permits(raw, m.start(), m.end(), word):
                continue
            candidate = read(field, raw[:m.start()] + word + raw[m.end():])
            if candidate.status == "resolved":
                options.append(Suggestion(m.start(), m.end(), m[0], word, operation,
                                          candidate.value, candidate.rule, version))
    return tuple(options)
