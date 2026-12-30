"""Frozen invented checks of the combined assembly: order and decisions on rows, no scoring.

Run with python -m scripts.validation.combined_order_grid --out FILE.
"""
from __future__ import annotations

import argparse
from collections import Counter
import copy
import hashlib
from itertools import islice, permutations, product
import json
from pathlib import Path
import subprocess
from unittest.mock import patch

from hyparena import prespec
from hyparena.card.models import Claim, ClaimVerification, EvidenceRecord, ProposedAlternative
from hyparena.scoring import combined, field_state
from hyparena.tools import compounds
from scripts.validation import evidence_grid as eg

SPEC = Path("specs/scoring/v62-combined-acceptance-2026-12-30-r10.yaml")
PLACES = ("outcome", "background", "alternative")
IDS = dict(outcome="c1", background="b1", alternative="a1")
SIDES = dict(plus="evidence", minus="counterevidence", no_stance="no_stance")
MIRROR_SIDE = {"plus": "minus", "minus": "plus"}
MIRROR_KIND = {"plus": "null", "null": "plus"}


def card():
    """Invented card: one outcome, one background claim and one human alternative."""
    c = eg.make_base_card()
    first = c.claims[0]
    c.claims.append(Claim(id="b1", subject=first.subject, relation=first.relation, object=first.object,
                          qualifiers=first.qualifiers, role="premise", part="premise",
                          chain_role="background", chain_roles=["background"]))
    c.proposed_alternatives = [ProposedAlternative(id="a1", subject={"label": "training"}, relation=first.relation,
                                                   object=first.object, qualifiers=first.qualifiers)]
    return c


def load():
    spec = prespec.load(SPEC)
    for old in spec["amends"]:
        if prespec.digest(Path(old["file"]).read_text()) != old["sha256"]:
            raise ValueError(f"{old['file']} changed after this revision")
    first, _, _, fourth, fifth, sixth, seventh, eighth, ninth = [prespec.load(old["file"]) for old in spec["amends"]]
    step, fifth, last, states, critical, core = fourth["assembly"], *(
        x["assembly_changes"] for x in (fifth, sixth, seventh, eighth, ninth))
    step["cases"].update(fifth["cases"], **last["cases"])
    step["marked"], step["acceptance"] = last["marked_informative"], last["acceptance"]
    step["state_cases"], step["state_limits"], step["refused_inputs"] = states["cases"], states["acceptance"], states["refused_inputs"]
    step["critical_cases"], step["critical_limits"], step["refused_marks"] = (
        critical["cases"], critical["acceptance"], critical["refused_inputs"])
    # Expectations of two cases follow a later decision, their rows and marks stay.
    for name, want in core["replaced"].items():
        case = critical["cases"][name]
        step["critical_cases"][name] = {k: case[k] for k in ("outcome", "none", "critical")} | want
    for name, reasons in spec["assembly_changes"]["reasons"].items():
        core["cases"][name]["refused"] = reasons
    step["core_cases"], step["core_limits"] = core["cases"], core["acceptance"]
    for name in critical["essential_population"]:
        step["state_cases"][name]["critical"] = {"outcome": {"population": "essential"}}
    for rule, names in [pair for x in (last, states, critical, core) for pair in x["must_catch"].items()]:
        step["must_catch"].setdefault(rule, []).extend(names)
    grid = first["families"]["F3_overlap"]["neighbour_grid"]
    step["neighbours"] = [f"neighbour/{a}/{b}/{sign}/{place}" for a in grid["summary"] for b in grid["neighbour"]
                          for sign in grid["sign"] for place in grid["location"]]
    step["kinds"] = first["kinds"]
    step["all_records"] = {**first["records"], **step["records"], **step["more_records"], **fifth["records"], **last["records"], **states["records"]}
    for sign, kind in (("plus", "plus"), ("minus", "null")):
        for designs, name, n, study, obs, block in ((grid["summary"], "summary", 5000, 4, "om", "M"),
                                                    (grid["neighbour"], "neighbour", 160, 5, "oe", "E")):
            for design in designs:
                step["all_records"][f"{name}_{design}_{sign}"] = [sign, "direct", design, kind, n, study, obs, [block], 0]
    step["families"] = {name: first["families"][name] for name in step["from_revision_1"]["families"]}
    return step


def manifest(step):
    cases = {name: dict({p: case.get(p, []) for p in PLACES}, want=case) for name, case in step["cases"].items()}
    changed = step["from_revision_1"]["changed"]
    for family in step["families"].values():
        for name, case in family["cases"].items():
            sets = changed.get(name, case["retained"])
            rows = case["records"]
            base = dict(admissible=sets, dropped=case.get("dropped", {}),
                        questions=[] if name in changed else case.get("open", {}).get("retained", []))
            if family is step["families"]["T14_routes"]:
                on_background = case["location"] == ["background"]
                via = [f"{r}@d6" for r in case.get("via_d6", [])]
                own = [] if case.get("outcome_empty") else [r for r in rows if r not in case.get("via_d6", []) or r == "n80"]
                cases[name] = dict(base, outcome=[] if on_background else own, background=rows if on_background else via,
                                   alternative=[], place="background" if on_background else "outcome")
                continue
            cases[name] = dict(base, outcome=rows, background=[], alternative=[], place="outcome")
            if family.get("mirror", True) and case.get("mirror", True) is not False:
                cases[name + "/mirror"] = dict(cases[name], mirror=True)
    for name in step["neighbours"]:
        _, summary, neighbour, sign, location = name.split("/")
        rows, place = [f"summary_{summary}_{sign}", f"neighbour_{neighbour}_{sign}"], dict(chain="outcome").get(location, location)
        cases[name] = dict(dict.fromkeys(PLACES, []), **{place: rows}, place=place, admissible=[rows], dropped={}, questions=[])
    for name, rows in step["marked"].items():
        cases[name]["marks"] = dict.fromkeys(rows, "informative")
    for name, case in step["cases"].items():
        if "marks" in case:
            cases[name]["marks"] = case["marks"]
    new = [*step["state_cases"].items(), *step["critical_cases"].items(), *step["core_cases"].items()]
    if len({*cases, *(name for name, _ in new)}) != len(cases) + len(new):
        raise ValueError("Repeated case names")
    for name, case in new:
        cases[name] = dict({p: case.get(p, []) for p in PLACES}, want=case, marks=case.get("marks", {}))
        if case.get("mirror", True):
            cases[name + "/mirror"] = dict(cases[name], mirror=True)
    return cases


READ_FOR_OUTCOME = dict(intervention="exact", outcome="same", species="yes", population="yes", comparator="yes")


def spoil(rec, raw):
    """Raw values in the row. None = the key is absent."""
    for name, value in raw.items():
        if name == "outcome":
            rec.outcome_match = value or ""
            continue
        key = "intervention_match" if name == "intervention" else name
        rec.qualifiers_match.pop(key, None)
        if value is not None:
            rec.qualifiers_match[key] = value


def reading(want, place, name, own):
    """Every field given, unless the case says otherwise. A D6 copy has no fields of its own."""
    if name in want.get("unread", {}).get(place, []):
        return None
    fields = {f: dict(state="given", value="" if own else v) for f, v in READ_FOR_OUTCOME.items()}
    for f, said in want.get("reading", {}).get(place, {}).get(name, {}).items():
        fields[f] = dict(state="given", value=said) if field_state.valid(f, said) else dict(state=said)
    attempts, searched = [], dict(want.get("searched", {}).get(place, {}).get(name, {}))
    # Fields without information: absent in the row, or in the reading of a D6 copy for the outcome.
    for f in want.get("none", {}).get(name, []) if own == ("@" not in name) else []:
        fields[f], searched[f] = dict(state="missing"), {"s1": "no_information"}
    for f, sources in searched.items():
        for source, outcome in sources.items():
            value = outcome["value"] if isinstance(outcome, dict) else ""
            attempts.append(dict(field=f, source_ref=source, outcome="value" if value else outcome, value=value,
                                 place="invented row" if value or outcome == "clue" else ""))
    return dict(fields=fields, attempts=attempts,
                available=want.get("available") or sorted({a["source_ref"] for a in attempts}))


def record(step, name, mirror=False, prefix="97"):
    """One invented row. A name with @d6 is another report of the same estimate, filed as support of the background."""
    base, _, routed = name.partition("@")
    side, relation, design, kind, n, study, obs, blocks, priority = step["all_records"][base]
    if mirror:
        side, kind = MIRROR_SIDE.get(side, side), MIRROR_KIND.get(kind, kind)
    if routed:
        side, relation = "plus", "direct" if relation == "related" else relation
    number = list(step["all_records"]).index(base) + (500 if routed else 0)
    fields, direct = step["kinds"][kind], "direct_support" if side == "plus" else "direct_contradiction"
    studies = study if isinstance(study, list) else [study]
    data = eg._make_record(f"PMID:{prefix}{number:06d}", design=design, n_total=n, effect_size="medium",
                           direction="support", proximity="exact")
    qm = dict(species="yes", population="yes", comparator="yes", intervention_match="class" if relation == "related" else "exact")
    data.update(species="human", effect=fields["effect"], effect_class=fields["effect_class"], effect_d=fields["d"],
                quote=f"{eg.DRUG} was compared with placebo for walking speed (invented row, n={n}).", qualifiers_match=qm,
                actual_contrast=f"{eg.DRUG} versus placebo",
                relation_to_claim=dict(direct=direct, related="related").get(relation),
                cohort_or_trial_id=f"NCT{studies[0]:08d}", reports_trial=f"NCT{studies[1]:08d}" if studies[1:] else "")
    if base.startswith("retracted"):
        data["flags"] = ["retracted"]
    elif base == "unknown_comparison":
        data.update(comparison="unknown", cohort_or_trial_id="")
    elif base == "unknown_with_id":
        data.update(comparison="unknown", cohort_or_trial_id="", reports_trial=f"NCT{studies[0]:08d}")
    elif base in ("other_outcome", "refused_report", "bad_background"):
        data["outcome_match"] = "other"
    elif base == "mouse":
        data["species"] = "mouse"
    # The frozen label `on` is a boolean in YAML 1.1. Any unique string serves as a label.
    plan = dict(source_ref=f"table of {base}", observation=str(obs), blocks=blocks, priority=priority)
    return SIDES[side], EvidenceRecord.model_validate(data), plan


def inputs(step, case, rows=None, copies=1, reverse=False, renamed=False):
    """(arguments of assemble, alias of a record ID)."""
    rows, sides, plan, alias = rows or {p: case[p] for p in PLACES}, {}, {}, {}
    marks, read, want = {}, {i: {} for i in IDS.values()}, case.get("want", {})
    for place in PLACES:
        lists = {side: [] for side in SIDES.values()}
        for name in rows[place]:
            side, rec, info = record(step, name, case.get("mirror", False), "96" if renamed else "97")
            if renamed:
                info.update(observation="z" + info["observation"], blocks=["z" + b for b in info["blocks"]])
            spoil(rec, want.get("record", {}).get(name, {}))
            spoil(rec, {} if "@" in name else dict.fromkeys(want.get("none", {}).get(name, [])))
            targets = [(place, True)] + ([("outcome", False)] if place == "background" and side == "evidence" else [])
            for at, own in targets:
                if (said := reading(want, at, name, own)) and (own or rec.record_id not in read[IDS[at]]):
                    read[IDS[at]][rec.record_id] = said
            lists[side] += [rec.model_copy(deep=True) for _ in range(copies)]
            plan[rec.record_id], alias[rec.record_id] = info, name
            if name in case.get("marks", {}):
                marks[rec.record_id] = dict(state=case["marks"][name], source_ref=f"invented mark of {name}")
        sides[place] = lists
    claims = [ClaimVerification(id=IDS[p], **sides[p]) for p in ("outcome", "background")]
    alternatives = {"a1": ClaimVerification(id="a1", **sides["alternative"]), "a2": ClaimVerification(id="a2")}
    if reverse:
        claims, alternatives = claims[::-1], dict(reversed(alternatives.items()))
    critical = {IDS[p]: {f: dict(state=v, source_ref=f"invented basis for {p}") for f, v in fields.items()}
                for p, fields in want.get("critical", {}).items()}
    return (card(), claims, alternatives, plan, (), marks, read, critical), alias


def rows_of(args):
    _, claims, alternatives, *_ = args
    places = [(f"claims[{i}]", cv) for i, cv in enumerate(claims)]
    places += [(f"alternatives[{n}]", cv) for n, cv in alternatives.items()]
    return {f"{place}.{side}[{i}]": r for place, cv in places for side in SIDES.values()
            for i, r in enumerate(getattr(cv, side))}


def project(result, args, alias):
    """Decisions without positions and unit keys. Repeats are left out, they only depend on the number of copies."""
    names = {path: alias[r.record_id] for path, r in rows_of(args).items()}
    units = {u.key: frozenset(names[p] for p in u.parents) for u in result.view.topology.index.units}
    place = {v: k for k, v in IDS.items()}
    return Counter((place[d.claim_id], names[d.path.split(" -> ")[0]], d.outcome, d.reason, d.side, d.questions,
                    frozenset(units[u] for u in d.by), d.details) for d in result.decisions if d.outcome != "repeat")


def _by_place(projected, outcome, value):
    out = {p: {} for p in PLACES}
    for place, name, kind, *rest in projected:
        if kind == outcome:
            out[place][name] = value(rest)
    return out


def expectations(case, seen, result, args, alias):
    vote = _by_place(seen, "vote", lambda r: True)
    refused = _by_place(seen, "refused", lambda r: r[0])
    undecided = _by_place(seen, "undecided", lambda r: list(r[2]))
    if "want" in case:
        want = case["want"]
        opened = {p: {n: q for n, q in names.items() if q} for p, names in
                  _by_place(seen, "vote", lambda r: list(r[2])).items()}
        barred = {p: {} for p in PLACES}
        for v in result.votes:
            if v.barred:
                claim = next(d.claim_id for d in result.decisions if d.path == v.path)
                barred[next(p for p in PLACES if IDS[p] == claim)][alias[v.record.record_id]] = list(v.barred)
        # Details are the states of the fields, frozen since revision 7.
        for kind in ("technical", "reference"):
            found = _by_place(seen, kind, lambda r: list(r[4]))
            if any(found[p] != want.get(kind, {}).get(p, {}) for p in PLACES):
                return False
        place_of = {d.path: next(p for p in PLACES if IDS[p] == d.claim_id) for d in result.decisions}
        gaps = {(place_of[v.path], alias[v.record.record_id]): list(v.gaps) for v in result.votes if v.gaps}
        if gaps != {(p, n): f for p, rows in want.get("gaps", {}).items() for n, f in rows.items()}:
            return False
        if any(s.value or s.relation for f in result.fields for s in f.states if s.state != "known"):
            return False
        if set(result.overruled_marks) != {(IDS[p], f) for p, fields in want.get("overruled", {}).items() for f in fields} or any(
                set(v.gaps) & set(field_state.CORE) for v in result.votes):
            return False
        # Silent rows were not listed before revision 8.
        if {"critical", "none", "silent"} & want.keys() and any(
                set(_by_place(seen, "silent", bool)[p]) != set(want.get("silent", {}).get(p, [])) for p in PLACES):
            return False
        if [alias[v.record.record_id] for v in result.votes if v.path in result.unattested] != want.get("unattested", []):
            return False
        for name, sources in want.get("sources", {}).items():
            paths = {d.path for d in result.references}
            if {src for f in result.fields if f.path in paths for st in f.states for src in st.sources} != set(sources):
                return False
        same = all(set(vote[p]) == set(want.get("vote", {}).get(p, [])) and refused[p] == want.get("refused", {}).get(p, {})
                   and undecided[p] == want.get("undecided", {}).get(p, {}) and opened[p] == want.get("open", {}).get(p, {})
                   # Votes that are barred were not listed before revision 6.
                   and (not {"marks", "barred"} & want.keys() or barred[p] == want.get("barred", {}).get(p, {})) for p in PLACES)
        names = {path: alias[r.record_id] for path, r in rows_of(args).items()}
        for name, studies in want.get("studies", {}).items():
            unit = next(u for u in result.view.topology.index.units if name in {names[p] for p in u.parents})
            same &= unit.study_ids == tuple(f"NCT{s:08d}" for s in studies)
        return same
    place = case["place"]
    plain = {k: {n.partition("@")[0]: v for n, v in d[place].items()} for k, d in
             dict(vote=vote, refused=refused, undecided=undecided).items()}
    votes, maybe = set(plain["vote"]), set(plain["undecided"])
    asked = {q for qs in plain["undecided"].values() for q in qs}
    # A row counted twice would be hidden by the alias, so the number of votes is compared as well.
    n_votes = sum(k for key, k in seen.items() if key[0] == place and key[2] == "vote")
    # silent rows are reported with the reason of revision 1 as well
    reasons = dict(plain["refused"], **{n: "target_without_vote" for p, n, kind, *_ in seen if kind == "silent" and p == place})
    return (all(votes <= set(s) <= votes | maybe for s in case["admissible"]) and n_votes == len(votes)
            and (len(case["admissible"]) > 1 or not maybe) and set(case["questions"]) <= asked
            and all(reasons.get(n) == r for n, r in case["dropped"].items()))


def snapshot(args):
    _, claims, alternatives, plan, _, *marks = args
    return copy.deepcopy(([cv.model_dump() for cv in claims], {k: v.model_dump() for k, v in alternatives.items()}, plan, marks,
                          [r.__pydantic_private__ for r in rows_of(args).values()]))


def check(step, case, build=combined.assemble):
    errors = []
    args, alias = inputs(step, case)
    before = snapshot(args)
    result = build(*args)
    seen = project(result, args, alias)
    if not expectations(case, seen, result, args, alias):
        errors.append("expected")
    if repr(build(*args)) != repr(result) or snapshot(args) != before:
        errors.append("replay")

    orders = islice(product(*(permutations(case[p]) for p in PLACES)), 120)
    for i, order in enumerate(orders):
        moved, _ = inputs(step, case, dict(zip(PLACES, map(list, order))), reverse=i % 2 == 0)
        if project(build(*moved), moved, alias) != seen:
            errors.append("orders")
            break
    for n in step["checks"]["copies"]:
        more, _ = inputs(step, case, copies=n)
        # Every copy of a contradictory reading is refused, so only the kinds of decision are compared.
        if set(project(build(*more), more, alias)) != set(seen) or (
                len(build(*more).votes) != len(result.votes)):
            errors.append(f"copies_{n}")
    other, names = inputs(step, case, renamed=True)
    if project(build(*other), other, names) != seen:
        errors.append("renaming")

    paths = Counter(d.path for d in result.decisions)
    copies = [f"{r.path} -> {r.claim_id}" for r in result.routes if r.reason == "routed"]
    voting = [(v.place, v.unit) for v in result.votes]
    if paths != Counter([*rows_of(args), *copies]) or len(set(voting)) != len(voting) or (
            {v.path for v in result.votes} != {d.path for d in result.decisions if d.outcome == "vote"}):
        errors.append("accounting")
    if Counter(f.path for f in result.fields) != paths or any(len(f.states) != len(field_state.FIELDS) for f in result.fields):
        errors.append("fields")
    try:
        claims, alternatives = result.verifications()
        out = sorted((cv.id, side, r.record_id, r._study_key) for cv in [*claims, *alternatives.values()]
                     for side in SIDES.values() for r in getattr(cv, side))
        ids = {f"claims[{i}]": cv.id for i, cv in enumerate(args[1])} | {f"alternatives[{n}]": n for n in args[2]}
        ok = not (result.open or result.technical or result.unattested) and out == sorted((ids[v.place], v.side, v.record.record_id, "unit:" + v.unit)
                                                    for v in result.votes)
    except ValueError:
        ok = bool(result.open or result.technical or result.unattested)
    if not ok:
        errors.append("handoff")
    return errors


def refused(kind):
    attempt = dict(field="population", source_ref="s1", outcome="value", value="yes", place="table 1")
    good = dict(fields=dict(population=dict(state="missing")), available=["s1"], attempts=[attempt])
    bad = {"value_without_place": dict(good, attempts=[dict(attempt, place="")]),
           "source_not_listed": dict(good, available=["s2"]),
           "unknown_field": dict(good, attempts=[dict(attempt, field="laboratory")]),
           "invalid_recovered_value": dict(good, attempts=[dict(attempt, value="probably")]),
           "value_with_problem": dict(good, fields=dict(population=dict(state="missing", value="yes"))),
           "empty_source": dict(good, available=["s1", " "])}[kind]
    field_state.Reading.model_validate(good)
    try:
        field_state.Reading.model_validate(bad)
    except ValueError:
        return True
    return False


def refused_mark(kind):
    good = {"c1": {"population": dict(state="essential", source_ref="invented")}}
    bad = {"mark_without_basis": {"c1": {"population": dict(state="essential", source_ref=" ")}},
           "unknown_mark": {"c1": {"population": dict(state="unknown", source_ref="invented")}},
           "mark_of_unknown_field": {"c1": {"laboratory": dict(state="essential", source_ref="invented")}}}[kind]
    field_state.Critical.validate_python(good)
    try:
        field_state.Critical.validate_python(bad)
    except ValueError:
        return True
    return False


def run(step, build=combined.assemble):
    cases, limits, new = manifest(step), step["acceptance"], step["state_limits"]
    earlier = limits["cases"] + limits["from_revision_1"] + limits["mirrored"] + limits["neighbour_grid"]
    last, before = step["critical_limits"], earlier + new["cases"] + new["mirrored"]
    core, known = step["core_limits"], before + last["cases"] + last["mirrored"]
    if (earlier != new["earlier"] or before != last["earlier"] or known != core["earlier"]
            or len(cases) != known + core["cases"] + core["mirrored"]
            or len(step["refused_inputs"]) != new["refused_inputs"] or len(step["refused_marks"]) != last["refused_inputs"]):
        raise ValueError("Incomplete manifest")
    with patch.object(compounds, "lookup", return_value=None):
        failures = {name: bad for name, case in cases.items() if (bad := check(step, case, build))}
        args = {name: inputs(step, case)[0] for name, case in cases.items()}
    failures.update({f"refused/{k}": ["accepted"] for k in step["refused_inputs"] if not refused(k)})
    failures.update({f"refused/{k}": ["accepted"] for k in step["refused_marks"] if not refused_mark(k)})
    payload = {name: [a[0].model_dump(mode="json"), [cv.model_dump(mode="json") for cv in a[1]],
                      {k: v.model_dump(mode="json") for k, v in a[2].items()}, a[3], *a[5:]] for name, a in args.items()}
    return dict(input_sha256=hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest(),
                n_cases=len(cases), n_refused=len(step["refused_inputs"]) + len(step["refused_marks"]), failures=failures)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    stamp = prespec.begin(SPEC, {"stage": "scoring"})
    step = load()
    report = run(step)
    report["meta"] = dict(spec=stamp, scoring=False, code_commit=subprocess.check_output(
        ["git", "rev-parse", "HEAD"], text=True).strip())
    args.out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n")
    print(f"{report['n_cases']} cases, {report['n_refused']} refused inputs, failures: {report['failures']}")
    return int(len(report["failures"]) > step["core_limits"]["allowed_failures"])


if __name__ == "__main__":
    raise SystemExit(main())
