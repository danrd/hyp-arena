"""Graded check of dated CT.gov record versions against the target outcomes of the ledger (2026-12-16).

`ctgov_plan_gate versions` takes the latest version before disclosure and says exact / title_only / none. This command
keeps every distinct version before disclosure and grades each target outcome of a trial against them:

  exact        a planned primary outcome has the same title and the same time frame after normalisation
  paraphrase   the same outcome written differently: the same title with an equivalent time frame (12 weeks = week 12
               = 84 days), or a near-identical title (word overlap, abbreviation in brackets, "change from baseline")
               whose time frame is equivalent or not stated
  discrepancy  the plan names other primary outcomes (low word overlap with all of them), or the same title at a time
               point the target does not have
  unclear      partial overlap, time frames that cannot be compared, or a version without primary outcomes
  no_version   no version public before disclosure among the downloaded snapshots (not a negative finding)

Order: title and time frame first (exact), then the time frame of an equal title, then title similarity. The best
grade over the versions before disclosure is the target's grade; the earliest version with that grade is the
evidence. Whether the latest version before disclosure still names the target is kept as `latest_grade` (outcome
switching shows as an early exact and a later discrepancy). The thresholds are heuristics fixed before the run; every
row keeps the texts compared, so a reader can check them.

    python -m scripts.data.ctgov_version_match --gate gate-all.jsonl.gz --snapshots batch.zip [--input batch-input.jsonl]
        --out versions.jsonl --summary summary.json
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import gzip
import html as htmlmod
import json
import re
import zipfile
from pathlib import Path

from scripts.data import ctgov_outcome_rules as outcome_rules
from scripts.data.ctgov_plan_gate import day, norm, parse_study

GRADES = ("exact", "exact_normalized", "exact_rule", "paraphrase", "unclear", "discrepancy")   # best first
# exact_rule (only with --rules): a paraphrase / unclear / discrepancy pair that ctgov_outcome_rules accepts (the same
# words in the same order after documented rewrites, agreeing time frames, no change of meaning). With --rules an
# exact_normalized pair that fails the meaning check is downgraded: a stated difference -> discrepancy, a detail stated
# on one side only -> unclear.
# exact_normalized: equal titles after decoding HTML entities and removing the wording that results posting adds
# ("Number of Participants With", "Change From Baseline in ... at Week 12"), synonyms and units; the time frame is the
# same, equivalent or covered by the plan. Deterministic, kept apart from exact so it can be audited or dropped.
BOILERPLATE = [r"\b(number|count) of (participants|patients|subjects|people|persons|individuals)( with| who| that| achieving| having| experiencing)?\b",
               r"\b(percentage|percent|proportion|rate|incidence|fraction|frequency) of (participants|patients|subjects|people|persons|individuals)( with| who| that| achieving| having| experiencing)?\b",
               r"\b(mean |average |median )?(change|changes|difference) (from|since|relative to|compared to|over) baseline( to [\w ]{0,20}?)?( in| of| for)?\b",
               r"\b(at|by|through|to|after|over) (week|day|month|year|hour)s? \d+( and \d+)?\b",
               r"\b(measured|assessed|evaluated|determined|quantified|defined) (by|as|with|using|at|via)\b",
               r"^\s*(to (evaluate|assess|compare|determine|demonstrate|measure|estimate|investigate)( the)?|(efficacy|evaluation|assessment|comparison|measurement) of)\b",
               r"\b(compared|relative) (with|to) (placebo|control|standard of care|usual care)\b"]
SYNONYM = {"patients": "participants", "subjects": "participants", "proportion": "percentage", "percent": "percentage",
           "rate": "percentage", "incidence": "percentage", "occurrence": "percentage", "frequency": "percentage",
           "pts": "participants", "mg dl": "mgdl", "mmol l": "mmoll"}
STOP = frozenset("a an the of in on at to for from by with and or as vs versus over during after before between within "
                 "per its their his her measured measure assessed assessment using via number rate score scores level "
                 "levels change changes baseline percent percentage mean total participants patients subjects".split())
UNIT_DAYS = {"minute": 1 / 1440, "min": 1 / 1440, "hour": 1 / 24, "hr": 1 / 24, "day": 1, "week": 7, "wk": 7,
             "month": 30.44, "mo": 30.44, "year": 365.25, "yr": 365.25}
WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
           "twelve": 12, "eighteen": 18, "twenty": 20, "thirty": 30}
TOL = 0.10   # relative tolerance for equal time points (3 months ~ 13 weeks)
MAX_LEN_RATIO = 3   # a short target contained in a much longer planned text is not a paraphrase by containment alone
TIME_WORDS = frozenset("baseline week weeks day days month months year years hour hours minute minutes min hr hrs wk wks "
                       "mo yr yrs at and to from through of the end visit post pre treatment study".split())
WINDOW = re.compile(r"up to|until|through|approximately|estimated|median|average|after (the )?last|from randomi[sz]|"
                    r"duration|every|each|per |or |as needed|discharge|follow[- ]?up period", re.I)


def words(s: str) -> set[str]:
    return {w for w in norm(s).split() if w not in STOP and not w.isdigit()}


def acronym_free(s: str) -> str:
    """Title without bracketed parts: "Scale for ... Symptoms (SANS)" -> "Scale for ... Symptoms"."""
    return re.sub(r"\([^)]*\)|\[[^\]]*\]", " ", s or "")


def title_similarity(a: str, b: str) -> tuple[float, float]:
    """(Jaccard, containment) of the content words, the better of with and without bracketed parts."""
    best = (0.0, 0.0)
    for x, y in ((a, b), (acronym_free(a), acronym_free(b))):
        wa, wb = words(x), words(y)
        if not wa or not wb:
            continue
        inter = len(wa & wb)
        cand = (inter / len(wa | wb), inter / min(len(wa), len(wb)))
        best = max(best, cand)
    return best


def time_points(s: str) -> set[float]:
    """Time points in days: "12 weeks", "Week 12", "Baseline, Week 4, Week 8", "up to 6 months", "Day 1 to Day 28".
    Baseline is day 0. Unrecognised text gives an empty set."""
    t = (s or "").lower()
    for w, n in WORDNUM.items():
        t = re.sub(rf"\b{w}\b", str(n), t)
    pts: set[float] = set()
    if re.search(r"\bbaseline\b", t):
        pts.add(0.0)
    unit = r"(minute|min|hour|hr|day|week|wk|month|mo|year|yr)s?\b"
    for m in re.finditer(rf"(\d+(?:\.\d+)?)\s*(?:-|to)?\s*{unit}", t):   # "12 weeks", "6-month"
        pts.add(round(float(m.group(1)) * UNIT_DAYS[m.group(2)], 2))
    for m in re.finditer(rf"\b{unit}\s*(\d+(?:\.\d+)?)((?:\s*(?:,|and|or|to|-|&)\s*\d+(?:\.\d+)?)*)", t):   # "week 4, 8"
        u = UNIT_DAYS[m.group(1)]
        for x in re.findall(r"\d+(?:\.\d+)?", m.group(2) + " " + m.group(3)):
            pts.add(round(float(x) * u, 2))
    return pts


def _close(a: float, b: float, strict: bool = False) -> bool:
    """Equal time points: within TOL of the larger one. The older form also allowed one day whatever the scale, so
    24 and 48 hours were equal; strict (with --rules) drops that."""
    if strict:
        return abs(a - b) <= TOL * max(a, b) + 1e-9
    return abs(a - b) <= max(1.0, TOL * max(a, b))


def timeframe_relation(target: str, plan: str, strict: bool = False) -> str:
    """same (normalised text), equivalent (the same time points), covered (every target point is planned), differs
    (no target point other than baseline is planned), unknown (no time point read on one side), missing_in_plan (the
    planned outcome has no time frame at all; not checked, whatever the target says)."""
    if not norm(plan):
        return "missing_in_plan"     # an outcome registered without a time frame: never the same as anything
    if not norm(target):
        return "unknown"
    if norm(target) == norm(plan):
        return "same"
    if strict and outcome_rules.anchor_conflict(target, plan):
        return "differs"             # before vs after the same event
    tp, pp = time_points(target), time_points(plan)
    if not tp or not pp:
        return "unknown"
    hit = {x for x in tp if any(_close(x, y, strict) for y in pp)}
    if hit == tp and all(any(_close(y, x, strict) for x in tp) for y in pp):
        return "equivalent"
    if hit == tp:
        return "covered"
    if not (hit - {0.0}) and (tp - {0.0}):
        return "differs"
    return "partial"


LEGACY_PREFIX = re.compile(r"^.*?(?:Primary Outcome Measures?\s*(?:ICMJE)?\s*)?\(submitted:[^)]*\)\s*|^[\s)\]:;,.-]+", re.I | re.S)


def unescape(s: str) -> str:
    """HTML entities decoded, numeric ones too (legacy pages kept "&#8805;" for ≥); idempotent."""
    s = s or ""
    for _ in range(2):
        s = htmlmod.unescape(s)
    return s


def canonical(s: str) -> frozenset:
    """Title tokens after unescaping, removing results-posting boilerplate, synonyms, units and plural endings."""
    s = unescape(acronym_free(s)).lower().replace("≥", " ge ").replace("≤", " le ").replace("%", " percentage ")
    s = re.sub(r"[^\w\s]", " ", s)
    s = " ".join(s.split())
    for b in BOILERPLATE:
        s = re.sub(b, " ", s)
    for a, b in SYNONYM.items():
        s = re.sub(rf"\b{a}\b", b, s)
    out = set()
    for w in s.split():
        if w in STOP or w in TIME_WORDS:
            continue
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add(w)
    return frozenset(out)


def clean_measure(s: str) -> str:
    """Planned measure without the service prefix of the legacy tabular view
    (") Current Primary Outcome Measures ICMJE (submitted: December 7, 2010) <measure>"), entities decoded."""
    prev = None
    s = unescape(s)
    while prev != s:
        prev, s = s, LEGACY_PREFIX.sub("", s, count=1).strip()
    return s


def simple_timeframe(s: str) -> bool:
    """Only time points ("Week 28", "52 weeks", "Baseline, week 4, week 12"): a different number is a different time
    point. Windows and descriptions ("up to 25 months", "through completion of treatment (median ...)") are not."""
    if not s or WINDOW.search(s) or not time_points(s):
        return False
    rest = [w for w in norm(s).split() if not re.fullmatch(r"\d+(\.\d+)?", w) and w not in TIME_WORDS]
    return len(rest) <= 1


def _time_differs(tf: str, ptf: str, rel: str) -> bool:
    return rel == "differs" and simple_timeframe(tf) and simple_timeframe(ptf)


def grade_pair(target: dict, planned: dict, strict: bool = False) -> tuple[str, dict]:
    t, tf = target.get("outcome") or "", target.get("timeframe") or ""
    raw_p, ptf = planned.get("measure") or "", "" if planned.get("time_frame_missing") else (planned.get("timeFrame") or "")
    p = clean_measure(raw_p)
    jac, cont = title_similarity(t, p)
    tfr = timeframe_relation(tf, ptf, strict)
    ev = {"planned_measure": raw_p, "planned_timeframe": ptf, "title_jaccard": round(jac, 3),
          "title_containment": round(cont, 3), "timeframe_relation": tfr,
          "timeframe_checked": tfr in ("same", "equivalent", "covered")}
    if tfr == "missing_in_plan":
        ev["planned_time_frame_missing"] = True
    if p != raw_p:
        ev["planned_measure_compared"] = p
    same_title = norm(t) == norm(p) or norm(acronym_free(t)) == norm(acronym_free(p))
    if norm(t) == norm(p) and tfr == "same":
        return "exact", ev
    ct, cp = canonical(t), canonical(p)
    if ct and ct == cp and tfr in ("same", "equivalent", "covered"):
        return "exact_normalized", {**ev, "canonical_title": " ".join(sorted(ct))}
    if same_title:
        if tfr in ("same", "equivalent", "covered"):
            return "paraphrase", ev
        if _time_differs(tf, ptf, tfr):
            return "discrepancy", {**ev, "reason": "same outcome, other time point"}
        if tfr == "missing_in_plan":
            return "unclear", {**ev, "reason": "same outcome, time frame missing in plan"}
        return "unclear", {**ev, "reason": f"same outcome, time frame {tfr} (not directly comparable)"}
    wt, wp = len(words(t)), len(words(p))
    by_cont = cont >= 0.85 and min(wt, wp) >= 2
    if by_cont and jac < 0.6 and max(wt, wp) > MAX_LEN_RATIO * min(wt, wp):
        return "unclear", {**ev, "reason": "short outcome inside a much longer text"}
    if jac >= 0.6 or by_cont:
        if tfr in ("same", "equivalent", "covered", "unknown", "missing_in_plan"):
            return "paraphrase", ev
        if _time_differs(tf, ptf, tfr):
            return "discrepancy", {**ev, "reason": "near-identical outcome, other time point"}
        return "unclear", {**ev, "reason": f"near-identical outcome, time frame {tfr} (not directly comparable)"}
    if jac >= 0.25 or cont >= 0.5:
        return "unclear", {**ev, "reason": "partial title overlap"}
    return "discrepancy", {**ev, "reason": "plan names other outcomes"}


def apply_rules(target: dict, planned: dict, g: str, ev: dict) -> tuple[str, dict]:
    """The rule check of ctgov_outcome_rules on a graded pair (see GRADES)."""
    if g == "exact":
        return g, ev
    r = outcome_rules.compare(target, planned)
    check = {k: r[k] for k in ("verdict", "reason", "rules", "flags", "timeframe_relation", "tokens_target",
                               "tokens_planned")}
    ev = {**ev, "rule_check": check}
    if g == "exact_normalized":
        stated = sorted(k for k, v in r["flags"].items() if v == "mismatch")
        # a bracketed definition or range stated on one side only does not change the outcome named
        one_side = sorted(k for k, v in r["flags"].items() if v == "one_side" and k != "bracket_detail_one_side")
        if stated:
            return "discrepancy", {**ev, "reason": f"meaning check: {stated[0]}"}
        if one_side:
            return "unclear", {**ev, "reason": f"meaning check: {one_side[0]}"}
        return g, ev
    if r["verdict"] == "accept":
        return "exact_rule", ev
    return g, ev


def grade_version(target: dict, primary: list[dict], secondary: list[dict] | None = None,
                  rules: bool = False) -> tuple[str, dict]:
    """Best grade against the planned primary outcomes; the version's secondary outcomes are read only when no primary
    one matches exactly, and a match there is marked planned_as=secondary (a pre-specified secondary outcome)."""
    passing = ("exact", "exact_normalized", "exact_rule")
    best = None
    for o in primary or []:
        g, ev = grade_pair(target, o, rules)
        if rules:
            g, ev = apply_rules(target, o, g, ev)
        key = (GRADES.index(g), -ev["title_jaccard"])
        if best is None or key < best[0]:
            best = (key, g, {**ev, "planned_as": "primary"})
    if (best is None or best[1] not in passing) and secondary:
        for o in secondary:
            g, ev = grade_pair(target, o, rules)
            if rules:
                g, ev = apply_rules(target, o, g, ev)
            if g in passing:
                key = (GRADES.index(g), -ev["title_jaccard"])
                if best is None or key < best[0]:
                    best = (key, g, {**ev, "planned_as": "secondary"})
    if best is None:
        return "unclear", {"reason": "version without primary outcomes"}
    return best[1], best[2]


# ---------- inputs ----------

def read_jsonl(path: Path):
    op = gzip.open if str(path).endswith(".gz") else open
    with op(path, "rt", encoding="utf-8") as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def load_versions(snapshots: Path, meta: list[Path] | None = None) -> dict[str, list[dict]]:
    """nct -> distinct dated versions (dedup by the normalised planned outcomes, earliest date kept). meta: rows of
    ctgov_record_meta (a re-parsed capture with secondary outcomes); a meta row replaces the snapshot of the same
    capture, and its date is the archive's final timestamp."""
    raw = collections.defaultdict(list)
    replaced = set()
    for mp in meta or []:
        for m in read_jsonl(mp):
            if m.get("parse_error") or not (m.get("primary_outcomes") or m.get("secondary_outcomes")):
                continue
            replaced.add(f"{m['nct_id']}-{m['timestamp']}.json")
            raw[m["nct_id"]].append({"public_date": m["public_date"], "source": m.get("source"), "kind": m.get("kind"),
                                     "primary_outcomes": m.get("primary_outcomes") or [],
                                     "secondary_outcomes": m.get("secondary_outcomes") or [],
                                     "file": f"{m['nct_id']}-{m['timestamp']}.json"})
    if snapshots is None:
        items = iter(())
    elif snapshots.suffix == ".zip":
        z = zipfile.ZipFile(snapshots)
        items = ((n, z.read(n)) for n in z.namelist() if n.endswith(".json"))
    else:
        items = ((p.name, p.read_bytes()) for p in sorted(snapshots.rglob("*.json")))
    for name, data in items:
        if name in replaced:
            continue
        obj = json.loads(data)
        d = parse_study(obj.get("study", obj))
        nct = obj.get("nct_id") or d["nct_id"]
        sec = (((obj.get("study", obj) or {}).get("protocolSection") or {}).get("outcomesModule") or {}).get("secondaryOutcomes") or []
        raw[nct].append({"public_date": obj.get("public_date"), "source": obj.get("source", name),
                         "kind": obj.get("kind"), "primary_outcomes": d["primary_outcomes"], "secondary_outcomes": sec,
                         "file": name})
    out = {}
    for nct, vs in raw.items():
        by_plan = {}
        for v in sorted(vs, key=lambda v: (v["public_date"] or "", v["file"])):
            key = (tuple(sorted((norm(o.get("measure")), norm(o.get("timeFrame"))) for o in v["primary_outcomes"])),
                   tuple(sorted((norm(o.get("measure")), norm(o.get("timeFrame"))) for o in v.get("secondary_outcomes") or [])))
            if key not in by_plan:
                by_plan[key] = {**v, "duplicates": 0}
            else:
                by_plan[key]["duplicates"] += 1
        out[nct] = sorted(by_plan.values(), key=lambda v: v["public_date"] or "")
    return out


def load_descriptions(path: Path | None) -> dict[str, list[dict]]:
    """nct -> outcome measures of the results section (ctgov_record_meta results --descriptions)."""
    if not path:
        return {}
    return {r["nct_id"]: r.get("outcome_measures") or [] for r in read_jsonl(path) if not r.get("error")}


def with_description(t: dict, measures: list[dict]) -> dict:
    """The target with the posted description of its results measure: the one measure with the same title (and, when
    titles repeat, the same time frame); none when that is not unique."""
    key = lambda x: " ".join((x or "").lower().split())
    same = [m for m in measures if key(m.get("title")) == key(t.get("outcome"))]
    if len(same) > 1:
        same = [m for m in same if key(m.get("timeFrame")) == key(t.get("timeframe"))]
    if len(same) != 1 or not same[0].get("description"):
        return t
    return {**t, "results_description": same[0]["description"]}


def plan_cutoff(g: dict, strict: bool = False) -> tuple:
    """(test, kind): which version dates count as the plan. Default: before disclosure. Strict (--strict-completion):
    also on or before the actual primary completion - a version written once the data existed is not the plan; with
    no actual completion date the disclosure rule is kept and named."""
    disc = day(g.get("disclosure"))
    pc = day(g.get("primary_completion")) if g.get("primary_completion_type") == "ACTUAL" else None
    if strict and pc:
        return (lambda d: bool(disc and d and d < disc and d <= pc)), "primary_completion"
    return (lambda d: bool(disc and d and d < disc)), ("disclosure_no_actual_completion" if strict else "disclosure")


def check(gate_rows, versions: dict[str, list[dict]], assigned: set[str] | None, rules: bool = False,
          descriptions: dict[str, list[dict]] | None = None, strict: bool = False):
    """One row per (trial, target outcome); trials assigned to the batch without a usable version get one row."""
    for g in gate_rows:
        nct = g["nct_id"]
        if assigned is not None and nct not in assigned:
            continue
        if assigned is None and nct not in versions:
            continue
        ok, cut = plan_cutoff(g, strict)
        vs = [v for v in versions.get(nct, []) if ok(day(v["public_date"]))]
        before_disc = [v for v in versions.get(nct, []) if plan_cutoff(g)[0](day(v["public_date"]))]
        base = {"nct_id": nct, "gate": g["gate"], "stage": g.get("stage"), "disclosure": g.get("disclosure"),
                "cutoff": cut, "n_versions_before": len(vs), "n_versions_all": len(versions.get(nct, []))}
        if g["gate"] != "G3_prospective":
            yield {**base, "grade": "not_g3"}
            continue
        if not vs:
            yield {**base, "grade": "no_version",
                   "reason": "no snapshot" if nct not in versions else
                   ("no snapshot before primary completion" if before_disc else "no snapshot before disclosure")}
            continue
        targets = g.get("targets") or []
        if not targets:
            yield {**base, "grade": "no_target"}
            continue
        for i, t in enumerate(targets):
            if rules and descriptions and nct in descriptions:
                t = with_description(t, descriptions[nct])
            graded = [(grade_version(t, v["primary_outcomes"], v.get("secondary_outcomes"), rules), v) for v in vs]
            (best_g, best_ev), best_v = min(graded, key=lambda x: (GRADES.index(x[0][0]), x[1]["public_date"] or ""))
            (late_g, _), late_v = graded[-1]
            yield {**base, "target_index": i, "target_outcome": t.get("outcome"), "target_timeframe": t.get("timeframe"),
                   "target_pool": t.get("pool"), "grade": best_g, "evidence": best_ev,
                   "version_date": best_v["public_date"], "version_source": best_v["source"],
                   "version_kind": best_v["kind"], "latest_grade": late_g, "latest_date": late_v["public_date"],
                   "grades_by_version": [{"date": v["public_date"], "grade": g_[0]} for g_, v in graded]}


def summarize(rows: list[dict]) -> dict:
    targets = [r for r in rows if "target_index" in r]
    trials = collections.defaultdict(list)
    for r in rows:
        trials[r["nct_id"]].append(r)

    def trial_grade(rs):
        gs = [r["grade"] for r in rs]
        for g in GRADES:
            if g in gs:
                return g
        return gs[0]
    by_trial = collections.Counter(trial_grade(rs) for rs in trials.values())
    switched = sum(1 for r in targets if r["grade"] in ("exact", "exact_normalized", "exact_rule", "paraphrase")
                   and r["latest_grade"] == "discrepancy")
    return {"trials": len(trials), "trial_grade_best_target": dict(by_trial),
            "targets": len(targets), "target_grade": dict(collections.Counter(r["grade"] for r in targets)),
            "paraphrase_time_frame_not_checked": sum(1 for r in targets if r["grade"] == "paraphrase"
                                                     and not r["evidence"].get("timeframe_checked")),
            "target_grade_by_snapshot_kind": {k: dict(collections.Counter(r["grade"] for r in targets
                                                                          if r["version_kind"] == k))
                                              for k in sorted({r["version_kind"] or "" for r in targets})},
            "targets_named_early_not_in_latest_version": switched,
            "versions_before_disclosure_per_trial": dict(collections.Counter(
                min(r["n_versions_before"], 5) for r in (rs[0] for rs in trials.values())))}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--gate", type=Path, required=True)
    ap.add_argument("--snapshots", type=Path, help="a snapshot zip or folder")
    ap.add_argument("--meta", type=Path, action="append", default=[], help="ctgov_record_meta rows (re-parsed captures)")
    ap.add_argument("--input", type=Path, help="the batch's input (nct_id per line): trials without a version are counted")
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--summary", type=Path)
    ap.add_argument("--rules", action="store_true", help="apply ctgov_outcome_rules (exact_rule, meaning check)")
    ap.add_argument("--strict-completion", action="store_true",
                    help="plan = versions on or before the actual primary completion (and before disclosure)")
    ap.add_argument("--target-descriptions", type=Path,
                    help="results measure descriptions (ctgov_record_meta results --descriptions), read with --rules")
    x = ap.parse_args(argv)
    versions = load_versions(x.snapshots, x.meta)
    assigned = {r["nct_id"] for r in read_jsonl(x.input)} if x.input else None
    rows = list(check(read_jsonl(x.gate), versions, assigned, x.rules, load_descriptions(x.target_descriptions),
                      x.strict_completion))
    with (gzip.open if str(x.out).endswith(".gz") else open)(x.out, "wt", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    s = {"snapshots": str(x.snapshots.name) if x.snapshots else None, "meta": [m.name for m in x.meta], "rules": x.rules,
         "strict_completion": x.strict_completion,
         "trials_with_snapshots": len(versions),
         "distinct_versions": sum(len(v) for v in versions.values()),
         "duplicate_snapshots_collapsed": sum(v["duplicates"] for vs in versions.values() for v in vs),
         "assigned_trials": len(assigned) if assigned is not None else None, **summarize(rows)}
    if x.summary:
        x.summary.write_text(json.dumps(s, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(s, ensure_ascii=False))


if __name__ == "__main__":
    main()
