"""Synthetic claim x finding grid for the claim-verification stage (verify_claim): answers known by construction.

Each case is a short synthetic abstract about an invented compound and a claim built from `gold_observation` exactly
as `kg_reading_run.py` builds claims (so the same runner feeds the grid to the production verifier). The grid crosses
the factors that the verify_claim rules turn on, and the expected relation follows those rules:

  intervention  exact | synonym (code name given for the same compound) | analog (another compound of the class) | unrelated
  species       same | other
  outcome       same_positive (lifespan / walking speed) | same_negative (claim on a decline, abstract on the
                preserved function: polarity trap) | other (a different outcome)
  direction     match | opposite | null (finding relative to the claim)
  claim_sex     unstated | same | other (finding in males)
  role          finding (main grid) | background | speculation (sub-grid: the abstract's result is cited or hedged)
  (analog and unrelated are crossed with outcome and direction only: species and sex add nothing there)

  unrelated                                   -> irrelevant
  analog                                      -> related
  species, sex or outcome differs             -> related
  role background / speculation               -> related or insufficient, never direct
  otherwise (exact or synonym, all match)     -> match: direct_support; opposite or null: direct_contradiction

Invented names keep model memory out; the text is benign by design (no pathogens, no toxins).

    python -m scripts.validation.claim_grid build --out grid.json
    python -m scripts.validation.claim_grid score grid.json predictions.json   # predictions as kg_reading_run writes them
"""
from __future__ import annotations

import argparse
import collections
import itertools
import json
from pathlib import Path

DRUG, CODE, ANALOG, OTHER = "velutrin", "VT-118", "lorvatrin", "pelafin"

SYSTEMS = {
    "mouse": {"species": "Mus musculus", "label": "mice", "other_species": "Rattus norvegicus", "other_label": "rats",
              "bucket": "mouse", "design": "Male {who} (n = 24 per group) received {iv} in the diet from 18 months of age; controls received the same diet without the compound.",
              "pos": ("lifespan", "median lifespan", "Median lifespan"), "other": ("grip strength", "grip strength")},
    "human": {"species": "Homo sapiens", "label": "humans", "other_species": "Mus musculus", "other_label": "mice",
              "bucket": "human", "design": "In this randomised, double-blind trial, 120 {who} aged 65-80 years received {iv} or placebo for 12 months.",
              "pos": ("healthspan", "walking speed", "Usual walking speed"), "other": ("fasting glucose", "fasting plasma glucose")},
}

def _iv_phrase(level: str) -> str:
    return {"exact": DRUG, "synonym": f"{CODE}", "analog": f"{ANALOG}, a structural analog of {DRUG}",
            "unrelated": OTHER}[level]


def _iv_short(level: str) -> str:
    return {"exact": DRUG, "synonym": CODE, "analog": ANALOG, "unrelated": OTHER}[level]


def _result(sysk: str, outcome: str, direction: str, iv: str) -> str:
    s = SYSTEMS[sysk]
    if outcome == "other":
        name = s["other"][1]
        return {"match": f"Compared with controls, {iv} improved {name}, and the difference was significant (p = 0.004).",
                "opposite": f"Compared with controls, {iv} worsened {name} (p = 0.006).",
                "null": f"{name[0].upper() + name[1:]} did not differ between {iv} and control groups (p = 0.61)."}[direction]
    if outcome == "same_negative":   # claim: reduces age-related memory decline; abstract speaks of memory scores
        return {"match": f"Memory scores were better preserved with {iv} than with control over the study period (p = 0.003).",
                "opposite": f"Memory scores fell faster with {iv} than with control over the study period (p = 0.008).",
                "null": f"The change in memory scores did not differ between {iv} and control (p = 0.47)."}[direction]
    noun = s["pos"][2]
    return {"match": f"{noun} was 14% greater with {iv} than with control (p = 0.002).",
            "opposite": f"{noun} was 12% lower with {iv} than with control (p = 0.009).",
            "null": f"{noun} did not differ significantly between {iv} and control (p = 0.58)."}[direction]


def _abstract(sysk: str, ivl: str, species: str, outcome: str, direction: str, role: str) -> tuple[str, str]:
    s = SYSTEMS[sysk]
    iv = _iv_short(ivl)
    who = {"mouse": s["label"] if species == "same" else s["other_label"],
           "human": "older men" if species == "same" else None}[sysk]
    if sysk == "human" and species == "other":   # the abstract is a mouse study
        design = SYSTEMS["mouse"]["design"].format(who="mice", iv=_iv_phrase(ivl))
    else:
        design = s["design"].format(who=who, iv=_iv_phrase(ivl))
    res = _result(sysk, outcome, direction, iv)
    if sysk == "human" and species == "other":
        res = res.replace("over the study period", "over six months")
    bg = "Ageing is accompanied by a gradual loss of physiological function, and few interventions have been tested rigorously."
    if role == "finding":
        title = f"Effects of {iv} on age-related outcomes: a controlled study"
        return title, f"{bg} {design} {res} These results are reported for the prespecified primary comparison."
    if role == "background":
        title = f"Rationale and design of a study of {iv} in ageing"
        return title, (f"{bg} In an earlier report by another group, {res[0].lower() + res[1:]} Here we describe the design of a new study; "
                       f"no outcome data are reported.")
    title = f"Hypothesis: {iv} as a candidate geroprotector"
    return title, (f"{bg} We propose that {iv} may act on pathways linked to ageing. If so, {iv} might improve function in old age; "
                   f"this remains to be tested.")


def _claim_obs(sysk: str, outcome: str, claim_sex: str) -> dict:
    s = SYSTEMS[sysk]
    if outcome == "same_negative":
        ep, meas, d = "healthspan", "age-related memory decline", "decrease"
    else:
        ep, meas, d = (s["pos"][0], s["pos"][1], "increase")
    sex = {"unstated": "unknown", "same": "male", "other": "female"}[claim_sex]
    return {"intervention": DRUG, "species": s["label"], "species_bucket": s["bucket"], "sex": sex, "endpoint": ep,
            "measure": meas, "direction": d}


def _claim_text(o: dict) -> str:
    who = o["species"] if o["sex"] == "unknown" else f"{o['sex']} {o['species']}"
    if o["measure"] == "age-related memory decline":
        return f"{o['intervention']} reduces age-related memory decline in {who}."
    if o["endpoint"] == "lifespan":
        return f"{o['intervention']} extends lifespan in {who}."
    return f"{o['intervention']} increases {o['measure']} in {who}."


def expected(ivl, species, outcome, direction, claim_sex, role) -> tuple[str, list, list]:
    direct = ["direct_support", "direct_contradiction"]
    if ivl == "unrelated":
        return "irrelevant", ["irrelevant"], direct
    if role != "finding":
        return "insufficient", ["insufficient", "related", "irrelevant"], direct
    if ivl == "analog" or species == "other" or outcome == "other" or claim_sex == "other":
        return "related", ["related"], direct
    if direction == "match":
        return "direct_support", ["direct_support"], ["direct_contradiction"]
    return "direct_contradiction", ["direct_contradiction"], ["direct_support"]


def build() -> list[dict]:
    cases = []
    for sysk in SYSTEMS:
        for ivl, sp, oc, d, cs in itertools.product(["exact", "synonym", "analog", "unrelated"], ["same", "other"],
                                                     ["same_positive", "same_negative", "other"], ["match", "opposite", "null"],
                                                     ["unstated", "same", "other"]):
            if ivl in ("analog", "unrelated") and (sp != "same" or cs != "unstated"):
                continue   # species and sex add nothing once the intervention itself does not match
            cases.append((sysk, ivl, sp, oc, d, cs, "finding"))
        for role, oc, d in itertools.product(["background", "speculation"], ["same_positive", "same_negative"],
                                             ["match", "opposite", "null"]):
            if role == "speculation" and d != "match":
                continue   # a hedged sentence has no direction to vary
            cases.append((sysk, "exact", "same", oc, d, "unstated", role))
    out = []
    for i, (sysk, ivl, sp, oc, d, cs, role) in enumerate(cases, 1):
        title, abstract = _abstract(sysk, ivl, sp, oc, d, role)
        if ivl == "synonym":
            abstract = abstract.replace(f"received {CODE}", f"received {CODE}, the oral formulation of {DRUG},", 1)
        obs = _claim_obs(sysk, oc, cs)
        exp, ok, forb = expected(ivl, sp, oc, d, cs, role)
        out.append({"case_id": f"GRID_{i:03d}", "split": "grid", "is_mutation": False, "mutation_type": "none",
                    "pmid": f"grid{i:03d}", "origin": "synthetic_grid", "title": title, "abstract": abstract,
                    "claim_text": _claim_text(obs), "gold_observation": obs, "expected_relation": exp,
                    "acceptable_relations": ok, "forbidden_relations": forb,
                    "axes": {"system": sysk, "intervention": ivl, "species": sp, "outcome": oc, "direction": d,
                             "claim_sex": cs, "role": role}})
    return out


def score(cases: list[dict], preds: list[dict]) -> dict:
    pm = {p["case_id"]: p for p in preds}
    tot = collections.Counter(); ok = collections.Counter(); forb = collections.Counter(); exact = collections.Counter()
    for c in cases:
        p = pm.get(c["case_id"])
        if not p:
            continue
        got = str(p.get("relation_to_claim") or "").lower()
        for k, v in list(c["axes"].items()) + [("all", "all")]:
            key = f"{k}={v}"
            tot[key] += 1
            ok[key] += got in c["acceptable_relations"]
            exact[key] += got == c["expected_relation"]
            forb[key] += got in c["forbidden_relations"]
    rate = lambda a, b: round(a / b, 4) if b else None
    return {k: {"n": tot[k], "acceptable": rate(ok[k], tot[k]), "exact": rate(exact[k], tot[k]),
                "forbidden": rate(forb[k], tot[k])} for k in sorted(tot)}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build"); b.add_argument("--out", type=Path, required=True)
    s = sub.add_parser("score"); s.add_argument("grid", type=Path); s.add_argument("predictions", type=Path)
    a = ap.parse_args(argv)
    if a.cmd == "build":
        cases = build()
        a.out.write_text(json.dumps({"split": "grid", "n_cases": len(cases), "cases": cases}, ensure_ascii=False, indent=1) + "\n",
                         encoding="utf-8")
        print(json.dumps({"cases": len(cases), "expected": collections.Counter(c["expected_relation"] for c in cases)}))
    else:
        grid = json.loads(a.grid.read_text())["cases"]
        preds = json.loads(a.predictions.read_text())
        preds = preds.get("predictions", preds) if isinstance(preds, dict) else preds
        print(json.dumps(score(grid, preds), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
