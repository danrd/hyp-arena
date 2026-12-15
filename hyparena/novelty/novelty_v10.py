"""Novelty v10 (candidate, offline): reader answers of v9 with two axes decided by code where references allow.

1. Condition (`condition_relation`): for a source with structured conditions (`condition_mesh`: CT.gov condition
   MeSH terms; `healthy`: accepts healthy volunteers) code replaces the reader's `prior_condition_match`. The claim
   condition comes from the reader's `canonical_query.condition_term`, then the claim text.
2. Substance identity (`substance_identity`): claim agent = the substance named in the claim text when it names
   exactly one, else the reader's `canonical_query.intervention_term` (if the two resolve to different substances,
   code only flags it and keeps the reader's labels); source agent = candidate `agent`. Same substance -> `exact_or_partial`. The class relation stays with the reader; when code says
   "different substances" but the reader said exact, the label is kept and the conflict is flagged. Maturity groups
   use the identity key, so a code name and its INN form one group.

Whatever code cannot decide (unmapped condition, open convention, unresolved name, PubMed source without structured
conditions) keeps the reader's label; `audit` counts every such case by reason.
"""
from __future__ import annotations

from collections import Counter
from typing import Any, Optional

from hyparena.novelty import condition_relation as CR
from hyparena.novelty import substance_identity as SI
from hyparena.novelty.novelty_candidates import DEFAULT_MATURITY, DEFAULT_TIE_BREAK, agent_key, reduce_candidates

EXACT = "exact_or_partial"


def _source_id(c: dict[str, Any]) -> str:
    return str(c.get("pmid") or c.get("source_id") or "").strip()


def apply_code_axes(raw: dict[str, Any], papers: list[dict[str, Any]], *, claim_text: str = "",
                    conditions: bool = True, substances: bool = True, on_conflict: str = "keep",
                    vocab: Optional[CR.Vocab] = None, index: Optional[SI.Index] = None) -> tuple[dict[str, Any], dict]:
    """Return (raw with code-decided labels, audit).

    `on_conflict`: what to do when the reader says exact but code resolves two different substances (or the claim
    text names another substance than the reader's term): "keep" (default) the reader's label, or "same_class"
    (sensitivity variant, not decided)."""
    raw = raw if isinstance(raw, dict) else {}
    by_id = {str(p.get("source_id") or p.get("pmid")): p for p in papers}
    cq = raw.get("canonical_query") if isinstance(raw.get("canonical_query"), dict) else {}
    claim_cond, general = CR.claim_descriptor(cq.get("condition_term") or "", claim_text, vocab)
    claim_agent, agent_status = SI.claim_agent(cq.get("intervention_term") or "", claim_text, index)
    audit: dict[str, Any] = {"claim_condition": claim_cond, "general_process": general,
                             "claim_agent": claim_agent, "claim_agent_status": agent_status,
                             "condition": Counter(), "substance": Counter(), "changes": []}
    out = []
    for c in raw.get("candidates") or []:
        if not isinstance(c, dict):
            out.append(c)
            continue
        c = dict(c)
        sid = _source_id(c)
        p = by_id.get(sid)
        if conditions:
            if p is None:
                audit["condition"]["unknown_source"] += 1
            elif "condition_mesh" not in p:
                audit["condition"]["no_structured_condition"] += 1
            else:
                lab, why = CR.relation(claim_cond, p.get("condition_mesh") or [], bool(p.get("healthy")),
                                       general_process=general and not claim_cond, vocab=vocab,
                                       condition_texts=p.get("conditions"), title=p.get("title") or "")
                if lab in CR.RANK:
                    old = c.get("prior_condition_match")
                    audit["condition"]["decided_same_as_reader" if old == lab else "decided_changed"] += 1
                    if old != lab:
                        audit["changes"].append({"source": sid, "axis": "condition", "reader": old, "code": lab, "why": why})
                    c["prior_condition_match"] = lab
                    c["condition_by"] = "code"
                else:
                    key = "open_convention" if lab == CR.OPEN else ("claim_not_mapped" if why.startswith("claim")
                                                                 else "source_not_mapped" if why.startswith("source")
                                                                 else "not_decided")
                    audit["condition"][key] += 1
                    c["condition_by"] = f"reader ({why})"
        if substances:
            if not c.get("agent") or not claim_agent:
                audit["substance"]["no_agent_named"] += 1
            elif agent_status == "conflict":
                audit["substance"]["claim_agent_conflict"] += 1
                c["factor_by"] = "reader (claim text names another substance than the reader's term)"
                if on_conflict == "same_class" and c.get("prior_factor_match") == EXACT \
                        and SI.relation(claim_agent, c["agent"], index)[0] == SI.DIFFERENT:
                    c["prior_factor_match"], c["factor_by"] = "same_class", "code (conflict -> same_class)"
            else:
                rel, why = SI.relation(claim_agent, c["agent"], index)
                old = c.get("prior_factor_match")
                if rel == SI.SAME:
                    audit["substance"]["same_confirmed" if old == EXACT else "same_changed"] += 1
                    if old != EXACT:
                        audit["changes"].append({"source": sid, "axis": "substance", "reader": old, "code": EXACT, "why": why})
                    c["prior_factor_match"] = EXACT
                    c["factor_by"] = "code (identity)"
                elif rel == SI.DIFFERENT:
                    audit["substance"]["different_conflict_kept" if old == EXACT else "different_confirmed"] += 1
                    c["factor_by"] = "reader (class)" if old != EXACT else "reader (conflict: code says different)"
                    if old == EXACT and on_conflict == "same_class":
                        c["prior_factor_match"], c["factor_by"] = "same_class", "code (conflict -> same_class)"
                else:
                    audit["substance"]["open_convention" if rel == SI.OPEN else "unresolved"] += 1
                    c["factor_by"] = f"reader ({why})"
        out.append(c)
    return {**raw, "candidates": out}, audit


def reduce_v10(raw: dict[str, Any], *, papers: list[dict[str, Any]], claim_text: str = "",
               conditions: bool = True, substances: bool = True, tie_break: str = DEFAULT_TIE_BREAK,
               maturity: str = DEFAULT_MATURITY) -> dict[str, Any]:
    """`reduce_candidates` over the code-decided labels; maturity groups by substance identity when enabled."""
    fixed, audit = apply_code_axes(raw, papers, claim_text=claim_text, conditions=conditions, substances=substances)
    key_fn = SI.identity_key if substances else agent_key
    red = reduce_candidates(fixed, papers=papers, tie_break=tie_break, maturity=maturity, key_fn=key_fn)
    red["code_axes"] = {"conditions": conditions, "substances": substances,
                        "condition": dict(audit["condition"]), "substance": dict(audit["substance"]),
                        "changes": audit["changes"], "claim_condition": audit["claim_condition"]}
    return red
