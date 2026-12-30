"""Draft probe: gates and pooling (invented card)."""
from common import *
print("== G1 null N")
for n in (40,80,95,96,97,98,150,200): show(f"null N={n}",ev(o,[V("c1",(),[R("-",n)])]))
print("== G1b with 3 indirect plus")
adj=lambda: [R("+",200,design="observational",study_type="observational",lab_or_cohort=f"L{i}") for i in range(3)]
for n in (96,97): show(f"3 obs plus + null N={n}",ev(o,[V("c1",adj(),[R("-",n)])]))
print("== pooled")
for a,b in ((48,48),(48,49)): show(f"nulls {a}+{b}",ev(o,[V("c1",(),[R("-",a,lab_or_cohort='A'),R("-",b,lab_or_cohort='B')])]))
print("== G2 bypass")
show("rct N=12 no_effect",ev(o,[V("c1",(),[R("-",12)])]))
show("rct N=12 decrease/small",ev(o,[V("c1",(),[R("-",12,effect="decrease",effect_class="small")])]))
show("meta N=30",ev(o,[V("c1",(),[R("-",30,design="meta_analysis",study_type="meta_analysis")])]))
print("== G3 plus blocks")
show("null 400",ev(o,[V("c1",(),[R("-",400)])]))
show("null 400 + direct plus N=6",ev(o,[V("c1",[R("+",6)],[R("-",400)])]))
show("null 400 + within plus N=300",ev(o,[V("c1",[R("+",300,comparison="within_group")],[R("-",400)])]))
print("== comparison")
for c in ("between_groups","unknown","within_group"): show("plus "+c,ev(o,[V("c1",[R("+",300,comparison=c)])]))
print("== meta drop")
M=R("+",2000,design="meta_analysis",study_type="meta_analysis")
show("meta + N2000",ev(o,[V("c1",[M])])); show("meta + rct+ N=10 small",ev(o,[V("c1",[M,R("+",10,effect_class="small")])]))
Mn=R("-",2000,design="meta_analysis",study_type="meta_analysis")
show("meta - N2000",ev(o,[V("c1",(),[Mn])])); show("meta- N2000 + rct- N=20",ev(o,[V("c1",(),[Mn,R("-",20)])]))
print("== background")
bg=lambda: card([C("c0","premise",None,part="premise",chain_role="background",chain_roles=["background"],required_for_balance=False,obj="muscle loss",relation="other"),
  C("c1","outcome","outcome",primary=True,chain_role="outcome",chain_roles=["outcome"])])
for d,t in (("rct","rct"),("observational","observational")):
  for n in (100,120,130,135,137,138,140,145,146,150,200,400):
    r=ev(bg(),[V("c0",(),[R("-",n,design=d,study_type=t)]),V("c1",[R("+",300)])]); print(d,n,r.gate,r.gate_reason,r.chain_state)
