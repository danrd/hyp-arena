"""Opt-in v6.2 P1a. Resolve attributed registry fields before any routing.

The two fields must refer to the study supplying the finding. Never mine a
quote for an ID. A grouping key is not proof of disjoint participants.
"""
from __future__ import annotations

from dataclasses import asdict

from hyparena.card.models import ClaimVerification, EvidenceRecord
from hyparena.normalization.keys import key

POLICY = "identity_only"
VERSION = "v6.2-p1a"


def resolve(record: EvidenceRecord) -> tuple[str | None, dict]:
    fields = {name: key("registry", getattr(record, name))
              for name in ("cohort_or_trial_id", "reports_trial")}
    ids = {k.value for k in fields.values() if k.value is not None}
    if len(ids) > 1:
        group, reason = None, "id_conflict"
    elif ids:
        group, reason = "registry:" + ids.pop(), "registry_match"
    else:
        # Keep the pre-existing non-registry fallback for this isolated change.
        # It is provisional, not a resolution of uncertain participant overlap.
        raw = (record.reports_trial.strip().lower() or record.cohort_or_trial_id.strip().lower()
               or record.lab_or_cohort or record.record_id)
        group, reason = "fallback:" + raw, "unresolved_registry"
    return group, {
        "record_id": record.record_id, "group_key": group, "reason": reason,
        "fields": {name: asdict(k) for name, k in fields.items()},
    }


def prepare(
    claims: list[ClaimVerification], alternatives: dict[str, ClaimVerification] | None,
) -> tuple[list[ClaimVerification], dict[str, ClaimVerification], list[dict]]:
    """Quarantine conflicts before review filtering, background gates and D6."""
    trace = []

    def annotate(cv: ClaimVerification, path: str) -> ClaimVerification:
        updates = {}
        for side in ("evidence", "counterevidence", "no_stance"):
            kept = []
            for index, record in enumerate(getattr(cv, side)):
                group, decision = resolve(record)
                trace.append(dict(decision, claim_id=cv.id, path=f"{path}.{side}[{index}]"))
                if group is not None:
                    prepared = record.model_copy()
                    prepared._study_key = group
                    kept.append(prepared)
            updates[side] = kept
        return cv.model_copy(update=updates)

    main = [annotate(cv, f"claims[{i}]") for i, cv in enumerate(claims)]
    alts = {name: annotate(cv, f"alternatives[{name}]") for name, cv in (alternatives or {}).items()}
    return main, alts, trace
