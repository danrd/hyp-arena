"""Locate field support without rewriting text or inferring its meaning."""
from dataclasses import dataclass
import hashlib
import unicodedata

VERSION = "local-support-1"
Span = tuple[int, int]


def digest(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _word(c):
    return c == "_" or unicodedata.category(c)[0] in "LMN"


def _cut(text, pos):
    if pos == 0 or pos == len(text):
        return False
    left, right = text[pos-1], text[pos]
    if _word(left) and _word(right):
        return True
    if left in "+-−<>≤≥±" and right.isdecimal():
        return True
    if left.isdecimal() and right == "%":
        return True
    if left in ".," and pos >= 2 and text[pos-2].isdecimal() and right.isdecimal():
        return True
    return (right in ".," and pos + 1 < len(text)
            and left.isdecimal() and text[pos+1].isdecimal())


@dataclass(frozen=True)
class Window:
    """Trusted section and sentence offsets from the snapshot segmenter."""
    section: Span
    quote: Span
    previous: Span | None = None
    following: Span | None = None

    def verify(self, text, quote):
        start, stop = self.section
        if not 0 <= start < stop <= len(text):
            raise ValueError("invalid section")
        last = start
        for span in (self.previous, self.quote, self.following):
            if span is None:
                continue
            a, b = span
            if type(a) is not int or type(b) is not int or not last <= a < b <= stop:
                raise ValueError("invalid evidence window")
            last = b
        if text[slice(*self.quote)] != quote:
            raise ValueError("quote detached from source")
        left = (self.previous or self.quote)[0]
        right = (self.following or self.quote)[1]
        return dict(version=VERSION, section=self.section, quote=self.quote, previous=self.previous,
                    following=self.following, window_sha256=digest(text[left:right]),
                    quote_sha256=digest(quote))

    def locate(self, text, raw):
        if raw is None or not raw.strip():
            return dict(status="unbound")
        if any(unicodedata.category(c) in {"Cf", "Cc"} and c not in "\r\n\t" for c in raw):
            return dict(status="unsafe")
        lo, hi = self.section
        a = text.find(raw, lo, hi)
        if a < 0:
            return dict(status="outside_section" if raw in text else "missing")
        if text.find(raw, a+1, hi) >= 0:
            return dict(status="ambiguous")
        b = a + len(raw)
        if _cut(text, a) or _cut(text, b):
            return dict(status="fragment")
        for label, span in (("local", self.quote), ("previous", self.previous), ("next", self.following)):
            if span and span[0] <= a and b <= span[1]:
                return dict(status=label, start=a, end=b)
        if any(span and a < span[1] and span[0] < b for span in
               (self.quote, self.previous, self.following)):
            return dict(status="crossing")
        return dict(status="remote")
