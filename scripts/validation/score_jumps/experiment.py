"""Draft probe: alternatives, feasibility, adequacy and novelty (invented card)."""
from common import *
P=lambda **k:[R("+",300,**k)]
c1=lambda:[V("c1",P())]
print("== unknown counted as match in gate")
for q in ({},{"population":"unknown"},{"species":"unknown","population":"unknown"},{"intervention_match":"unknown"}):
    show(str(q),ev(o,[V("c1",(),[R("-",200,qm=q)])]))
r=R("-",200); r=r.model_copy(update={"qualifiers_match":{}}); show("no marks",ev(o,[V("c1",(),[r])]))
print("== alternatives")
def A(id,obj,pos="eliminated",neg="unchanged"): return ProposedAlternative(id=id,subject=Entity(label="invented "+obj),relation="other",object=Entity(label=obj),on_positive=pos,on_negative=neg)
names=["better sleep","higher appetite","lower pain"]
for k in range(4): show(f"{k} closed alts, no records",ev(card(alts=[A(f"a{i}",names[i]) for i in range(k)]),c1()))
al=[A(f"a{i}",names[i]) for i in range(3)]
for lab,rec in (("cells small N=20 within",R("+",20,design="cells",study_type="other",effect_class="small",comparison="within_group")),
                ("obs N=30 small",R("+",30,design="observational",study_type="observational",effect_class="small")),
                ("rct N=300",R("+",300))):
    show("3 alts, a0 "+lab,ev(card(alts=al),c1(),{"a0":V("a0",[rec])}))
show("3 alts, a0..a1 rct300",ev(card(alts=al),c1(),{"a0":V("a0",P()),"a1":V("a1",P())}))
al2=[A("a0",names[0],pos="weakened"),A("a1",names[1]),A("a2",names[2])]
show("same, a0 weakened",ev(card(alts=al2),c1(),{"a0":V("a0",P()),"a1":V("a1",P())}))
al3=[A("a0",names[0],pos="unchanged"),A("a1",names[1]),A("a2",names[2])]
show("same, a0 unchanged",ev(card(alts=al3),c1(),{"a0":V("a0",P()),"a1":V("a1",P())}))
print("== feasibility readiness / unknowns")
for rd in (None,0.0,.25,.5,1.0):
    v3_extra.readiness_assessment=lambda *a,rd=rd,**k:(rd,"invented"); show(f"readiness {rd}",ev(o,c1()))
v3_extra.readiness_assessment=lambda *a,**k:(1.0,"invented")
for dc in ("weeks","months","years","decades","unknown"):
    try: show(f"duration {dc}",ev(card(duration_class=dc),c1()))
    except Exception as e: print(dc,type(e).__name__)
print("== adequacy N per arm")
for n in (70,72,74,76,78,200):
    r=ev(card(n_planned=n,span="Randomized double-blind placebo-controlled RCT measuring grip score at 12 weeks."),c1()); show(f"n_planned {n}",r); print("   ",r.precision_diagnostic["d_min_80power"],r.precision_diagnostic["precision_class"],r.adequacy_reasons)
r=ev(card(n_planned=None,span="Randomized double-blind placebo-controlled RCT measuring grip score at 12 weeks."),c1()); show("n unknown",r)
for t in ("direct","prerequisite","unclear",None): show(f"tested_scope {t}",ev(card(tested_scope=t),c1()))
for s in ("human","mouse","unknown"): show(f"system {s}",ev(card(system=s),c1()))
print("== novelty")
from hyparena.novelty.novelty_v52 import project_v52 as pj
for x in (4,5): print("n_xy_rct",x,pj("human_in_vivo","human_in_vivo","same_condition","exact_or_partial","early_same_level",n_xy_rct=x)["novelty_score"])
for x in (99,100): print("n_xy",x,"rct2",pj("human_in_vivo","human_in_vivo","same_condition","exact_or_partial","early_same_level",n_xy_rct=2,n_xy=x)["novelty_score"])
for x in (29,30): print("animal n_xy",x,pj("animal_in_vivo","animal_in_vivo","same_condition","exact_or_partial","early_same_level",n_xy=x)["novelty_score"])
print("far precedent",pj("human_in_vivo","cells_or_ex_vivo","healthy_or_unrelated","same_class","lower_level_only")["novelty_score"],"none",pj("human_in_vivo","none","none","none","none")["novelty_score"])
print("biblio 0/1 in gap1",*[pj("human_in_vivo","human_in_vivo","same_condition","exact_or_partial","early_same_level",biblio_novelty=b)["novelty_score"] for b in (0,1)])
