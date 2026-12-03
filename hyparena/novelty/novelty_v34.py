"""Novelty, leverage and the drift flag of method v3.4 (specs/scoring/v34-frontier-2026-11-07.yaml), computed by code from the saved
records, no model calls.

- N (ordinal, low to high): new_context < translation < analog < new_mechanism < new_combination < new_link, the distance
  of the hypothesis to what was already asked before its date (records on either side count: a question already asked is
  not new); new_mechanism (v3.9, user decision 2026-11-11): the effect on the outcome was already studied, but the chain
  has a new link between supported neighbours, new by a PubMed count on its own subject and object (`absence`);
- link_levels: the same ladder per link from its own records;
- literature_density: log10(1 + PubMed records on the intervention AND the outcome before the date), a candidate;
- leverage: how much support_share would rise if the bottleneck slot reached S = 5/6, times the mean support of the other
  slots (a chain of guesses has none); W_potential: the scope then;
- drift(parent, child): the evolution flag "moved towards the known" (shown, never excluding).
"""
from __future__ import annotations

import math
from typing import Optional

from hyparena.scoring import rules_v3 as r3
from hyparena.scoring import rules_v32 as r32
from hyparena.card.models import Claim, ClaimVerification, EvidenceRecord, HypothesisCard

LEVELS = ("new_context", "translation", "analog", "new_mechanism", "new_combination", "new_link")
ABSENCE_THRESHOLD = 5          # the same as evolution_rules.ABSENCE_THRESHOLD (rule 6 of manual section 11)
LINK_LEVELS = ("new_context", "translation", "analog", "new_link")
S_TARGET = 5 / 6
A_TARGET = 2 * (S_TARGET - 0.5)
# Candidate rules (specs/novelty/novelty-high-levels-2026-11-15.yaml, rules_2026_11_16), off by default:
# REGIME: when the claim's subject names a regime (brief, pulsatile, timed ...), a record is the same question on the outcome
#   only when its quote names a regime too;
# MAIN_FACTOR (the method since 2026-11-16): when the subject of every outcome claim of the card is a later step of the chain
#   (the object of an earlier step, and no word of the main factor: "SARM1 - destroys - axons" after "NMNAT2 loss - activates
#   - SARM1"), those claims are steps for N, not its outcome: N measures the main factor's effect, not a known end of the chain.
# REGIME stays off: it follows words of the claim ("brief", "timed"), which a writer can add to look new.
REGIME, MAIN_FACTOR = False, True
_REGIME = (r"\b(brief|transient|transiently|short[- ]term|pulse[ds]?|pulsatile|intermittent(ly)?|cyclic(al)?|cycling|periodic|"
           r"timed|timing|reversibl[ey]|fractionated|alternating|interval|pre-?injury|post-?exercise|window|on[- ]off|"
           r"once[- ]weekly|weekly|every other|chrono\w*)\b")


def _regime_named(text: str) -> bool:
    import re
    return bool(re.search(_REGIME, text or "", re.I))


def _main_factor_words(card: HypothesisCard) -> set[str]:
    import re
    labels = [i.label for i in card.pico.intervention] or [c.subject.label for c in r3.chain(card)[:1]]
    mf = getattr(card, "main_factor", None)
    if mf is not None and getattr(mf, "label", None):
        labels.append(mf.label)
    return {w for x in labels for w in re.findall(r"[a-z0-9]{4,}", (x or "").lower())}


def _words(s: str) -> set[str]:
    import re
    return set(re.findall(r"[a-z0-9]{4,}", (s or "").lower()))


def _is_main_factor(card: HypothesisCard, claim: Claim) -> bool:
    """False only when the claim's subject is demonstrably a later step: it shares a word with the object of an earlier step
    of the chain and none with the main factor (a renamed main factor is never moved: that would make the hypothesis newer).
    In Method v4, an explicit `novel_contribution` outcome claim is never demoted out of `out` simply because its subject
    names the biological lever while `pico.intervention` names the experimental apparatus."""
    roles = set(getattr(claim, "chain_roles", None) or [])
    if getattr(claim, "chain_role", None):
        roles.add(claim.chain_role)
    if "novel_contribution" in roles:
        return True
    words = _words(claim.subject.label)
    steps = set().union(*[_words(c.object.label) for c in r3.chain(card) if c.id != claim.id and c.link != "outcome"] or [set()])
    return not (words and words & steps and not words & _main_factor_words(card))


def evaluate(card: HypothesisCard, cvs: list[ClaimVerification], alts: Optional[dict] = None) -> r32.V32Result:
    return r32.evaluate(card, cvs, alts or {}, v34=True)


def _same_species(rec: EvidenceRecord, claim: Claim) -> bool:
    if rec.qualifiers_match.get("species") == "no":
        return False
    if r3.human_claim(claim):
        return r3.record_design(rec) not in ("cells", "animal")
    return r3.record_design(rec) != "cells"


def record_level(rec: EvidenceRecord, claim: Claim) -> Optional[str]:
    """The ladder level one usable record gives its claim, or None when it does not count."""
    rel = getattr(rec, "relation_to_claim", None)
    if rel in ("irrelevant", "insufficient"):
        return None
    if rel == "related" and claim.link != "outcome" and claim.role != "outcome":
        return None
    if r32.record_weight(rec, claim, False, True) <= 0 and r32.record_weight(rec, claim, True, True) <= 0:
        return None
    im = rec.qualifiers_match.get("intervention_match", "exact")
    if im in ("class", "same_class", "related_compound"):
        return "analog"
    return "new_context" if _same_species(rec, claim) else "translation"


def link_basis(claim: Claim, cv: Optional[ClaimVerification]) -> tuple[str, Optional[EvidenceRecord]]:
    """The existing ladder level and one record that determines it."""
    recs = (cv.evidence + cv.counterevidence) if cv else []
    candidates = [(level, rec) for rec in recs if (level := record_level(rec, claim))]
    return min(candidates, key=lambda entry: LINK_LEVELS.index(entry[0]), default=("new_link", None))


def link_level(claim: Claim, cv: Optional[ClaimVerification]) -> str:
    return link_basis(claim, cv)[0]


def slots(card: HypothesisCard) -> tuple[list[list[str]], list[str]]:
    """(slots before the outcome, the outcome slot): a pathway cascade is one slot; parallel outcomes one slot (the primary)."""
    links = r3.chain(card)
    outs, primary = r3.outcome_group(card, links)
    pre, run = [], []
    for cl in links + [None]:
        if cl is not None and cl.link == "pathway" and cl not in outs:
            run.append(cl.id)
            continue
        if run:
            pre.append(run)
            run = []
        if cl is not None and cl not in outs:
            pre.append([cl.id])
    out = [primary.id] if primary is not None else [o.id for o in outs]
    return pre, out


def _slot_S(e: r32.V32Result, sl: list[str], is_out: bool) -> float:
    if is_out and len(sl) > 1:                     # as rules_v32: the mean over parallel outcomes with data (2026-11-11)
        known = [i for i in sl if e.links[i][3] + e.links[i][4] > 0] or sl
        return sum(e.links[i][0] for i in known) / len(known)
    return max(e.links[i][0] for i in sl)


def _supported_link(e: r32.V32Result, i: str) -> bool:
    return i in e.links and e.links[i][3] > 0 and e.links[i][0] > 0.5


def mechanism_candidates(card: HypothesisCard, cvs: list[ClaimVerification], e: Optional[r32.V32Result] = None) -> list[Claim]:
    """Links before the outcome without any record whose two neighbours in the chain are supported (S > 1/2 with a record
    for): the links that can make a known effect a new mechanism, once a PubMed count shows them new."""
    e = e or evaluate(card, cvs)
    by = {c.id: c for c in cvs}
    links = r3.chain(card)
    outs = {c.id for c in r3.outcome_group(card, links)[0]}
    out = []
    for k, c in enumerate(links):
        if c.id in outs or k == 0 or k == len(links) - 1:
            continue
        if link_level(c, by.get(c.id)) != "new_link":
            continue
        if _supported_link(e, links[k - 1].id) and _supported_link(e, links[k + 1].id):
            out.append(c)
    return out


def mechanism_absence(card: HypothesisCard, cvs: list[ClaimVerification], as_of: str, get=None,
                      e: Optional[r32.V32Result] = None) -> dict[str, Optional[int]]:
    """PubMed records before T on each candidate link's own subject AND object (rule 6; network, free; `get` for tests)."""
    from hyparena.evolution.evolution_rules import pubmed_pair_count
    return {c.id: pubmed_pair_count(c.subject.label, c.object.label, as_of, get) for c in mechanism_candidates(card, cvs, e)}


def new_mechanism_links(card: HypothesisCard, cvs: list[ClaimVerification], absence: Optional[dict],
                        e: Optional[r32.V32Result] = None) -> list[str]:
    """Candidate links counted new: fewer than ABSENCE_THRESHOLD records before T. No count, no new mechanism."""
    if not absence:
        return []
    return [c.id for c in mechanism_candidates(card, cvs, e)
            if absence.get(c.id) is not None and absence[c.id] < ABSENCE_THRESHOLD]


def _has_supported_background_v4(card: HypothesisCard, by: dict[str, ClaimVerification]) -> bool:
    """In Method v4, pure `background` claims have `link=None` (`part='premise'`) so they do not inflate M2.
    When all active chain links are `searched_empty` (`F=0, A=0`), a verified supporting record on a `background`
    claim still anchors the hypothesis to literature so N becomes `new_link` rather than `None` ('unknown').
    """
    active_ids = {c.id for c in r3.chain(card)}
    for cl in card.claims:
        if cl.id in active_ids:
            continue
        roles = set(getattr(cl, "chain_roles", None) or [])
        if getattr(cl, "chain_role", None):
            roles.add(cl.chain_role)
        if "background" not in roles:
            continue
        cv = by.get(cl.id)
        if not cv:
            continue
        probe = cl.model_copy(update={"link": cl.link or "pathway", "role": "mechanism"})
        f_w = sum(r32.record_weight(r, probe, False, True) for r in cv.evidence)
        a_w = sum(r32.record_weight(r, probe, True, True) for r in cv.counterevidence)
        if f_w > 0 and f_w > a_w:
            return True
    return False


def novelty(card: HypothesisCard, cvs: list[ClaimVerification], e: Optional[r32.V32Result] = None,
            absence: Optional[dict] = None, paper_outcomes: Optional[list[dict]] = None) -> Optional[str]:
    """N. `absence` = {link id: PubMed count on its subject and object before T} (mechanism_absence); without it the level
    new_mechanism is never given (novelty by absence is counted by code or not at all).
    `paper_outcomes` (v3.13): verified functional outcomes retained from earlier-link abstracts when the outcome slot is empty."""
    e = e or evaluate(card, cvs)
    by = {c.id: c for c in cvs}
    claims = {c.id: c for c in r3.chain(card)}
    pre, out = slots(card)
    if MAIN_FACTOR:
        moved = [i for i in out if not _is_main_factor(card, claims[i])]
        if moved and len(moved) == len(out):              # every outcome claim is a later step: the chain has no tested outcome
            pre, out = pre + [[i] for i in moved], []
    def same_question(r, i):
        return not (REGIME and _regime_named(claims[i].subject.label) and not _regime_named(r.quote))
    lv = [x for i in out for r in ((by[i].evidence + by[i].counterevidence) if i in by else [])
          if same_question(r, i) and (x := record_level(r, claims[i]))]
    if lv:
        if new_mechanism_links(card, cvs, absence, e):
            return "new_mechanism"
        return min(lv, key=LINK_LEVELS.index)
    if not pre:
        if _has_supported_background_v4(card, by) and out:
            base_level = "new_link"
            if paper_outcomes:
                from hyparena.reading.paper_outcomes import novelty_from_outcomes
                return novelty_from_outcomes(base_level, paper_outcomes)[0]
            return base_level
        return None
    # Method v4.4: verified `related` support on upstream mechanism slots (`pre`) counts as known/adjacent
    # mechanism support rather than pretending the slot is empty (`new_link`): transferring or refining an
    # already-established mechanism into an untested aging outcome resolves to `new_combination`, whereas
    # `new_link` is reserved for a genuinely unsupported mechanism link (`0` records even including `related`).
    supported = [any(e.links[i][3] > 0 for i in sl) and _slot_S(e, sl, False) > 0.5 for sl in pre]
    empty = [all(e.links[i][3] + e.links[i][4] == 0 for i in sl) for sl in pre]
    refuted_any = any(any(e.links[i][4] > e.links[i][3] for i in sl) for sl in pre)
    base_level: Optional[str] = None
    if all(supported):
        base_level = "new_combination"
    elif any(supported) and any(empty):
        base_level = "new_link"
    elif any(empty) and not refuted_any and _has_supported_background_v4(card, by):
        base_level = "new_link"
    if base_level and paper_outcomes:
        from hyparena.reading.paper_outcomes import novelty_from_outcomes
        level, _ = novelty_from_outcomes(base_level, paper_outcomes)
        return level
    return base_level


def novelty_source(card: HypothesisCard, cvs: list[ClaimVerification],
                   paper_outcomes: Optional[list[dict]] = None) -> Optional[str]:
    """The record (PMID) that sets N on the outcome link: the closest record by the ladder, else None
    (or the verified earlier-link paper_outcomes PMID when paper_outcomes demoted an empty outcome slot)."""
    by = {c.id: c for c in cvs}
    claims = {c.id: c for c in r3.chain(card)}
    pre, out = slots(card)
    best = None
    for i in out:
        for r in ((by[i].evidence + by[i].counterevidence) if i in by else []):
            lv = record_level(r, claims[i])
            if lv and (best is None or LINK_LEVELS.index(lv) < LINK_LEVELS.index(best[0])):
                best = (lv, r.record_id.replace("PMID:", ""))
    if best:
        return best[1]
    if paper_outcomes:
        from hyparena.reading.paper_outcomes import novelty_from_outcomes
        _, pmid = novelty_from_outcomes("new_link", paper_outcomes)
        return pmid
    return None


def link_levels(card: HypothesisCard, cvs: list[ClaimVerification]) -> dict[str, str]:
    by = {c.id: c for c in cvs}
    return {c.id: link_level(c, by.get(c.id)) for c in r3.chain(card)}


def leverage(card: HypothesisCard, cvs: list[ClaimVerification], e: Optional[r32.V32Result] = None) -> tuple[float, str, str]:
    """(leverage, W_potential, the bottleneck link ids joined by ','): (support_share if the weakest slot had S = 5/6, minus
    support_share now) x the mean support of the other slots; ties go to the slot nearer the outcome; 0 for a one-slot chain."""
    e = e or evaluate(card, cvs)
    pre, out = slots(card)
    all_slots = [(sl, False) for sl in pre] + ([(out, True)] if out else [])
    if not all_slots:
        return 0.0, e.scope, ""
    a = [max(0.0, 2 * (_slot_S(e, sl, o) - 0.5)) for sl, o in all_slots]
    k = min(range(len(a)), key=lambda j: (a[j], -j))
    rest = [x for j, x in enumerate(a) if j != k]
    # amendment 2026-11-07 (before any use, see the spec): the gain counts in proportion to how supported the rest of the chain
    # is, so a chain of guesses (or one link alone) has no leverage: only a supported chain held back by one link has
    gain = max(0.0, A_TARGET - a[k]) / len(all_slots) * (sum(rest) / len(rest) if rest else 0.0)
    sl = all_slots[k][0]
    return round(gain, 4), scope_with(card, cvs, set(sl)), ",".join(sl)


def scope_with(card: HypothesisCard, cvs: list[ClaimVerification], raised: set[str]) -> str:
    """The v3.1 scope rule with the links in `raised` taken as moderate."""
    base = r3.evaluate(card, cvs, None, variant=r32.VARIANT_BASE)
    links = r3.chain(card)
    level = {c.id: ("moderate" if c.id in raised and base.links.get(c.id) not in ("moderate", "strong") else base.links.get(c.id))
             for c in links}
    supported = [c for c in links if level[c.id] in ("weak", "moderate", "strong")]
    strong = [c for c in supported if level[c.id] in ("moderate", "strong")]
    if any(c.object.hallmark or c.subject.hallmark for c in strong):
        return "hallmark"
    if any(c.object.hallmark or c.subject.hallmark for c in supported):
        return "organ"
    if any(c.link in ("engagement", "pathway", "effect", "step") or c.role == "mechanism" for c in supported):
        return "organ"
    return "local"


def outcome_term(card: HypothesisCard) -> str:
    from hyparena.scoring import trend_genetics as tg
    for lab in (card.pico.outcome.metric, card.decisive_experiment.primary_outcome,
                card.outcome_claim.object.label if card.outcome_claim else ""):
        lab = tg.clean_label(lab or "")
        if lab and lab.lower() not in ("unknown", "human", "humans") and len(tg.words(lab)) <= 6:
            return lab
    return ""


def literature_density(card: HypothesisCard, as_of: str) -> Optional[float]:
    """log10(1 + PubMed records on the intervention AND the outcome, from 1900 to the date); None when a term is missing."""
    from hyparena.scoring import trend_genetics as tg
    ti, to = tg.terms(card), outcome_term(card)
    if not ti or not to:
        return None
    ws = tg.words(to)
    q_out = f'"{to}"[tiab]' if len(ws) <= 1 else "(" + " AND ".join(f"{w}[tiab]" for w in ws) + ")"
    end = tg._windows(as_of)[0][1]
    for q in ti:
        n = tg.pubmed_count(f"({q}) AND {q_out}", "1900-01-01", end)
        if n > 0 or q == ti[-1]:
            return round(math.log10(1 + n), 4)
    return None


def _texts(card: HypothesisCard) -> dict[str, str]:
    return {c.id: f"{c.link}: {c.subject.label} — {c.relation} — {c.object.label}" for c in r3.chain(card)}


def known_share(card: HypothesisCard, cvs: list[ClaimVerification], e: Optional[r32.V32Result] = None) -> float:
    """Share of the chain's slots with a usable record for before the date: how much of the hypothesis is built from known
    parts. Shown next to the drift flag (a child can keep its novelty level and still be assembled from known pieces)."""
    e = e or evaluate(card, cvs)
    pre, out = slots(card)
    sl = pre + ([out] if out else [])
    return round(sum(1 for x in sl if any(e.links[i][3] > 0 for i in x)) / len(sl), 3) if sl else 0.0


def drift(parent: tuple[HypothesisCard, list[ClaimVerification]], child: tuple[HypothesisCard, list[ClaimVerification]],
          absence: tuple[Optional[dict], Optional[dict]] = (None, None)) -> dict:
    """The evolution flag: N of the child below N of the parent (both known), a kept link at a lower level, or the parent's
    new link gone with no new link in the child. `absence` = the PubMed counts of parent and child (novelty)."""
    (pc, pcv), (cc, ccv) = parent, child
    np_, nc = novelty(pc, pcv, absence=absence[0]), novelty(cc, ccv, absence=absence[1])
    lp, lc = link_levels(pc, pcv), link_levels(cc, ccv)
    tp, tc = _texts(pc), _texts(cc)
    by_text_c = {v: k for k, v in tc.items()}
    reasons = []
    if np_ and nc and LEVELS.index(nc) < LEVELS.index(np_):
        reasons.append(f"N {np_} -> {nc}")
    for k, t in tp.items():
        if t in by_text_c and LINK_LEVELS.index(lc[by_text_c[t]]) < LINK_LEVELS.index(lp[k]):
            reasons.append(f"link «{t}» {lp[k]} -> {lc[by_text_c[t]]}")
    new_p = [k for k, v in lp.items() if v == "new_link"]
    if new_p and all(tp[k] not in by_text_c for k in new_p) and "new_link" not in lc.values():
        reasons.append("the parent's new link is gone and the child has none")
    return {"N": [np_, nc], "drift_to_known": bool(reasons), "reasons": reasons,
            "known_share": [known_share(pc, pcv), known_share(cc, ccv)]}
