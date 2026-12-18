"""S1. Preserve exact Unicode spans before any normalization or proposed edit."""
from dataclasses import dataclass
import hashlib
import re
import unicodedata

VERSION = "protected-spans-1"

# Independent passes deliberately allow overlap, e.g. a number inside an identifier.
_PATTERNS = {
    "number": re.compile(r"\d+(?:[.,]\d+)*(?:[eE][+\-−]?\d+)?"),
    "operator": re.compile(r"<=|>=|!=|[<>≤≥=≠±%‰+/−–—×↑↓-]"),
    "identifier": re.compile(r"(?<!\w)(?:N[CС]T[ ]?\w+|(?:PMID|PMC|NCBITaxon)[: ]*\w+)(?!\w)", re.I),
    "statistic": re.compile(r"\b(?:HR|OR|RR|CI|SD|SE|SMD|MD)\b"),
    "unit": re.compile(
        r"(?<![^\W\d_])(?:[μµu]?g|[mk]g|мг|мкг|кг|mL|ml|mmol|IU|сут|день|дня|дней|сутки|"
        r"нед\.?|недел(?:ь|и|я)|месяц(?:а|ев)?|days?|d|wks?\.?|weeks?|months?|minutes?|min|"
        r"Tage?|Wo\.?|Wochen?|Monate?|Minuten?|días?|sem\.?|semanas?|mes(?:es)?|minutos?|минут|мин)(?!\w)"),
    "negation": re.compile(
        r"\b(?:no|not|never|neither|nor|without|не|ни|нет|без|никогда|nicht|kein(?:e|en|em|er|es)?|"
        r"ohne|weder|noch|sin|nunca|ni)\b|n['’]t\b", re.I),
    "direction": re.compile(
        r"\b(?:increas(?:e|ed)|decreas(?:e|ed)|rose|fell|выросла|снизилась|увеличилась|уменьшилась|"
        r"рост|снижение|stieg|sank|anstieg|rückgang|nahm zu|nahm ab|aumentó|disminuyó|aumento|disminución)\b", re.I),
}
# These fields are opaque under spelling edits, even when malformed.
_OPAQUE = {"citation", "quote", "gene", "gene.symbol", "registry.nct", "identifier", "formula"}


@dataclass(frozen=True)
class Span:
    start: int
    end: int
    kind: str
    text: str


@dataclass(frozen=True)
class Scan:
    field: str
    sha256: str
    spans: tuple[Span, ...]
    version: str = VERSION

    def tokens(self, kind):
        return tuple(s.text for s in self.spans if s.kind == kind)

    def verify(self, raw):
        return self == protect(self.field, raw)

    def permits(self, raw, start, end, replacement):
        """One word substitution. Block both changes to and creation of protected tokens."""
        if (not self.verify(raw) or type(start) is not int or type(end) is not int
                or not 0 <= start < end <= len(raw) or not raw[start:end].isalpha()
                or not isinstance(replacement, str) or not replacement.isalpha()
                or self.tokens("unsafe") or any(s.start < end and start < s.end for s in self.spans)):
            return False
        proposed = protect(self.field, raw[:start] + replacement + raw[end:])
        delta = len(replacement) - (end - start)
        expected = tuple(s if s.end <= start else Span(s.start + delta, s.end + delta, s.kind, s.text)
                         for s in self.spans)
        return proposed.spans == expected


def protect(field, raw):
    if not isinstance(raw, str):
        raise TypeError("expected original text")
    spans = [Span(m.start(), m.end(), kind, m[0])
             for kind, pattern in _PATTERNS.items() for m in pattern.finditer(raw)]
    for i, char in enumerate(raw):
        if unicodedata.category(char).startswith("C") and char not in "\r\n\t":
            spans.append(Span(i, i + 1, "unsafe", char))
    if raw and field in _OPAQUE:
        spans.append(Span(0, len(raw), "literal", raw))
    spans.sort(key=lambda s: (s.start, s.end, s.kind))
    return Scan(field, hashlib.sha256(raw.encode()).hexdigest(), tuple(spans))


def locate_quote(source, expected_sha256, quote):
    """Match one verbatim, entire, unique field in a line-delimited source snapshot."""
    if hashlib.sha256(source.encode()).hexdigest() != expected_sha256:
        return "snapshot_mismatch", None
    if not isinstance(quote, str) or not quote.strip():
        return "quote_missing", None
    i = source.find(quote)
    if i < 0:
        return "quote_missing", None
    if source.find(quote, i + 1) >= 0:
        return "quote_ambiguous", None
    end = i + len(quote)
    if (len(quote.splitlines()) != 1 or "\n" in quote or "\r" in quote or
            (i and source[i-1] != "\n") or
            (end < len(source) and not source.startswith(("\n", "\r\n"), end))):
        return "partial_field", None
    if protect("citation", quote).tokens("unsafe"):
        return "unsafe_text", None
    return "exact", Span(i, end, "literal", quote)
