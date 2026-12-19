"""Diagnostic identity of explicitly bound disease fields in animal models."""
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import json
import re

VERSION = "disease-mesh-1"
VOCAB = Path(__file__).resolve().parents[1] / "novelty/data/condition_vocab.json"
DIGEST = "0491c69b8aedfc24ba67f443f1c0de42dc87c87388486a61417261041c28d119"


@lru_cache(maxsize=1)
def _index():
    raw = VOCAB.read_bytes()
    if sha256(raw).hexdigest() != DIGEST:
        raise ValueError("condition vocabulary changed; review and version the disease profile")
    names, identifiers = {}, set()
    for term, entry in json.loads(raw)["terms"].items():
        if not any(re.match(r"C[0-9]{2}(?:\.|$)", tree) for tree in entry.get("tree") or []):
            continue
        ui = entry.get("ui")
        if not ui or not re.fullmatch(r"D[0-9]{6,9}", ui):
            continue
        code = "MeSH:" + ui
        identifiers.add(code)
        name = term.lower() if term.isascii() else term
        names.setdefault(name, set()).add(code)
    return names, identifiers


def descriptor(value):
    """No free-text search, hierarchy expansion, typo repair or inferred aliases."""
    if not isinstance(value, str) or not value or len(value) > 512:
        return None
    names, identifiers = _index()
    if value.startswith("MeSH:"):
        return value if value in identifiers else None
    key = value.lower() if value.isascii() else value
    codes = names.get(key, ())
    return next(iter(codes)) if len(codes) == 1 else None


def audit(requested, observed, *, model, support, quote, confirmed=False):
    """The caller must separately attest the positive model role for this reading.

    The quote and label are never rewritten. Offsets refer to the original quote.
    """
    left, right = descriptor(requested), descriptor(observed)
    trace = dict(version=VERSION, vocabulary=DIGEST, requested=requested, observed=observed,
                 requested_id=left, observed_id=right, scoring_eligible=False)
    if requested is None:
        return dict(trace, status="missing_request")
    if not left or not right:
        return dict(trace, status="unresolved_descriptor")
    if left != right:
        return dict(trace, status="different_descriptor")
    if model is not True:
        return dict(trace, status="model_unconfirmed")
    if support != observed or not isinstance(quote, str):
        return dict(trace, status="support_mismatch")
    start = quote.find(observed)
    if start < 0 or quote.find(observed, start + 1) >= 0:
        return dict(trace, status="missing_or_repeated")
    end = start + len(observed)
    if ((start and not (quote[start - 1].isspace() or quote[start - 1] in "([“«"))
            or (end < len(quote) and not (quote[end].isspace() or quote[end] in ")]”»"
                                         or quote[end:] == "."))):
        return dict(trace, status="fragment")
    if confirmed is not True:
        return dict(trace, status="role_unconfirmed")
    return dict(trace, status="same_descriptor", start=start, end=end)
