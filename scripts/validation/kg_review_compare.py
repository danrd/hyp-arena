"""Row-level comparison of full-text paper readings (longevity-kg skeleton replies): precision, recall and errors.

Spec: specs/reading/blind-review-standard-2026-12-12.yaml. Free and deterministic (no model calls).
Add --evidence to either command for paper-evidence-1 on new, hash-bound tasks.

    python -m scripts.validation.kg_review_compare score --task T.task.json --reference REF.reply.json \
        --candidate CAND.reply.json [--candidate ...] --out report.json [--md report.md]
    python -m scripts.validation.kg_review_compare agree --task T.task.json --a A.reply.json --b B.reply.json --out agree.json

A result row is one outcome x contrast (index arm vs comparator arm) x time point x stratum. Rows of two readings are
paired by a score over: overlap of the quoted source spans, outcome name, the contrast (arms are matched by their
labels and doses, and by the rows of both readings that quote the same passage, since each reading numbers arms
on its own), time point and stratum. Pairing is one-to-one and
greedy by score; a candidate row that pairs with an already paired reference row as well as its partner is a duplicate,
not a false positive. Unpaired candidate rows are not errors yet: they go to adjudication, because a blind reference
can miss results too.

Field errors on paired rows (spec `error_classes`): critical = opposite direction, effect vs null with the opposite
significance, significant vs not significant, index and comparator swapped, a number in effect_reported that is absent
from the source text; minor = time point, stratum, comparison type, another comparator for the same index arm, not_tested vs a test
result, outcome naming.
The report never prints source text beyond the quotes the readings themselves contain; it belongs with the private
data (longevity-kg), not in this repository.
"""
from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from pathlib import Path

SPACE = r"[\s   ]+"
STOP = {"the", "of", "in", "and", "a", "an", "to", "at", "on", "for", "by", "with", "vs", "versus", "no", "group",
        "groups", "worms", "mice", "rats", "flies", "animals", "treated", "treatment", "control", "mean", "rate"}
EFFECT = {"increase", "decrease"}
PAIR_THRESHOLD = 0.45
CONTROL = re.compile(r"\b(control|untreated|vehicle|placebo|sham|alone|empty[\s\-]+vector|l4440)\b")   # empty-vector RNAi is the RNAi control
VOTE_BELOW = 0.34   # arms whose best label similarity is below this are mapped with row votes as well


# ---------- normalisation ----------

def norm(s) -> str:
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


SYNONYMS = {"log-rank": "survival", "logrank": "survival", "kaplan-meier": "survival", "kaplan": "survival",
            "meier": "survival", "curves": "survival", "curve": "survival", "km": "survival",
            "median": "median", "50th": "median", "percentile": "median",
            "maximal": "max", "maximum": "max", "max": "max"}


def tokens(s) -> set[str]:
    raw = re.findall(r"[a-z0-9][a-z0-9\-\.]*", norm(s).replace("μ", "u"))
    return {SYNONYMS.get(t, t) for t in raw if t not in STOP}


def jaccard(a: set, b: set) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def name_sim(a: set, b: set) -> float:
    """Outcome name similarity: Jaccard, or 0.8 x containment when one name is a short form of the other."""
    if not a or not b:
        return 0.0
    return max(jaccard(a, b), 0.8 * len(a & b) / min(len(a), len(b)))


def numbers(s) -> list[str]:
    return re.findall(r"\d+(?:\.\d+)?", str(s or ""))


def time_key(s) -> frozenset:
    """Time points compared by the numbers they name ('Day 3' == 'D3' == 'day-3'); words only when no number."""
    ns = numbers(s)
    return frozenset(ns) if ns else frozenset(tokens(s))


def span(text: str, quote: str) -> tuple[int, int] | None:
    """Character span of a verbatim quote in the source (spaces may differ in kind, not in place)."""
    if not quote:
        return None
    i = text.find(quote)
    if i >= 0:
        return i, i + len(quote)
    parts = [re.escape(p) for p in re.split(r"\s+", quote.strip()) if p]
    m = re.search(SPACE.join(parts), text) if parts else None
    return (m.start(), m.end()) if m else None


def overlap(a, b) -> float:
    if not a or not b:
        return 0.0
    inter = min(a[1], b[1]) - max(a[0], b[0])
    return max(0.0, inter) / min(a[1] - a[0], b[1] - b[0])


# ---------- reading model ----------

class Reading:
    def __init__(self, reply: dict, text: str, label: str, *, task=None):
        self.evidence = None
        if task is not None:
            from hyparena.normalization.reading_evidence import audit
            if text != task["text"]:
                raise ValueError("Comparison text differs from task")
            self.evidence = audit(task, reply)
            checks = {(e["id"], e["field"]): e for e in self.evidence["entries"] if e["kind"] == "results"}
        sk = reply.get("skeleton", reply)
        self.label = label
        self.arms = {a["id"]: a for a in sk.get("arms", [])}
        self.studies = {st["id"]: st for st in sk.get("studies", [])}
        self.outcomes = {o["id"]: o for o in sk.get("outcomes", [])}
        self.rows = []
        for r in sk.get("results", []):
            if r.get("quote_role", "finding") != "finding":
                continue
            arm_ids = list(r.get("arm_ids") or [])
            index = r.get("index_arm_id") or (arm_ids[0] if arm_ids else None)
            comps = [a for a in arm_ids if a != index]
            o = self.outcomes.get(r.get("outcome_id"), {})
            self.rows.append({
                "id": r["id"], "raw": r, "span": span(text, r.get("quote", "")) if task is None else None,
                "outcome": " ".join(filter(None, [o.get("name"), o.get("measure")])) or r.get("outcome_id", ""),
                "outcome_name": o.get("name") or "", "endpoint": o.get("endpoint") or "unknown",
                "index": index, "comparator": comps[0] if comps else None,
                "time": time_key(r.get("time_point")), "time_raw": r.get("time_point"),
                "stratum": (r.get("stratum") or "all", norm(r.get("stratum_value"))),
                "direction": r.get("direction"), "significance": r.get("significance"),
                "comparison": r.get("comparison"), "location": r.get("location") or "unknown",
                "effect": r.get("effect_reported"),
            })

            if self.evidence is not None:
                bound = checks[r["id"], "quote"]
                current = self.rows[-1]
                current["span"] = (bound["start"], bound["end"]) if bound["status"] == "local" else None
                current["absent_token"] = checks.get((r["id"], "effect_reported"), {}).get("absent_token", False)

    def arm_text(self, arm_id) -> str:
        a = self.arms.get(arm_id) or {}
        dose = a.get("dose") or ""
        if re.match(r"^\s*0(\.0+)?(?![\d.,])", dose):   # a zero dose is the control, not a dose (0.5 mM is a dose)
            dose = ""
        parts = [(a.get("intervention") or {}).get("label"), a.get("name"), dose, a.get("regimen"),
                 " ".join(a.get("co_interventions") or [])]
        return " ".join(filter(None, parts))


def arm_tokens(text: str) -> set[str]:
    """Arm description tokens; a word negated by no/without/untreated/vehicle is dropped ('no metformin' = control)."""
    text = re.sub(r"\b(no|without)\s+[^,;|+()]+", " ", norm(text))   # 'no chicoric acid', 'no ZnO NPs': the whole phrase
    text = re.sub(r"\b(untreated|non-treated|vehicle)\s+[\w\-]+", " ", text)
    text = re.sub(r"[()\[\]]|::|[Δδ]", " ", text)   # daf-16(mu86), DAF-16::GFP and Δdaf-16 all share daf-16
    text = re.sub(r"\bempty[\s\-]+vector\b", "emptyvector", text)   # 'empty vector' = 'empty-vector' (RNAi control)
    return tokens(text) - {"rnai", "activated", "uprmt", "uprer", "wild", "type", "wild-type", "fed"}


def study_map(ref: Reading, cand: Reading) -> dict:
    """Candidate study -> reference study by design, then context words (species, strain, population, system)."""
    def ctx(st):
        c = st.get("context") or {}
        return tokens(" ".join(str(c.get(k) or "") for k in ("species", "strain", "population", "system")))
    out = {}
    for cid, cs in cand.studies.items():
        best = max(((float(cs.get("design") == rs.get("design")) + jaccard(ctx(cs), ctx(rs)), rid)
                    for rid, rs in ref.studies.items()), default=(0.0, None))
        out[cid] = best[1]
    return out


def arm_map(ref: Reading, cand: Reading) -> dict[str, tuple[str, float]]:
    """Candidate arm -> reference arm within the mapped study: one-to-one greedy by token similarity plus votes of rows
    quoting the same passage, then leftovers to a free reference arm, then to their best match."""
    smap = study_map(ref, cand)
    rt = {rid: arm_tokens(ref.arm_text(rid)) for rid in ref.arms}
    ct = {cid: arm_tokens(cand.arm_text(cid)) for cid in cand.arms}

    def same_study(c, r):
        cs, rs = cand.arms[c].get("study_id"), ref.arms[r].get("study_id")
        return not smap or cs not in smap or smap[cs] is None or smap[cs] == rs

    # rows of both readings that quote the same passage about a similar outcome vote for their arms being the same
    # arms: labels alone fail when one reading names an arm "PM 30 mg/mL" and the other "N2, OP50 plus paramylon".
    # A candidate row that matches k reference rows (one sentence about several groups) gives each a 1/k vote.
    votes: dict[str, Counter] = defaultdict(Counter)
    comp_votes: dict[str, Counter] = defaultdict(Counter)
    j = lambda x, y: jaccard(ct.get(x, set()), rt.get(y, set()))
    for c in cand.rows:
        hits = [r for r in ref.rows if overlap(r["span"], c["span"]) >= 0.5
                and name_sim(tokens(r["outcome_name"]), tokens(c["outcome_name"])) >= 0.3]
        for r in hits:
            w = 1.0 / len(hits)
            # only the index arm votes: two readings of one sentence often pick different comparators (combination
            # vs control in one, vs a single agent in the other), but rarely a different treated arm
            ci, cc, ri, rc = c["index"], c["comparator"], r["index"], r["comparator"]
            if cc and rc and j(ci, rc) + j(cc, ri) > j(ci, ri) + j(cc, rc) + 0.3:   # clearly reversed contrast
                ri, rc = rc, ri
            if ci and ri:
                votes[ci][ri] += w
            if cc and rc:   # used only for an arm nothing else places (a control labelled just "control")
                comp_votes[cc][rc] += w
    label_best = {c: max((j(c, r) for r in rt), default=0.0) for c in ct}

    def sim(c, r):
        # votes only settle arms without a clear label match: a clear label is not overruled by noisy votes
        total, ctotal = sum(votes[c].values()), sum(comp_votes[c].values())
        tie = 0.01 * comp_votes[c][r] / ctotal if ctotal else 0.0   # comparator votes only break ties
        if label_best[c] >= VOTE_BELOW or not total:
            return j(c, r) + tie
        return j(c, r) + 0.5 * votes[c][r] / total + tie

    def is_ctl(reading, a):
        """Named a control by its own label (not by a co-intervention), and not a combination ('control RNAi + PM')."""
        arm = reading.arms.get(a) or {}
        label = norm(" ".join(filter(None, [(arm.get("intervention") or {}).get("label"), arm.get("name")])))
        return bool(CONTROL.search(label)) and not re.search(r"\+|\bplus\b", label)
    ctl_studies = {ref.arms[r].get("study_id") for r in rt if is_ctl(ref, r)}

    def allowed(c, r):   # an arm named a control maps only onto a control arm, when its study has one
        if not same_study(c, r):
            return False
        if is_ctl(cand, c) and ref.arms[r].get("study_id") in ctl_studies:
            return is_ctl(ref, r)
        return True

    sims = sorted(((sim(c, r), c, r) for c in ct for r in rt if allowed(c, r)),
                  key=lambda x: (-x[0], x[1], x[2]))
    out, used = {}, set()
    best = defaultdict(float)
    for s, c, r in sims:
        best[c] = max(best[c], s)
    for s, c, r in sims:   # one-to-one, but not onto an arm much worse than the best one: a reading that splits an
        # arm (FUdR at day 2 and FUdR at day 10 as two arms) maps both parts onto it below
        if c not in out and r not in used and s > 0 and s >= 0.5 * best[c]:
            out[c] = (r, s); used.add(r)
    for c in sorted(ct):   # an arm without any shared word or vote: where it stands as comparator in the same rows
        if c not in out and best[c] == 0:
            rs = [r for r in comp_votes[c] if allowed(c, r)]
            if rs:
                r = max(rs, key=lambda x: (comp_votes[c][x], x))
                out[c] = (r, 0.0); used.add(r)
    for c in sorted(ct):   # otherwise a free arm first (a control arm to a free control arm)
        if c not in out and best[c] == 0:
            rs = [r for r in sorted(rt) if r not in used and allowed(c, r)]
            if rs:
                out[c] = (rs[0], 0.0); used.add(rs[0])
    for s, c, r in sims:
        if c not in out:
            out[c] = (r, s)
    return out


def collapsed(c, amap) -> bool:
    """Both arms of a candidate row map onto one reference arm: the candidate split one group into arms (e.g. by age)
    and the row is that group's change over time, a within-group row in the reference's terms."""
    return bool(c["comparator"]) and amap.get(c["comparator"], (None, 0))[0] == amap.get(c["index"], (None, 1))[0]


def contrast_score(r, c, amap) -> tuple[float, bool]:
    """1 when both arms map onto the reference contrast, 0.5 for one arm; second value: index/comparator swapped."""
    ci = amap.get(c["index"], (None, 0))[0]
    cc = amap.get(c["comparator"], (None, 0))[0] if c["comparator"] and not collapsed(c, amap) else None
    if ci == r["index"] and (cc == r["comparator"] or (cc is None and r["comparator"] is None)):
        return 1.0, False
    if r["comparator"] and ci == r["comparator"] and cc == r["index"]:
        return 1.0, True
    if ci == r["index"] or (cc and cc == r["comparator"]):
        return 0.5, False
    return 0.0, False


def pair_score(r, c, amap) -> tuple[float, bool, bool]:
    """Pairing score, whether the contrast is swapped, and whether c restates r (same contrast, time and stratum, a
    similar outcome) so that a second such candidate row is the same result written twice."""
    ov = overlap(r["span"], c["span"])
    os_ = max(name_sim(tokens(r["outcome"]), tokens(c["outcome"])), name_sim(tokens(r["outcome_name"]), tokens(c["outcome_name"])))
    cs, swapped = contrast_score(r, c, amap)
    if cs == 1.0 and r["endpoint"] == c["endpoint"] != "unknown":   # same contrast and endpoint, other wording
        os_ = max(os_, 0.5)
    tm = 1.0 if r["time"] == c["time"] else (0.5 if (not r["time"] or not c["time"]) else 0.0)
    st = 1.0 if r["stratum"] == c["stratum"] else (0.5 if "all" in (r["stratum"][0], c["stratum"][0]) else 0.0)
    if (ov == 0 and os_ < 0.2) or tm == 0.0 or st == 0.0:   # another time point or stratum is another result row
        return 0.0, swapped, False
    # a candidate row without a time point that restates per-time rows of the same contrast is a summary of them
    restates = cs == 1.0 and (tm == 1.0 or not c["time"]) and st == 1.0 and os_ >= 0.3
    return 0.30 * ov + 0.30 * os_ + 0.25 * cs + 0.10 * tm + 0.05 * st, swapped, restates


# ---------- field comparison ----------

def field_errors(r, c, swapped, text, amap=None) -> list[dict]:
    errs = []
    if amap is not None and not swapped and r["comparator"] and c["comparator"] and not collapsed(c, amap) \
            and amap.get(c["index"], (None, 0))[0] == r["index"] and amap.get(c["comparator"], (None, 0))[0] != r["comparator"]:
        errs.append({"class": "minor", "type": "comparator_other", "ref": r["comparator"], "cand": c["comparator"]})
    rd, cd, rs, cs = r["direction"], c["direction"], r["significance"], c["significance"]
    if rd in EFFECT and cd in EFFECT and rd != cd:
        errs.append({"class": "critical", "type": "direction_opposite", "ref": rd, "cand": cd})
    elif {rd, cd} & EFFECT and "no_effect" in (rd, cd) and {rs, cs} == {"significant", "not_significant"}:
        errs.append({"class": "critical", "type": "effect_vs_null", "ref": f"{rd}/{rs}", "cand": f"{cd}/{cs}"})
    elif rd and not cd:
        errs.append({"class": "minor", "type": "direction_missing", "ref": rd})
    elif rd == "no_effect" and cd in EFFECT:   # spec: a result without a significant test is no_effect, not its sign
        errs.append({"class": "minor", "type": "direction_given_for_null", "ref": rd, "cand": cd})
    elif rd != cd:
        errs.append({"class": "minor", "type": "direction_other", "ref": rd, "cand": cd})
    if {rs, cs} == {"significant", "not_significant"} and not any(e["type"] == "effect_vs_null" for e in errs):
        errs.append({"class": "critical", "type": "significance_flip", "ref": rs, "cand": cs})
    elif rs and not cs:
        errs.append({"class": "minor", "type": "significance_missing", "ref": rs})
    elif rs != cs:
        errs.append({"class": "minor", "type": "not_tested_vs_test", "ref": rs, "cand": cs})
    if swapped:   # the candidate wrote the contrast the other way round
        flip = {"increase": "decrease", "decrease": "increase"}
        errs = [e for e in errs if e["type"] not in ("direction_opposite", "direction_other")]
        if rd in EFFECT and cd in EFFECT and cd == rd:
            errs.append({"class": "critical", "type": "arms_swapped", "ref": rd, "cand": cd})
        else:
            errs.append({"class": "minor", "type": "contrast_reversed", "ref": rd, "cand": flip.get(cd, cd)})
    if "absent_token" in c:
        if c["absent_token"]:
            errs.append({"class": "critical", "type": "number_not_in_source"})
    else:  # Frozen v1 comparisons
        flat = re.sub(r"[\s   ]", "", text)
        bad = [n for n in numbers(c["effect"]) if n not in flat]
        if bad:
            errs.append({"class": "critical", "type": "number_not_in_source", "cand": bad})
    if r["time"] != c["time"] and r["time"] and c["time"]:
        errs.append({"class": "minor", "type": "time_point", "ref": r["time_raw"], "cand": c["time_raw"]})
    if r["stratum"] != c["stratum"]:
        errs.append({"class": "minor", "type": "stratum", "ref": list(r["stratum"]), "cand": list(c["stratum"])})
    if r["comparison"] and c["comparison"] and r["comparison"] != c["comparison"] \
            and not (amap is not None and collapsed(c, amap) and r["comparison"] == "within_group"):
        errs.append({"class": "minor", "type": "comparison_type", "ref": r["comparison"], "cand": c["comparison"]})
    return errs


# ---------- pairing ----------

def descriptive(row) -> bool:
    """A single-arm value with no contrast and no direction (e.g. one group's mean lifespan): arm statistics, not a
    result row (spec: unit_of_result). Counted and listed, never paired or scored."""
    return row["comparator"] is None and row["direction"] in (None, "unclear") and row["comparison"] != "within_group"


def pair(ref: Reading, cand: Reading):
    amap = arm_map(ref, cand)
    R = [r for r in ref.rows if not descriptive(r)]
    C = [c for c in cand.rows if not descriptive(c)]
    scored = []
    for r in R:
        for c in C:
            s, sw, rs = pair_score(r, c, amap)
            if s >= PAIR_THRESHOLD:
                scored.append((s, r["id"], c["id"], sw, rs))
    scored.sort(key=lambda x: (-x[0], x[1], x[2]))
    used_r, used_c, pairs, dup = set(), set(), [], []
    for s, rid, cid, sw, rs in scored:
        if rid not in used_r and cid not in used_c:
            used_r.add(rid); used_c.add(cid); pairs.append((rid, cid, s, sw))
    for s, rid, cid, sw, rs in scored:   # the same result written twice (e.g. once from the text, once from the table)
        if cid not in used_c and rid in used_r and (rs or s >= PAIR_THRESHOLD + 0.2):
            used_c.add(cid); dup.append((rid, cid, s))
    merged = []   # a reference row covered only by a candidate row already paired with another reference row
    rows_r, rows_c = {r["id"]: r for r in R}, {c["id"]: c for c in C}
    for s, rid, cid, sw, rs in scored:
        if rid not in used_r and cid in used_c and rid not in {m[0] for m in merged} \
                and merge_ok(rows_r[rid], rows_c[cid], amap, sw):
            merged.append((rid, cid, s))
    return pairs, dup, merged, amap


def merge_ok(r, c, amap, swapped) -> bool:
    """A coarser candidate row covers a reference row only if it names no other comparator and does not contradict
    its direction: a row 'combination vs control, decrease' does not cover 'combination vs drug alone, increase'; nor
    a row from another passage about another outcome (Akt phosphorylation does not cover LKB1 phosphorylation)."""
    if overlap(r["span"], c["span"]) == 0 and max(name_sim(tokens(r["outcome"]), tokens(c["outcome"])),
                                                  name_sim(tokens(r["outcome_name"]), tokens(c["outcome_name"]))) < 0.5:
        return False
    if c["comparator"] and r["comparator"]:
        cc, ci = amap.get(c["comparator"], (None, 0))[0], amap.get(c["index"], (None, 0))[0]
        if cc != r["comparator"] and not (swapped and ci == r["comparator"]):
            return False
    rd, cd = r["direction"], c["direction"]
    if swapped:
        cd = {"increase": "decrease", "decrease": "increase"}.get(cd, cd)
    return not (rd and cd and rd != cd and "unclear" not in (rd, cd))


def strata(row) -> dict:
    return {"location": row["location"], "result": "null" if row["direction"] == "no_effect" else
            ("effect" if row["direction"] in EFFECT else "unclear"), "endpoint": row["endpoint"]}


def score(text: str, ref: Reading, cand: Reading) -> dict:
    if (ref.evidence is None) != (cand.evidence is None) or (
            ref.evidence and ref.evidence["task_id"] != cand.evidence["task_id"]):
        raise ValueError("Both readings must use the same task and evidence rules")
    pairs, dup, merged, amap = pair(ref, cand)
    R = {r["id"]: r for r in ref.rows if not descriptive(r)}
    C = {c["id"]: c for c in cand.rows if not descriptive(c)}
    desc = [c["id"] for c in cand.rows if descriptive(c)]
    paired_r = {p[0] for p in pairs}
    merged_r = {m[0] for m in merged}
    paired_c = {p[1] for p in pairs} | {d[1] for d in dup}
    details, err_count, rows_with_critical = [], Counter(), 0
    for rid, cid, s, sw in pairs:
        errs = field_errors(R[rid], C[cid], sw, text, amap)
        err_count.update(f"{e['class']}:{e['type']}" for e in errs)
        rows_with_critical += any(e["class"] == "critical" for e in errs)
        details.append({"ref": rid, "cand": cid, "score": round(s, 3), "errors": errs})
    by = defaultdict(lambda: [0, 0, 0])
    for r in R.values():
        for k, v in strata(r).items():
            by[f"{k}={v}"][2] += 1
            by[f"{k}={v}"][0] += r["id"] in paired_r
            by[f"{k}={v}"][1] += r["id"] in paired_r or r["id"] in merged_r
    n_c = len(C) - len(dup)
    nr = len(R)
    return {
        **({"evidence": {"reference": ref.evidence, "candidate": cand.evidence}} if ref.evidence else {}),
        "reference": ref.label, "candidate": cand.label,
        "reference_rows": nr, "candidate_rows": len(cand.rows), "candidate_descriptive_rows": len(desc),
        "paired": len(pairs), "duplicates": len(dup), "merged": len(merged),
        "recall": round(len(pairs) / nr, 4) if nr else None,
        "recall_with_merged": round((len(pairs) + len(merged)) / nr, 4) if nr else None,
        "precision_upper": round(len(pairs) / n_c, 4) if n_c else None,
        "rows_with_critical_error": rows_with_critical,
        "critical_error_rate": round(rows_with_critical / len(pairs), 4) if pairs else None,
        "errors": dict(sorted(err_count.items())),
        "recall_by_stratum": {k: {"paired": a, "with_merged": b, "total": t, "recall": round(a / t, 4)}
                              for k, (a, b, t) in sorted(by.items())},
        "missed_reference_rows": [{"id": r["id"], "outcome": r["outcome_name"], "time": r["time_raw"],
                                   "location": r["location"], "direction": r["direction"]}
                                  for r in R.values() if r["id"] not in paired_r and r["id"] not in merged_r],
        "merged_detail": [{"ref": a, "into_cand": b, "score": round(s, 3)} for a, b, s in merged],
        "unpaired_candidate_rows": [{"id": c["id"], "outcome": c["outcome_name"], "time": c["time_raw"],
                                     "direction": c["direction"], "quote": c["raw"].get("quote", "")[:300]}
                                    for c in C.values() if c["id"] not in paired_c],
        "descriptive_candidate_rows": desc,
        "duplicates_detail": [{"ref": a, "cand": b, "score": round(s, 3)} for a, b, s in dup],
        "unquoted_candidate_rows": [c["id"] for c in cand.rows if c["span"] is None],
        "arm_map": {k: {"ref_arm": v[0], "similarity": round(v[1], 3)} for k, v in amap.items()},
        "pairs": details,
    }


def kappa(pairs_labels: list[tuple[str, str]]) -> float | None:
    n = len(pairs_labels)
    if not n:
        return None
    po = sum(a == b for a, b in pairs_labels) / n
    ca, cb = Counter(a for a, _ in pairs_labels), Counter(b for _, b in pairs_labels)
    pe = sum(ca[k] * cb[k] for k in set(ca) | set(cb)) / n / n
    return round((po - pe) / (1 - pe), 4) if pe < 1 else 1.0


def agree(text: str, a: Reading, b: Reading) -> dict:
    ab, ba = score(text, a, b), score(text, b, a)
    A = {r["id"]: r for r in a.rows}
    B = {r["id"]: r for r in b.rows}
    pl = [(A[p["ref"]], B[p["cand"]]) for p in ab["pairs"]]
    return {
        **({"evidence": {"a": a.evidence, "b": b.evidence}} if a.evidence else {}),
        "a": a.label, "b": b.label, "rows_a": len(a.rows), "rows_b": len(b.rows), "paired": ab["paired"],
        "share_of_a_found_by_b": ab["recall"], "share_of_b_found_by_a": ba["recall"],
        "kappa_direction": kappa([(x["direction"], y["direction"]) for x, y in pl]),
        "kappa_significance": kappa([(x["significance"], y["significance"]) for x, y in pl]),
        "critical_disagreements": [p for p in ab["pairs"] if any(e["class"] == "critical" for e in p["errors"])],
        "only_in_a": ab["missed_reference_rows"], "only_in_b": ab["unpaired_candidate_rows"],
    }


def markdown(rep: dict) -> str:
    lines = [f"# {rep['candidate']} против {rep['reference']}", "",
             f"- строк в эталоне: {rep['reference_rows']}, у разметчика: {rep['candidate_rows']} (описательных без контраста: {rep['candidate_descriptive_rows']}, дублей: {rep['duplicates']})",
             f"- полнота: **{rep['recall']}**; с учётом строк, слитых у разметчика в одну: {rep['recall_with_merged']} (слито: {rep['merged']})",
             f"- точность, верхняя оценка до разбора непарных строк: **{rep['precision_upper']}**",
             f"- строк с критической ошибкой среди парных: {rep['rows_with_critical_error']} ({rep['critical_error_rate']})", "",
             "| ошибка | число |", "|---|---:|"]
    lines += [f"| {k} | {v} |" for k, v in rep["errors"].items()] or ["| — | 0 |"]
    lines += ["", "| слой | найдено | со слитыми | всего | полнота |", "|---|---:|---:|---:|---:|"]
    lines += [f"| {k} | {v['paired']} | {v['with_merged']} | {v['total']} | {v['recall']} |" for k, v in rep["recall_by_stratum"].items()]
    if "evidence" in rep:
        audit = rep["evidence"]["candidate"]
        lines += ["", f"## {audit['version']}", "", json.dumps(audit["summary"], sort_keys=True)]
    return "\n".join(lines) + "\n"


def load(path: Path) -> dict:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("score")
    s.add_argument("--task", type=Path, required=True); s.add_argument("--reference", type=Path, required=True)
    s.add_argument("--candidate", type=Path, action="append", required=True)
    s.add_argument("--out", type=Path, required=True); s.add_argument("--md", type=Path)
    g = sub.add_parser("agree")
    g.add_argument("--task", type=Path, required=True); g.add_argument("--a", type=Path, required=True)
    g.add_argument("--b", type=Path, required=True); g.add_argument("--out", type=Path, required=True)
    for command in (s, g):
        command.add_argument("--evidence", action="store_true", help="Use paper-evidence-1 for new tasks")
    x = ap.parse_args(argv)
    task = load(x.task)
    text = task["text"]

    def read(path):
        return Reading(load(path), text, path.name, task=task if x.evidence else None)

    if x.cmd == "score":
        ref = read(x.reference)
        reps = [score(text, ref, read(c)) for c in x.candidate]
        x.out.write_text(json.dumps(reps if len(reps) > 1 else reps[0], ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        if x.md:
            x.md.write_text("\n".join(markdown(r) for r in reps), encoding="utf-8")
        for r in reps:
            if x.evidence:
                print(json.dumps({"candidate": r["candidate"], "version": r["evidence"]["candidate"]["version"],
                                  **r["evidence"]["candidate"]["summary"]}))
            print(json.dumps({k: r[k] for k in ("candidate", "reference_rows", "candidate_rows", "candidate_descriptive_rows",
                                                  "paired", "duplicates", "merged", "recall", "recall_with_merged",
                                                  "precision_upper", "rows_with_critical_error")}))
    else:
        rep = agree(text, read(x.a), read(x.b))
        x.out.write_text(json.dumps(rep, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        print(json.dumps({k: rep[k] for k in ("rows_a", "rows_b", "paired", "share_of_a_found_by_b", "share_of_b_found_by_a",
                                              "kappa_direction", "kappa_significance")}))


if __name__ == "__main__":
    main()
