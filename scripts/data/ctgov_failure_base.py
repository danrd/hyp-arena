"""Pilot failure base for registry trials: why a completed trial failed, from registry fields only, and whether similar
trials disclosed before a trial was registered fail the same way. Rule: specs/data/ctgov-failure-base-2026-12-16.yaml.
No model calls.

    python -m scripts.data.ctgov_failure_base --labels labels.jsonl --status status.jsonl \
        --decisions ctgov-funnel-decisions-v4.jsonl.gz --meta meta-api_v2.jsonl.gz --meta meta-legacy-*.jsonl.gz \
        --out failure-base.jsonl --summary failure-base-summary.json
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import math
import re
from pathlib import Path

STOP_CLASSES = [   # first match wins; order matters (a futility stop often also mentions the sponsor)
    ("efficacy_or_futility", r"futil|lack of (efficacy|effect|benefit)|no (efficacy|benefit)|interim analys|efficacy|"
                             r"unlikely to (meet|achieve|show)|did not (meet|show)|ineffective|dsmb.*(recommend|stop)"),
    ("safety", r"safety|adverse|toxicit|side effect|death|harm"),
    ("drug_supply", r"shortage|drug supply|supply of|manufactur|unavailab|discontinued (production|manufacturing)"),
    ("recruitment", r"recruit|accrual|enrol|enrollment|enrolment|slow|participants? (were )?not|eligible|screen"),
    ("funding_or_sponsor", r"fund|sponsor|business|financ|company|commercial|strateg|portfolio|budget|priorit|"
                           r"acquisition|resource"),
    ("logistics_or_staff", r"investigator|staff|left the|relocat|site|logist|covid|pandemic"),
]
PRECISION_LOW = {"coarse", "underpowered_for_typical"}


def read_jsonl(p: Path) -> list[dict]:
    op = gzip.open if str(p).endswith(".gz") else open
    with op(p, "rt", encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


def stop_class(status: str | None, why: str | None) -> str | None:
    if (status or "").upper() not in ("TERMINATED", "SUSPENDED", "WITHDRAWN"):
        return None
    w = (why or "").lower()
    for name, rx in STOP_CLASSES:
        if re.search(rx, w):
            return name
    return "other" if w.strip() else "not_stated"


def attrition(flow: dict | None) -> float | None:
    """Share of participants who started the first period but did not complete it."""
    for per in (flow or {}).get("periods") or []:
        got = {}
        for m in per.get("milestones") or []:
            t = (m.get("type") or "").upper()
            if t in ("STARTED", "COMPLETED", "NOT COMPLETED"):
                try:
                    got[t] = sum(float(a.get("numSubjects") or 0) for a in m.get("achievements") or [])
                except ValueError:
                    pass
        if got.get("STARTED"):
            if "NOT COMPLETED" in got:
                return got["NOT COMPLETED"] / got["STARTED"]
            if "COMPLETED" in got:
                return max(0.0, 1 - got["COMPLETED"] / got["STARTED"])
        return None
    return None


def precision_class(n: int | None, arms, paired: bool) -> tuple[str | None, float | None]:
    """The method's own MDE classes (hyparena/scoring/v3_extra.py precision_diagnostic) from a planned total n."""
    if not n:
        return None, None
    arms = arms if isinstance(arms, int) and arms >= 2 else 2
    unit = n if paired else max(1, n // arms)
    if unit < 2:
        return None, None
    d80 = 2.80 * ((1 / math.sqrt(unit)) if paired else math.sqrt(2 / unit))
    c = "high" if d80 <= 0.35 else "moderate" if d80 <= 0.65 else "coarse" if d80 <= 1.0 else "underpowered_for_typical"
    return c, round(d80, 3)


def failure_mode(label: str, stop: str | None, enroll_ratio: float | None, attr: float | None,
                 precision: str | None) -> tuple[str, list[str]]:
    """Primary mode and all flags of one trial."""
    flags = []
    if stop:
        flags.append(f"stopped:{stop}")
    if enroll_ratio is not None and enroll_ratio < 0.8:
        flags.append("under_enrolled")
    if attr is not None and attr > 0.2:
        flags.append("high_attrition")
    if precision in PRECISION_LOW:
        flags.append("low_planned_precision")
    if label in ("effect", "effect_below_margin"):
        return "effect", flags
    if stop == "efficacy_or_futility":
        return "futility_stop", flags
    if label == "informative_null":
        return "premise_refuted", flags
    if label == "insufficient":
        if (stop and stop != "efficacy_or_futility") or "under_enrolled" in flags or "high_attrition" in flags:
            return "execution_failure", flags
        if "low_planned_precision" in flags:
            return "design_failure", flags
        return "insufficient_unexplained", flags
    return "unlabelled", flags


def planned_n(design: dict | None) -> int | None:
    v = (design or {}).get("enrollment")
    if isinstance(v, (int, float)):
        return int(v) or None
    m = re.search(r"(\d[\d,]*)", str(v or ""))
    return int(m.group(1).replace(",", "")) or None if m else None


def mesh_terms(st: dict, key: str) -> tuple[list[str], list[str]]:
    mod = ((st.get("derivedSection") or {}).get(key) or {})
    return [m.get("term") for m in mod.get("meshes") or [] if m.get("term")], \
           [m.get("term") for m in mod.get("ancestors") or [] if m.get("term")]


def dated_similarity(rows: list[dict], key: str, min_prior: int = 2) -> dict:
    """For each trial: similar trials (sharing a term in `key`) whose results were posted before this trial was first
    posted. Does a majority of insufficient outcomes among them flag this trial's insufficient outcome?"""
    idx = collections.defaultdict(list)
    for r in rows:
        for t in set(r.get(key) or []):
            idx[t].append(r)
    res = collections.Counter()
    for r in rows:
        if r["mode"] in ("unlabelled",) or not r.get("first_post"):
            continue
        prior = {p["nct_id"]: p for t in set(r.get(key) or []) for p in idx[t]
                 if p["nct_id"] != r["nct_id"] and p.get("results_post") and p["results_post"] < r["first_post"]
                 and p["mode"] != "unlabelled"}
        if len(prior) < min_prior:
            res["no_prior"] += 1
            continue
        share = sum(p["label"] == "insufficient" for p in prior.values()) / len(prior)
        group = "prior_mostly_insufficient" if share > 0.5 else "prior_mostly_decisive"
        res[f"{group}|n"] += 1
        res[f"{group}|insufficient"] += r["label"] == "insufficient"
    out = {"trials_with_prior": sum(v for k, v in res.items() if k.endswith("|n")), "no_prior": res["no_prior"]}
    for g in ("prior_mostly_insufficient", "prior_mostly_decisive"):
        n = res[f"{g}|n"]
        out[g] = {"trials": n, "insufficient": res[f"{g}|insufficient"],
                  "share_insufficient": round(res[f"{g}|insufficient"] / n, 3) if n else None}
    return out


def build(labels, status, decisions, metas) -> list[dict]:
    dec = {}
    for d in decisions:
        if d.get("decision") != "ready_for_model_acceptance":
            continue
        src = next(((s.get("evidence") or {}).get("version_source") for s in d.get("steps") or []
                    if s.get("step") == "snapshot"), "") or ""
        m = re.search(r"/web/(\d{14})", src)
        dec[d["nct_id"]] = {"ts": m.group(1) if m else None, "arms": (d.get("plan_meta") or {}).get("arms")}
    meta = {}
    for r in metas:
        k = r["nct_id"]
        if k in dec and r.get("timestamp") == dec[k]["ts"] and not r.get("parse_error"):
            meta[k] = r
    rows = []
    for L in labels:
        k = L["nct_id"]
        st = (status.get(k) or {})
        sm = ((st.get("protocolSection") or {}).get("statusModule") or {})
        ei = (((st.get("protocolSection") or {}).get("designModule") or {}).get("enrollmentInfo") or {})
        m = meta.get(k) or {}
        design = m.get("design") or {}
        pn = planned_n(design)
        an = ei.get("count") if (ei.get("type") or "").upper() == "ACTUAL" else None
        paired = "crossover" in str(design.get("intervention_model") or "").lower()
        pc, d80 = precision_class(pn, (dec.get(k) or {}).get("arms"), paired)
        ratio = round(an / pn, 3) if an is not None and pn else None
        attr = attrition((st.get("resultsSection") or {}).get("participantFlowModule"))
        stop = stop_class(sm.get("overallStatus"), sm.get("whyStopped"))
        mode, flags = failure_mode(L["label"], stop, ratio, attr, pc)
        ci, ca = mesh_terms(st, "conditionBrowseModule")
        ii, ia = mesh_terms(st, "interventionBrowseModule")
        rows.append({"nct_id": k, "label": L["label"], "mode": mode, "flags": flags, "status": sm.get("overallStatus"),
                     "why_stopped": sm.get("whyStopped"), "stop_class": stop, "planned_n": pn, "actual_n": an,
                     "enroll_ratio": ratio, "attrition": None if attr is None else round(attr, 3),
                     "precision_class": pc, "d80": d80,
                     "first_post": (sm.get("studyFirstPostDateStruct") or {}).get("date"),
                     "results_post": (sm.get("resultsFirstPostDateStruct") or {}).get("date"),
                     "condition_mesh": ci, "condition_ancestors": ca, "intervention_mesh": ii,
                     "intervention_ancestors": ia,
                     "pair_terms": [f"{i}|{c}" for i in ii for c in ci]})
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--labels", type=Path, required=True)
    ap.add_argument("--status", type=Path, required=True)
    ap.add_argument("--decisions", type=Path, required=True)
    ap.add_argument("--meta", type=Path, action="append", default=[])
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--summary", type=Path, required=True)
    a = ap.parse_args()
    status = {r["nct_id"]: r.get("st") or {} for r in read_jsonl(a.status) if not r.get("error")}
    metas = [r for p in a.meta for r in read_jsonl(p)]
    rows = build(read_jsonl(a.labels), status, read_jsonl(a.decisions), metas)
    with open(a.out, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False) + "\n")
    c = lambda f: dict(collections.Counter(f(r) for r in rows if f(r) is not None).most_common())
    summary = {
        "rule": "ctgov-failure-base pilot 2026-12-16", "trials": len(rows), "with_status": sum(r["status"] is not None for r in rows),
        "mode": c(lambda r: r["mode"]),
        "flags": dict(collections.Counter(f for r in rows for f in r["flags"]).most_common()),
        "status": c(lambda r: r["status"]), "stop_class": c(lambda r: r["stop_class"]),
        "flags_by_mode": {m: dict(collections.Counter(f for r in rows if r["mode"] == m for f in r["flags"]).most_common())
                          for m in sorted({r["mode"] for r in rows})},
        "top_condition_ancestors_by_mode": {},
        "dated_similarity": {k: dated_similarity(rows, k) for k in
                             ("pair_terms", "intervention_mesh", "condition_mesh", "condition_ancestors")},
    }
    anc = collections.defaultdict(collections.Counter)
    for r in rows:
        for t in set(r["condition_ancestors"]):
            anc[t][r["mode"]] += 1
    big = sorted(anc, key=lambda t: -sum(anc[t].values()))[:15]
    summary["top_condition_ancestors_by_mode"] = {t: dict(anc[t].most_common()) for t in big}
    a.summary.write_text(json.dumps(summary, ensure_ascii=False, indent=1))
    print(json.dumps({k: summary[k] for k in ("trials", "with_status", "mode", "stop_class")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
