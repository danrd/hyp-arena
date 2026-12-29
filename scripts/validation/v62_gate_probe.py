"""Exploratory synthetic probes for Method §3.1 F. No model calls or scorer changes.

Run with python -m scripts.validation.v62_gate_probe. The gate probes isolate
strong_refutation after admission of a null under the historical power policy.
M6 instead runs evaluate on an unprepared record. No candidate is executed.
"""
import json

from hyparena.card.models import ClaimVerification
from hyparena.scoring.rules_v3 import strong_refutation
from scripts.validation import evidence_grid
from scripts.validation.independence_grid import TRIAL, measure, pair


def run():
    claim = evidence_grid.make_base_card().claims[0]
    negative = dict(pair("null", 160, "copy")[0], relation_to_claim="direct_contradiction")
    positive = dict(pair("support", 160, "independent")[1][1], relation_to_claim="direct_support")
    unknown = dict(negative, comparison="unknown")
    gates = {}
    for name, minus, plus in [
        ("direct_minus", negative, None),
        ("direct_plus_blocks", negative, positive),
        ("related_plus", negative, dict(positive, relation_to_claim="related")),
        ("unknown", unknown, None),
        ("unknown_with_id", dict(unknown, reports_trial=TRIAL), None),
        ("missing_relation", dict(negative, relation_to_claim=None), None),
    ]:
        cv = ClaimVerification(id=claim.id, counterevidence=[minus], evidence=[plus] if plus else [])
        gates[name] = strong_refutation(cv, claim, "v3.1", min_null_power=0.5)

    mouse = dict(negative, design="animal", cohort_or_trial_id="", species="mouse",
                 quote=f"In mice, {evidence_grid.DRUG} had no effect on walking speed versus placebo (n=160).",
                 qualifiers_match=dict(intervention_match="exact", species_match="no", population_match="no"))
    m6 = {rel or "missing": measure("null", [dict(mouse, relation_to_claim=rel)])
          for rel in ("direct_contradiction", "related", None)}
    return {"strong_refutation": gates, "mouse_to_human": m6}


if __name__ == "__main__":
    print(json.dumps(run(), indent=2, sort_keys=True))
