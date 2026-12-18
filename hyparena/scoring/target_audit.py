"""Read-only scope gate for adequacy diagnostics. The returned report is not a ranking input."""
from copy import deepcopy
from dataclasses import asdict

from hyparena.normalization import target_scope as scope
from hyparena.scoring import rules_v5


def audit_cell_adequacy(card, ver_claims, alt_verifications=None, *, reviews=(), **options):
    """Keep the original score and report a nullable projection on the same snapshot."""
    human = scope.human_target(card)
    cellular = scope.cellular_target(card, reviews)
    result = rules_v5.evaluate(deepcopy(card), deepcopy(ver_claims),
                               deepcopy(alt_verifications), **deepcopy(options))
    experiment = card.decisive_experiment
    reasons = []
    if result.gate != "pass":
        reasons.append("filtered")
    if experiment.system != "cells":
        reasons.append("outside_cell_audit")
    if human.state == "unknown":
        reasons.append(human.reason)
    if cellular.state == "unknown":
        reasons.append(cellular.reason)
    if experiment.tested_scope != "direct":
        reasons.append("scope_not_direct")
    direct = result.adequacy in {"direct_partial", "direct_rigorous"}
    if direct and cellular.state == "contradicted":
        reasons.append("organismal_target_in_cell_system")
    if not direct and cellular.state == "confirmed":
        reasons.append("keep_existing_restriction")

    # A missing projection never overrides a veto. Retain all original reasons separately.
    return dict(version=scope.VERSION, fingerprint=scope.fingerprint(card),
                human=asdict(human), cellular=asdict(cellular),
                gate=result.gate, gate_reason=result.gate_reason,
                original=result.adequacy, original_reasons=result.adequacy_reasons,
                projected=None if reasons else result.adequacy, reasons=reasons,
                release_eligible=False)
