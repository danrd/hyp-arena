"""Read-only comparison of space-joined and field-local evidence.

Only explicit positive-width patterns are supported. Offsets refer to original
Python strings, even for a length-changing lowercase transform. No raw fields
are included in the returned trace.
"""
from bisect import bisect_left, bisect_right
from itertools import accumulate
import re

from hyparena.reading import effect_class
from hyparena.scoring import v3_extra


def trace(fields, patterns, *, lower=False):
    """Trace non-overlapping hits per regex. Re-run each field independently."""
    fields = list(fields)
    if len({name for name, _ in fields}) != len(fields):
        raise ValueError("duplicate field name")
    spans = []
    pos = 0
    for name, raw in fields:
        value = raw.lower() if lower else raw
        offsets = (list(accumulate((len(c.lower()) for c in raw), initial=0))
                   if len(value) != len(raw) else range(len(raw) + 1))
        spans.append((name, value, pos, pos + len(value), offsets))
        pos += len(value) + 1
    joined = " ".join(s[1] for s in spans)
    result = dict(local=[], crossing=[])
    for key, rx in patterns:
        def hits(value, start, sources):
            for m in rx.finditer(value):
                if not m[0]:
                    raise ValueError("zero-width match")
                parts = []
                for name, _, left, right, offsets in sources:
                    a, b = max(left, start + m.start()), min(right, start + m.end())
                    if a < b:
                        parts.append([name, bisect_right(offsets, a-left)-1, bisect_left(offsets, b-left)])
                yield dict(rule=key, parts=parts)
        for span in spans:
            result["local"].extend(hits(span[1], span[2], [span]))
        result["crossing"].extend(hit for hit in hits(joined, 0, spans) if len(hit["parts"]) > 1)
    return result


def outcome_fields(e):
    return [("primary_outcome", e.primary_outcome or ""),
            *((f"primary_outcomes[{i}]", value) for i, value in enumerate(e.primary_outcomes or []))]


def ex_vivo_trace(card, implementation=None):
    e = card.decisive_experiment
    if str(e.system or "").lower() != "human":
        return dict(value=False, local=[], crossing=[])
    direct = str(e.design).lower() in ("rct", "cluster_rct") and str(e.tested_scope).lower() == "direct"
    components = (implementation.get("component_checks") or []) if isinstance(implementation, dict) else []
    targets = [(f"component_checks[{i}].target_system", str(cc.get("target_system") or ""))
               for i, cc in enumerate(components) if isinstance(cc, dict)]
    tokens = [(tok, re.compile(re.escape(tok))) for tok in v3_extra.EX_VIVO_TOKENS]
    structural = [(tok, rx) for tok, rx in tokens if tok != "ex vivo"]
    span = [("span", e.span or "")]
    outcomes = outcome_fields(e)
    # The historical nested join includes an empty slot when the list is absent.
    pieces = [trace(span + outcomes, structural, lower=True),
              trace(outcomes, [("ex vivo", re.compile("ex vivo"))], lower=True),
              trace(targets, tokens, lower=True)]
    if not direct:
        pieces.append(trace(span, [("ex vivo", re.compile("ex vivo"))], lower=True))
    result = {k: [hit for piece in pieces for hit in piece[k]] for k in ("local", "crossing")}
    return dict(result, value=bool(result["local"]))


def local_ex_vivo(card, implementation=None):
    return ex_vivo_trace(card, implementation)["value"]


def mcid_trace(card):
    fields = outcome_fields(card.decisive_experiment)
    if len(fields) == 1:
        fields.append(("primary_outcomes[]", ""))
    fields.append(("pico.outcome.metric", card.pico.outcome.metric or ""))
    result = trace(fields, [(name, re.compile(rx, re.I)) for name, rx, *_ in effect_class._MCIDS])
    return dict(result, value=result["local"][0]["rule"] if result["local"] else None)


def target_trace(card):
    """Trace lexical inputs only. The scorer separately checks taxon, source and exclusions."""
    pop = card.pico.population
    fields = [("population.label", pop.label or ""), ("population.condition", pop.condition or ""),
              ("claim_plain", card.claim_plain or "")]
    def scan(parts, tokens):
        return trace(parts, [(tok, re.compile(re.escape(tok))) for tok in tokens], lower=True)
    return dict(population=scan(fields, v3_extra._HUMAN_POPULATION_TOKENS),
                cellular=scan(fields[-1:] + fields[:-1], v3_extra._HUMAN_CELLULAR_CLAIM_TOKENS))


def target_review(card, source_text=""):
    """Post-replay triage. No automatic decision or semantic interpretation of prose."""
    import unicodedata
    from hyparena.normalization.keys import key

    pop = card.pico.population
    values = {"population.label": pop.label, "population.condition": pop.condition,
              "claim_plain": card.claim_plain}
    hits = target_trace(card)
    flags = []
    for name, predicate in (("population", v3_extra.claim_is_human),
                            ("cellular", v3_extra.is_human_cellular_claim)):
        if predicate(card, source_text) != predicate(card, source_text, field_local=True):
            flags.append(name + "_disagreement")
    taxon = key("taxon", pop.taxon)
    legacy = (pop.taxon or "").lower()
    if ("9606" in legacy or "homo sapiens" in legacy) and taxon.value != "NCBITaxon:9606":
        flags.append("unconfirmed_taxon_substring")

    def continues_word(c):
        return c.isalnum() or c == "_" or unicodedata.category(c).startswith("M")

    for group, result in hits.items():
        for hit in result["local"]:
            field, start, end = hit["parts"][0]
            raw = values[field]
            if ((start and continues_word(raw[start - 1]))
                    or (end < len(raw) and continues_word(raw[end]))):
                flags.append(group + "_inside_word")
                break
    if hits["population"]["local"] or hits["cellular"]["local"]:
        flags.append("text_polarity_unverified")
    return dict(flags=flags, release_eligible=False)
