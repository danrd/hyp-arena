"""Numeric tokens shared by extraction validation and offline paper comparison."""
from collections import Counter
from decimal import Decimal, InvalidOperation

from .evidence import _cut
from .facts import molar_mentions, parse
from .protection import protect


def _number_spans(raw):
    """Keep the original protected tokens. A leading decimal point belongs to .05."""
    for span in protect("numeric_evidence", raw).spans:
        if span.kind != "number":
            continue
        a, b = span.start, span.end
        if a and raw[a-1] == "." and (a == 1 or not raw[a-2].isdigit()):
            a -= 1
        yield a, b


def numbers(raw):
    return [raw[a:b] for a, b in _number_spans(raw)]


def intact_phrase(source, phrase):
    """Membership only. A repeated intact occurrence supplies no unique position."""
    if not phrase or phrase not in source:
        return False
    spans = list(_number_spans(source.replace("·", "."))) if any(c.isdecimal() for c in phrase) else []
    start = source.find(phrase)
    while start >= 0:
        end = start + len(phrase)
        if (not _cut(source, start) and not _cut(source, end)
                and not any(a < start < b or a < end < b for a, b in spans)):
            return True
        start = source.find(phrase, start + 1)
    return False


def magnitude(token):
    # No rounding or unit conversion. A comma can denote grouping or a decimal.
    if "," in token:
        return token
    try:
        return Decimal(token.replace("−", "-"))
    except InvalidOperation:  # version numbers, DOI components, extreme exponents
        return None


def numeric_status(tokens, quote, source):
    if not tokens:
        return "unparsed"
    required = Counter(map(magnitude, tokens))
    if None in required:
        return "unparsed"
    if required - source:
        return "absent"
    if required - quote:
        return "elsewhere"
    if any(quote[n] > count for n, count in required.items()):
        return "ambiguous"
    return "in_quote"


def dose_check(raw, quote, text, source):
    fact = parse("intervention.dose", raw)
    out = dict(status=fact.status, rule=fact.rule, sha256=fact.sha256)
    if fact.rule == "molar":
        target = Decimal(fact.value["amount"])
        # The scoped parser accepts non-breaking spaces and boundary padding.
        _, amount, _ = next(molar_mentions(raw.strip()))
        mentions = list(molar_mentions(quote))
        matches = [span for span, _, value in mentions if value == target]
        if matches:
            out["evidence"] = "in_quote" if len(matches) == 1 else "ambiguous"
        elif any(value == target for _, _, value in molar_mentions(text)):
            out["evidence"] = "elsewhere"
        elif amount in source:
            # E.g. a list with one trailing unit. Do not assign units across numbers.
            out["evidence"] = "no_explicit_pair"
        else:
            out["evidence"] = "absent"
        out["same_digits_other_scale"] = not matches and any(n == amount for _, n, _ in mentions)
    return out
