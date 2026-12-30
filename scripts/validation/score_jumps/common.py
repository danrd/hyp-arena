"""Draft probe on an invented card: shared helpers. Calls the current scorer, changes nothing, needs no data, key or network."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from hyparena.card.models import *
from hyparena.scoring import rules_v5 as v5, rules_v32 as r32, rules_v3 as r3, v3_extra, aspid_v3
def C(id, role, link, **k):
    d=dict(id=id,subject=Entity(label="compound Q"),relation=k.pop("relation","improves_healthspan_in"),object=Entity(label=k.pop("obj","grip score")),
      qualifiers={"species":"human"},role=role,link=link,part="chain",source_span="compound Q")
    d.update(k); return Claim(**d)
def card(claims=None, alts=(), **exp):
    e=dict(system="human",endpoint="healthspan",design="rct",control="placebo",duration_class="months",duration="12 weeks",n_planned=120,
      primary_outcome="grip score",primary_outcomes=["grip score at 12 weeks"],blinding="double_blind",randomization="randomized",tested_scope="direct",
      precision_status="stated_for_contrast",precision_basis="n=120, 80% power",span="Randomized double-blind placebo-controlled RCT (n=120) measuring grip score at 12 weeks.")
    e.update(exp)
    claims=claims or [C("c1","outcome","outcome",primary=True,chain_role="outcome",chain_roles=["outcome"])]
    return HypothesisCard(id="X",raw_id="X",hypothesis_type="interventional",claim_plain="Compound Q improves grip score in older adults.",
      pico=Pico(population=Population(taxon="NCBITaxon:9606",label="older adults",span="older adults"),
        intervention=[Intervention(type="compound",label="compound Q",route="oral",span="compound Q")],
        outcome=Outcome(endpoint="healthspan",metric="grip score",direction="increase",span="grip score")),
      claims=claims,proposed_alternatives=list(alts),decisive_experiment=DecisiveExperiment(**e))
_i=[0]
def R(sign, n=200, **k):
    _i[0]+=1; p=sign=="+"
    qm={"species":"yes","population":"yes","intervention_match":"exact"}|k.pop("qm",{})
    d=dict(record_id=f"PMID:99{_i[0]:06d}",source="PubMed",species="human",design="rct",study_type="rct",comparison="between_groups",n_total=n,
      quote="Compound Q was compared with placebo for grip score (invented).",quote_role="finding",effect="increase" if p else "no_effect",
      effect_class="medium" if p else "none",relation_to_claim="direct_support" if p else "direct_contradiction",
      actual_contrast="compound Q versus placebo",actual_outcome="grip score",outcome_match="same",qualifiers_match=qm)
    d.update(k); return EvidenceRecord(**d)
def V(id, plus=(), minus=()): return ClaimVerification(id=id,evidence=list(plus),counterevidence=list(minus))
def ev(cd, vs, av=None, impl=None): return v5.evaluate(cd, vs, av or {}, implementation=impl)
import hyparena.tools.compounds as comp
def show(name, r): print(f"{name:58s} gate={r.gate:8s}{r.gate_reason:18s} cs={r.chain_state:+.4f} cov={r.coverage} scope={r.scope} I={r.I} adq={r.adequacy} feas={r.feasibility}")
import socket
def no(*a,**k): raise OSError("offline")
socket.socket.connect=no
v3_extra.readiness_assessment_real=v3_extra.readiness_assessment
v3_extra.readiness_assessment=lambda *a,**k:(1.0,"invented")
o=card()
