"""Registry plan versions from AACT flat-file snapshots, as ctgov_record_meta rows for ctgov_version_match --meta.

    python -m scripts.data.ctgov_aact_versions --extract DIR --snapshots snapshot-list.json --out aact-meta.jsonl.gz

AACT (aact.ctti-clinicaltrials.org) keeps a copy of the whole registry database per month since 2017 (one per month
in the yearly archive, plus the last 30 days). A snapshot dated D holds every record as the registry served it on D, so
for a trial whose results were disclosed after D it is a dated plan version, the same evidence as an archived page.

Input: DIR/<YYYY-MM-DD>.jsonl.gz, one file per snapshot, a row per table row kept for the trials of interest:
    {"t": table, "h": header fields, "v": values, "ok": len(v) == len(h)}
for the tables design_outcomes, design_groups, design_group_interventions, interventions, eligibilities, designs
(the pipe-delimited flat files split on "|"; ok is false when a text field itself contains "|").
--snapshots: [[date, id], ...] of the AACT snapshot pages, for the source link.

Output: one row per (trial, snapshot) with kind "aact_snapshot", public_date = snapshot date, timestamp
YYYYMMDD000000 and source ".../snapshots/flat/<id>#aact=<timestamp>"; primary, secondary and other outcomes (measure,
timeFrame, description; time_frame_missing when the plan gives none), arms with their interventions, interventions,
eligibility and design. A trial whose outcome rows are ambiguous (ok false) gets parse_error instead of outcomes, so no
version is built from a guessed split; ambiguous rows of other tables are dropped and counted.

Text: the flat files write a line break as "~" and may quote a field; every "~" becomes a line break except one that
reads "about": at the start or after a space or bracket and before a digit ("~6 months", "(~20 mg)").
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import re
from pathlib import Path

BASE = "https://aact.ctti-clinicaltrials.org/snapshots/flat"
TABLES = ("design_outcomes", "design_groups", "design_group_interventions", "interventions", "eligibilities", "designs")


def clean(s: str | None) -> str | None:
    if s is None:
        return None
    if len(s) >= 2 and s[0] == '"' and s[-1] == '"':
        s = s[1:-1].replace('""', '"')
    s = re.sub(r"~", lambda m: "~" if _approx(s, m.start()) else "\n", s)
    s = s.strip()
    return s or None


def _approx(s: str, i: int) -> bool:
    """'~' meaning 'about': at the start or after a space or bracket, and before a digit ("~6 months", "(~20 mg)")."""
    return (i == 0 or s[i - 1] in " ([") and i + 1 < len(s) and s[i + 1].isdigit()


def code(s: str | None) -> str | None:
    """'Active Comparator' / 'ACTIVE_COMPARATOR' / 'Non-Randomized' -> 'ACTIVE_COMPARATOR' / 'NON_RANDOMIZED'."""
    s = clean(s)
    return re.sub(r"[\s\-/]+", "_", s.strip()).upper() if s else None


def label(s: str | None) -> str | None:
    """intervention type as the record page shows it: 'DIETARY_SUPPLEMENT' / 'Dietary Supplement' -> 'Dietary Supplement'."""
    s = clean(s)
    return s.replace("_", " ").title() if s else None


def rows_by_trial(path: Path) -> tuple[dict, collections.Counter]:
    by = collections.defaultdict(lambda: collections.defaultdict(list))
    bad = collections.Counter()
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            r = json.loads(line)
            rec = dict(zip(r["h"], r["v"]))
            nct = rec.get("nct_id")
            if not r.get("ok"):
                bad[r["t"]] += 1
                rec = {"_ambiguous": True, "nct_id": nct}
            by[nct][r["t"]].append(rec)
    return by, bad


def build(nct: str, tables: dict, date: str, sid: int | None) -> dict:
    ts = date.replace("-", "") + "000000"
    out = {"nct_id": nct, "timestamp": ts, "public_date": date, "kind": "aact_snapshot", "before_disclosure": None,
           "source": f"{BASE}/{sid}#aact={ts}" if sid is not None else f"aact:{date}#aact={ts}"}
    outs = tables.get("design_outcomes") or []
    if any(o.get("_ambiguous") for o in outs):
        out["parse_error"] = "aact_outcome_row_ambiguous"
        return out
    by_type = collections.defaultdict(list)
    for o in sorted(outs, key=lambda o: int(o.get("id") or 0)):
        tf = clean(o.get("time_frame"))
        item = {"measure": clean(o.get("measure")), "timeFrame": tf, "description": clean(o.get("description"))}
        if tf is None:
            item["time_frame_missing"] = True
        by_type[(o.get("outcome_type") or "").strip().lower()].append(item)
    out["primary_outcomes"] = by_type.get("primary", [])
    out["secondary_outcomes"] = by_type.get("secondary", [])
    out["other_outcomes"] = by_type.get("other", [])
    iv = {i["id"]: i for i in tables.get("interventions") or [] if not i.get("_ambiguous")}
    links = collections.defaultdict(list)
    for x in tables.get("design_group_interventions") or []:
        if not x.get("_ambiguous") and x.get("intervention_id") in iv:
            links[x.get("design_group_id")].append(iv[x["intervention_id"]])
    out["arms"] = [{"label": clean(g.get("title")), "type": code(g.get("group_type")), "description": clean(g.get("description")),
                    "interventions": [f"{label(i.get('intervention_type'))}: {clean(i.get('name'))}" for i in links.get(g["id"], [])]}
                   for g in sorted((g for g in tables.get("design_groups") or [] if not g.get("_ambiguous")),
                                   key=lambda g: int(g.get("id") or 0))]
    out["interventions"] = [{"type": code(i.get("intervention_type")), "name": clean(i.get("name")),
                             "description": clean(i.get("description"))} for i in iv.values()]
    el = [e for e in tables.get("eligibilities") or [] if not e.get("_ambiguous")]
    if el:
        e = el[0]
        out["eligibility"] = {"criteria": clean(e.get("criteria")), "sex": code(e.get("gender")),
                              "minimum_age": clean(e.get("minimum_age")), "maximum_age": clean(e.get("maximum_age")),
                              "healthy_volunteers": clean(e.get("healthy_volunteers"))}
    else:
        out["eligibility"] = {}
    ds = [d for d in tables.get("designs") or [] if not d.get("_ambiguous")]
    if ds:
        d = ds[0]
        out["design"] = {"allocation": code(d.get("allocation")), "intervention_model": code(d.get("intervention_model")),
                         "masking": clean(d.get("masking")), "primary_purpose": code(d.get("primary_purpose"))}
    dropped = sum(1 for t in TABLES[1:] for r in tables.get(t) or [] if r.get("_ambiguous"))
    if dropped:
        out["ambiguous_rows_dropped"] = dropped
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--extract", type=Path, required=True)
    ap.add_argument("--snapshots", type=Path, help="[[date, id], ...]")
    ap.add_argument("--out", type=Path, required=True)
    x = ap.parse_args(argv)
    ids = {d: i for d, i in json.loads(x.snapshots.read_text())} if x.snapshots else {}
    stats = collections.Counter()
    bad_all = collections.Counter()
    with gzip.open(x.out, "wt", encoding="utf-8") as f:
        for p in sorted(x.extract.glob("*.jsonl.gz")):
            date = p.name.split(".")[0]
            by, bad = rows_by_trial(p)
            bad_all.update(bad)
            for nct in sorted(by):
                m = build(nct, by[nct], date, ids.get(date))
                stats["parse_error" if m.get("parse_error") else
                      ("rows" if m["primary_outcomes"] else "rows_without_primary")] += 1
                f.write(json.dumps(m, ensure_ascii=False) + "\n")
            stats["snapshots"] += 1
    print(json.dumps({**stats, "ambiguous_rows": dict(bad_all)}))


if __name__ == "__main__":
    main()
