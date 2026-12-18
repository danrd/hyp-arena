"""Read-only scope gate for adequacy diagnostics. The returned report is not a ranking input."""
from copy import deepcopy
from dataclasses import asdict

from hyparena.normalization import target_scope as scope
from hyparena.reading import implementation as impl_mod
from hyparena.scoring import rules_v5, v3_extra


def audit_cell_adequacy(card, ver_claims, alt_verifications=None, *, reviews=(), source=None, **options):
    """Keep the original score and report a nullable projection on the same snapshot."""
    human = scope.human_target(card)
    reviews = tuple(reviews)
    cellular = scope.cellular_target(card, reviews)
    source_trace = {}
    if source is not None:
        from hyparena.normalization.target_statement import audit
        declared, trace = audit(card, source)
        source_trace["source"] = trace
        if not reviews or declared.state == "unknown":
            cellular = declared
        elif cellular.state != "unknown" and declared.state != cellular.state:
            cellular = scope.Decision("unknown", "review_source_conflict")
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

    if source is not None:
        source_trace["isolated"] = None
        if (result.gate == "pass" and experiment.system == "cells" and experiment.tested_scope == "direct"
                and human.state == "confirmed" and cellular.state in {"confirmed", "contradicted"}):
            text = options.get("experiment_text") or experiment.span or ""
            impl = impl_mod.apply_pilot_placeholder_guard(deepcopy(options.get("implementation")), text)
            args = (card, result.precision_diagnostic, result.operational_feasibility, impl, result.checklist)
            legacy = v3_extra.claim_is_human_organismal(card, text)
            check = rules_v5._adequacy_for_target(*args, is_hum_org=legacy)
            if check != (result.adequacy, result.adequacy_reasons):
                raise ValueError("could not reproduce original grade with frozen inputs")
            organismal = cellular.state == "contradicted"
            grade, why = rules_v5._adequacy_for_target(*args, is_hum_org=organismal)
            source_trace["isolated"] = dict(original_organismal=legacy, source_organismal=organismal,
                                            adequacy=grade, reasons=why)

    # A missing projection never overrides a veto. Retain all original reasons separately.
    return dict(version=scope.VERSION, fingerprint=scope.fingerprint(card),
                human=asdict(human), cellular=asdict(cellular),
                gate=result.gate, gate_reason=result.gate_reason,
                original=result.adequacy, original_reasons=result.adequacy_reasons,
                projected=None if reasons else result.adequacy, reasons=reasons,
                release_eligible=False, **source_trace)
