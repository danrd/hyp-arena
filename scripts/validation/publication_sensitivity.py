"""Offline v62a source sensitivity for a single already guarded snapshot.

This is a publication-level intervention. Never infer trial or observation
identity from a PMID. Run sequentially in a dedicated validation process.
Raw packets and per-source results belong in the private workspace.
"""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from decimal import Decimal
from unittest.mock import patch

from hyparena.alternatives.alternatives_v3 import publication_id
from hyparena.card.models import ClaimVerification, EvidenceRecord, HypothesisCard
from hyparena.novelty.novelty_v52 import _packet_from_live
from hyparena.scoring import rules_v5
from hyparena.tools import compounds

SIDES = ("evidence", "counterevidence", "no_stance")
SEARCH = ("original_search_state", "search_state", "n_found", "partial_errors")
METRICS = ("chain_state", "coverage", "I", "P", "V", "feasibility")


class UnresolvedSource(ValueError):
    """The available attribution cannot justify a complete source removal."""


@dataclass
class Snapshot:
    card: HypothesisCard
    claims: list[ClaimVerification]
    alternatives: dict[str, ClaimVerification] = field(default_factory=dict)
    search_log: dict | None = None
    implementation: dict | None = None
    experiment_text: str = ""
    posted_trials: list[dict] = field(default_factory=list)
    unposted_trials: list[dict] = field(default_factory=list)

    def verifications(self):
        for i, cv in enumerate(self.claims):
            yield f"claims[{i}]", cv
        for key in sorted(self.alternatives):
            yield f"alternatives[{key}]", self.alternatives[key]

    def publications(self) -> list[str]:
        ids = {publication_id(p) for alt in self.card.proposed_alternatives for p in alt.support_pmids}
        for _, cv in self.verifications():
            for side in SIDES:
                for record in getattr(cv, side):
                    ids.update(_references(record))
        return sorted(ids - {""})

    def without(self, pmid: str) -> tuple[Snapshot, list[str]]:
        """Drop all direct occurrences before grouping, routing, screening and packet construction."""
        target = publication_id(pmid)
        if not target:
            raise ValueError("Expected one complete PMID")
        result = deepcopy(self)
        paths = []
        # Iterate over original positions even if two roles share a Python object.
        for (prefix, source), (_, cv) in zip(self.verifications(), result.verifications(), strict=True):
            for side in SIDES:
                kept = []
                rows = getattr(source, side)
                for i, row in enumerate(rows):
                    if _belongs(row, target):
                        paths.append(f"{prefix}.{side}[{i}]")
                    else:
                        kept.append(row)
                if len(kept) != len(rows):
                    setattr(cv, side, deepcopy(kept))
        for i, alt in enumerate(result.card.proposed_alternatives):
            kept_pmids = []
            for j, p in enumerate(self.card.proposed_alternatives[i].support_pmids):
                if publication_id(p) == target:
                    paths.append(f"proposed_alternatives[{i}].support_pmids[{j}]")
                else:
                    kept_pmids.append(p)
            alt.support_pmids = kept_pmids
        return result, paths


def _references(row: EvidenceRecord) -> tuple[str, str]:
    return publication_id(row.record_id, source=row.source), publication_id(row.linked_pmid)


def _belongs(row: EvidenceRecord, target: str) -> bool:
    direct, linked = _references(row)
    if target in (direct, linked):
        if direct and linked and direct != linked:
            raise UnresolvedSource("conflicting_pmids")
        # A registry entry can contain its own observation. A link alone
        # does not say whether removing the article removes that result.
        if not direct and row.source.casefold() not in {"pubmed", "pmc", "drugage"}:
            raise UnresolvedSource("uncertain_link")
        return True
    if publication_id(row.primary_record) == target:
        raise UnresolvedSource("dependent_primary_record")
    return False


@dataclass
class Evaluation:
    score: dict
    packet: list[dict]

    def search(self):
        return {key: {k: row[k] for k in SEARCH} for key, row in self.score["chain_summary"]["by_claim"].items()}


def evaluate(snapshot: Snapshot) -> Evaluation:
    """Same offline controls as the guarded replay. No new or reused model verdict."""
    with patch.object(compounds, "lookup", return_value=None):
        score = rules_v5.evaluate(snapshot.card, snapshot.claims, snapshot.alternatives,
                                  implementation=snapshot.implementation, experiment_text=snapshot.experiment_text,
                                  search_log=snapshot.search_log, policy_id="v62a", as_of="").as_dict()
    packet = _packet_from_live(snapshot.claims, snapshot.alternatives, snapshot.posted_trials,
                               snapshot.unposted_trials, policy_id="v62a")
    return Evaluation(score, packet)


def _delta(left: dict, right: dict, key: str) -> dict:
    # Report differences at the precision actually returned by the scorer.
    delta = Decimal(str(right[key])) - Decimal(str(left[key]))
    return {"before": left[key], "after": right[key], "delta": float(delta)}


def _transition(before: float, after: float) -> str:
    if before == after:
        return "unchanged"
    if not before:
        return "from_zero"
    if not after:
        return "to_zero"
    return "sign_reversal" if (before < 0) != (after < 0) else "same_sign"


def withdraw(snapshot: Snapshot, pmid: str, original: Evaluation | None = None) -> tuple[Evaluation, dict]:
    """Always start a new scenario from the same raw snapshot, never a prepared score."""
    child, paths = snapshot.without(pmid)
    if original is None:
        original = evaluate(snapshot)
    target = publication_id(pmid)
    after = evaluate(child)
    if target in child.publications():
        raise AssertionError("Residual publication in source rows")
    if any(row["source_id"] == target for row in after.packet):
        # The older packet also treats foreign bare numeric record IDs as PMIDs.
        # Do not silently drop such a record or assert a successful removal.
        raise UnresolvedSource("packet_id_collision")
    if original.search() != after.search():
        raise AssertionError("Search history changed")
    old, new = original.score, after.score
    claims = {}
    for cid, left in old["chain_summary"]["by_claim"].items():
        right = new["chain_summary"]["by_claim"][cid]
        if left != right:
            claims[cid] = {k: _delta(left, right, k) for k in ("F", "A", "n_input", "n_applicable", "n_voting", "n_routed")}
            claims[cid]["balance_transition"] = _transition(left["F"] - left["A"], right["F"] - right["A"])
    return after, dict(
        trigger=f"PMID:{target}", reason="withdraw_publication" if paths else "absent",
        changed_paths=paths, claims=claims, metrics={k: _delta(old, new, k) for k in METRICS},
        gate_transition=[old["gate"], new["gate"]], gate_reasons=[old["gate_reason"], new["gate_reason"]],
        chain_transition=_transition(old["chain_state"], new["chain_state"]),
        I_basis=[old["trial_informativeness"]["i_basis"], new["trial_informativeness"]["i_basis"]],
        packet_changed=original.packet != after.packet,
        novelty_score=None, rank=None,
    )


def sensitivity(snapshot: Snapshot) -> dict:
    """One deletion per distinct publication. No deletion of a union of unknown participants."""
    original = evaluate(snapshot)
    scenarios, skipped = {}, {}
    for pmid in snapshot.publications():
        try:
            _, scenarios[pmid] = withdraw(snapshot, pmid, original)
        except UnresolvedSource as exc:
            skipped[pmid] = str(exc)
    maxima = {}
    for metric in METRICS:
        values = {p: abs(s["metrics"][metric]["delta"]) for p, s in scenarios.items()}
        peak = max(values.values(), default=None)
        maxima[metric] = dict(absolute_delta=peak, witnesses=[p for p, v in values.items() if v == peak])
    return dict(policy_id="v62a", unit="publication", n_checked=len(scenarios), skipped=skipped,
                scenarios=scenarios, maxima=maxima)
