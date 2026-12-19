"""Conservative animal line label audit. A match does not establish strain identity."""
import unicodedata

VERSION = "strain-label-1"
_MISSING = {"unknown", "none", "n/a", "unspecified", "not reported"}


def _key(raw):
    if (not isinstance(raw, str) or not 1 <= len(raw) <= 128 or raw != raw.strip()
            or raw.lower() in _MISSING or not any(c.isalpha() for c in raw)):
        return None
    if any(not (unicodedata.category(c)[0] in "LM" or c in "0123456789 /-_.") for c in raw):
        return None
    text = unicodedata.normalize("NFC", raw)
    if unicodedata.normalize("NFKC", raw) != text or "K" in raw:
        return None
    scripts = {unicodedata.name(c, "").split(" ")[0] for c in raw if c.isalpha()}
    if len(scripts & {"LATIN", "CYRILLIC", "GREEK"}) > 1:
        return None
    return text


def audit(requested, observed, quote):
    """Check a full literal occurrence of the observed label in the original quote.

    Only boundary punctuation in this profile is supported. Preserve internal
    separators, script, case and digits. Offsets are relative to the quote.
    """
    result = dict(version=VERSION, requested=requested, observed=observed, scoring_eligible=False)
    left, right = _key(requested), _key(observed)
    if left is None or right is None:
        return dict(result, status="unresolved_label")
    if left != right:
        return dict(result, status="different_label")
    start = quote.find(observed) if isinstance(quote, str) else -1
    if start < 0:
        return dict(result, status="missing_label")
    if quote.find(observed, start + 1) >= 0:
        return dict(result, status="ambiguous_label")
    end = start + len(observed)
    before, after = quote[:start], quote[end:]
    if before and not (before[-1].isspace() or before[-1] in "([“«"):
        return dict(result, status="fragment")
    if after and not (after[0].isspace() or after[0] in ")]”»" or
                      (after[0] in ".,;:" and (len(after) == 1 or after[1].isspace()))):
        return dict(result, status="fragment")
    return dict(result, status="same_label", start=start, end=end,
                rule="exact" if requested == observed else "NFC")
