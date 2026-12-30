"""Draft probe: record weights, chain slots and scope (invented card)."""
from common import *
P=lambda **k:[R("+",300,**k)]
print("== effect d")
for d in (.34,.349,.35,.36,.8): show(f"SMD {d}",ev(o,[V("c1",[R("+",300,effect_reported=f"SMD {d}",effect_class="unclear")])]))
for x in ("1.32","1.33","1.34"): show(f"RR {x}",ev(o,[V("c1",[R("+",300,effect_reported=f"RR {x}",effect_class="unclear")])]))
for c in ("none","unclear","small","medium","large"): show(f"class {c}",ev(o,[V("c1",P(effect_class=c))]))
print("== rob");
for w in (None,"low","some_concerns","high"): show(f"rob {w}",ev(o,[V("c1",P(worst_domain_risk=w))]))
print("== certainty")
for c in ("","high","moderate","low","very_low"): show(f"meta cert {c!r}",ev(o,[V("c1",P(design="meta_analysis",study_type="meta_analysis",certainty=c))]))
print("== context")
for q in ({}, {"intervention_match":"class"},{"population":"no"},{"population":"unknown"},{"intervention_match":"unknown"},{"population":"no","intervention_match":"class"}):
    r=R("+",300,qm=q); print(q,r3.context_level(r)); show("ctx",ev(o,[V("c1",[r])]))
print("== design")
for d in ("rct","meta_analysis","non_randomised","observational","review","animal","cells","other","unknown"): show(d,ev(o,[V("c1",P(design=d,study_type="other"))]))
print("== precision plus N")
for n in (None,1,2,4,5,30,100,299,300,301,3000):
    r=R("+",300); r=r.model_copy(update={"n_total":n}); show(f"plus N={n}",ev(o,[V("c1",[r])]))
for n in (None,10,39,40,41):
    r=R("-",50); r=r.model_copy(update={"n_total":n}); show(f"null N={n}",ev(o,[V("c1",(),[r])]))
print("== slots")
def two(req=False,**k):
    return card([C("m1","mechanism","pathway",chain_role="mechanism",chain_roles=["mechanism"],obj="muscle protein",relation="other",required_for_balance=req),
                 C("m2","mechanism","pathway",chain_role="mechanism",chain_roles=["mechanism"],obj="muscle mass",relation="other"),
                 C("c1","outcome","outcome",primary=True,chain_role="outcome",chain_roles=["outcome"])])
weak=lambda: R("+",20,design="cells",study_type="other",effect_class="small",comparison="within_group")
strong=lambda: R("+",300,design="animal",study_type="primary_experiment",species="human")
for req in (False,True):
    show(f"req={req} outcome only",ev(two(req),[V("c1",P())]))
    show(f"req={req} + weak plus m1",ev(two(req),[V("m1",[weak()]),V("c1",P())]))
    show(f"req={req} + strong m1",ev(two(req),[V("m1",[strong()]),V("c1",P())]))
    show(f"req={req} + strong m1 + weak m2",ev(two(req),[V("m1",[strong()]),V("m2",[weak()]),V("c1",P())]))
    show(f"req={req} + strong m1 + strong m2",ev(two(req),[V("m1",[strong()]),V("m2",[strong()]),V("c1",P())]))
print("== scope hallmark")
def H():
    cd=two();
    cl=C("m1","mechanism","pathway",chain_role="mechanism",chain_roles=["mechanism"],relation="other"); cl.object=Entity(label="senescence",hallmark=True) if isinstance(Entity.model_fields["hallmark"].annotation,type) and Entity.model_fields["hallmark"].annotation is bool else Entity(label="senescence",hallmark="cellular_senescence")
    cd.claims[0]=cl; return cd
print(Entity.model_fields["hallmark"])
for n in (20,29,30,99,100,299,300):
    show(f"hallmark link plus N={n}",ev(H(),[V("m1",[R("+",n,design="animal",study_type="primary_experiment",effect_class="large")]),V("c1",P())]))
show("hallmark none",ev(H(),[V("c1",P())]))
show("hallmark + minus eq",ev(H(),[V("m1",[R("+",300,design="animal",study_type="primary_experiment",effect_class="large")],[R("-",40,design="animal",study_type="primary_experiment")]),V("c1",P())]))
show("hallmark + small minus",ev(H(),[V("m1",[R("+",300,design="animal",study_type="primary_experiment",effect_class="large")],[R("-",20,design="cells",study_type="other",comparison="within_group")]),V("c1",P())]))
