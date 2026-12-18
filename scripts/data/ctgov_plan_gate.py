"""Plan-and-chronology gate for ClinicalTrials.gov estimates (specs/data/ctgov-ledger-2026-12-12.yaml: plan_gate).

A benchmark point needs a public plan that names the compared outcome before the result was first disclosed. This
script decides, as cheaply as possible and before any semantic work, which trials can still meet that condition:

    python -m scripts.data.ctgov_plan_gate dates   --ledger L.jsonl.gz --out dates.jsonl [--all]
    python -m scripts.data.ctgov_plan_gate screen  --ledger L.jsonl.gz --dates dates.jsonl --out gate.jsonl.gz [--summary S.json]
    python -m scripts.data.ctgov_plan_gate wayback --gate gate.jsonl.gz --out captures.jsonl [--stage S] [--sample N] [--limit N]
    python -m scripts.data.ctgov_plan_gate fetch   --captures captures.jsonl --out SNAPSHOT_DIR
    python -m scripts.data.ctgov_plan_gate versions --gate gate.jsonl.gz --snapshots DIR --out versions.jsonl

dates     official API v2, current record: first posted, primary completion (with its type), results first posted,
          last update, current primary outcomes. By default only trials that hold an estimate (--all: every trial).
screen    rules G0-G3 below on dates alone (no network).
wayback   Internet Archive availability index: is there a capture of the record made before first disclosure? Gives
          the capture's address; it does not fetch or read it. --before completion (strict mode): a capture on or
          before the actual primary completion instead.
fetch     downloads the captures made before disclosure (needs access to web.archive.org) and stores each as a dated
          version: API v2 JSON as is, a legacy ct2/show page reduced to its primary outcomes.
versions  compares a dated version of the record (any API v2 study JSON with a public date: a Wayback capture, a
          Record History version saved elsewhere, an AACT-derived export) with the target outcome of each estimate.

Free: no model calls. The outputs quote registry text and private decisions: write them to the private repository or its
Drive folder only. The gate never accepts a point; it only says which condition is still open.
"""
from __future__ import annotations

import argparse
import collections
import concurrent.futures as cf
import datetime as dt
import gzip
import json
import random
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

API = "https://clinicaltrials.gov/api/v2/studies"
WAYBACK = "https://archive.org/wayback/available"
FIELDS = ["NCTId", "StudyFirstSubmitDate", "StudyFirstPostDate", "PrimaryCompletionDate", "PrimaryCompletionDateType",
          "ResultsFirstPostDate", "LastUpdatePostDate", "PrimaryOutcome"]
BATCH = 200
UA = "hyp-arena-plan-gate/1.0"
SAMPLE_SEED = 20261212


# ---------- reading ----------

def _open(path: Path, mode="rt"):
    return gzip.open(path, mode, encoding="utf-8") if path.suffix == ".gz" else open(path, mode, encoding="utf-8")


def read_jsonl(path: Path):
    with _open(path) as f:
        for line in f:
            if line.strip():
                yield json.loads(line)


def write_jsonl(path: Path, rows):
    with _open(path, "wt") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")


def day(s) -> dt.date | None:
    """ISO date from 'YYYY-MM-DD' or 'YYYY-MM' (month precision is read as the last day of that month: conservative
    for a plan date, because the plan must precede disclosure)."""
    if not s:
        return None
    s = str(s)[:10]
    try:
        if len(s) == 7:
            y, m = map(int, s.split("-"))
            nxt = dt.date(y + (m == 12), m % 12 + 1, 1)
            return nxt - dt.timedelta(days=1)
        return dt.date.fromisoformat(s)
    except ValueError:
        return None


# ---------- dates (API v2) ----------

def parse_study(s: dict) -> dict:
    p = s.get("protocolSection", {})
    st, om = p.get("statusModule", {}), p.get("outcomesModule", {})
    pc = st.get("primaryCompletionDateStruct", {})
    return {
        "nct_id": p.get("identificationModule", {}).get("nctId"),
        "first_submit": st.get("studyFirstSubmitDate"),
        "first_post": st.get("studyFirstPostDateStruct", {}).get("date"),
        "primary_completion": pc.get("date"),
        "primary_completion_type": pc.get("type"),
        "results_first_post": st.get("resultsFirstPostDateStruct", {}).get("date"),
        "last_update_post": st.get("lastUpdatePostDateStruct", {}).get("date"),
        "primary_outcomes": [{"measure": o.get("measure"), "timeFrame": o.get("timeFrame")}
                             for o in om.get("primaryOutcomes", [])],
    }


def fetch_dates(ncts: list[str], out: Path, pause=0.4):
    done = {r["nct_id"] for r in read_jsonl(out)} if out.exists() else set()
    todo = [n for n in ncts if n not in done]
    with open(out, "a", encoding="utf-8") as f:
        for i in range(0, len(todo), BATCH):
            chunk = todo[i:i + BATCH]
            q = urllib.parse.urlencode({"filter.ids": ",".join(chunk), "fields": ",".join(FIELDS),
                                        "pageSize": BATCH, "format": "json"})
            for attempt in range(4):
                try:
                    req = urllib.request.Request(f"{API}?{q}", headers={"User-Agent": UA})
                    with urllib.request.urlopen(req, timeout=90) as r:
                        data = json.load(r)
                    break
                except Exception:
                    if attempt == 3:
                        raise
                    time.sleep(2 ** attempt * 5)
            got = {}
            for s in data.get("studies", []):
                row = parse_study(s)
                got[row["nct_id"]] = row
            for n in chunk:   # a trial the API no longer returns is recorded, not skipped
                f.write(json.dumps(got.get(n, {"nct_id": n, "missing_from_api": True}), ensure_ascii=False) + "\n")
            f.flush()
            time.sleep(pause)
    return len(todo)


# ---------- screen (rules G0-G3) ----------

ESTIMATE_STAGES = {"candidate", "verified_draft", "draft"}


def earliest_disclosure(row: dict, d: dict) -> tuple[dt.date | None, str]:
    """Earliest known public disclosure of a result: the registry posting, or an earlier verified publication date."""
    best, basis = day(d.get("results_first_post")) or day((row.get("registry") or {}).get("results_first_post")), "registry_results"
    v = (row.get("registry") or {}).get("first_disclosure_verified")
    if isinstance(v, str) and day(v) and (best is None or day(v) < best):
        best, basis = day(v), "verified_disclosure"
    return best, basis


def screen_one(row: dict, d: dict) -> dict:
    """G0 no usable dates; G1 the record was first posted on or after the first disclosure; G2 first posted after the
    primary completion (the plan was public only after the data existed); G3 first posted before primary completion and
    before disclosure: the registry plan can qualify if the version public before disclosure names the target outcome."""
    disc, basis = earliest_disclosure(row, d)
    first = day(d.get("first_post")) or day((row.get("registry") or {}).get("registration_first_post"))
    pc = day(d.get("primary_completion"))
    out = {"nct_id": row["nct_id"], "stage": row.get("stage"), "first_post": first and first.isoformat(),
           "primary_completion": pc and pc.isoformat(), "primary_completion_type": d.get("primary_completion_type"),
           "disclosure": disc and disc.isoformat(), "disclosure_basis": basis,
           "pools": sorted({e["pool"] for e in row.get("estimates", [])})}
    if d.get("missing_from_api"):
        out["gate"], out["route"] = "G0_no_dates", "record not returned by the API: check the NCT ID"
    elif not first or not disc:
        out["gate"], out["route"] = "G0_no_dates", "dates missing: check the record"
    elif first >= disc:
        out["gate"], out["route"] = "G1_plan_not_before_disclosure", "registry plan cannot qualify; only an independently dated protocol"
    elif pc and first > pc:
        out["gate"], out["route"] = "G2_registered_after_completion", "registry plan posted after data collection; needs a dated protocol or SAP before completion"
    else:
        out["gate"], out["route"] = "G3_prospective", "check the record version public before disclosure against the target outcome"
        out["plan_lead_days"] = (disc - first).days
    if first and disc:
        out["registration_to_disclosure_days"] = (disc - first).days
    return out


def screen(ledger: Path, dates: Path, all_trials=False):
    D = {r["nct_id"]: r for r in read_jsonl(dates)}
    for row in read_jsonl(ledger):
        if not all_trials and row.get("stage") not in ESTIMATE_STAGES:
            continue
        d = D.get(row["nct_id"])
        if d is None:
            continue
        g = screen_one(row, d)
        g["targets"] = targets(row, d)
        yield g


def targets(row: dict, d: dict) -> list[dict]:
    """Outcome title and time frame each estimate is about (resolved through the current primary outcomes where an
    estimate gives only an index)."""
    prim = d.get("primary_outcomes") or []
    out, seen = [], set()
    for e in row.get("estimates", []):
        t, tf = e.get("outcome"), e.get("timeframe")
        idx = e.get("primary_index", e.get("outcome_index"))
        if not t and isinstance(idx, int) and 0 <= idx < len(prim):
            t, tf = prim[idx].get("measure"), prim[idx].get("timeFrame")
        key = (norm(t), norm(tf))
        if t and key not in seen:
            seen.add(key)
            out.append({"outcome": t, "timeframe": tf, "pool": e["pool"]})
    if not out and row.get("estimates"):   # estimates without a named outcome: the registry primary outcomes stand in
        out = [{"outcome": o.get("measure"), "timeframe": o.get("timeFrame"), "pool": "current_primary"} for o in prim]
    return out


# ---------- text comparison ----------

def norm(s) -> str:
    s = (s or "").lower().replace("&", " and ")
    s = re.sub(r"[^\w\s]", " ", s)
    return " ".join(s.split())


def outcome_match(target: dict, plan: list[dict]) -> str:
    """exact: a planned primary outcome has the same title and time frame after normalisation; title_only: same title,
    different or missing time frame; none: no planned primary outcome has this title. A planned outcome without a time
    frame is never exact."""
    t, tf = norm(target.get("outcome")), norm(target.get("timeframe"))
    titles = [(norm(o.get("measure")), None if o.get("time_frame_missing") or not norm(o.get("timeFrame")) else norm(o.get("timeFrame")))
              for o in plan]
    if any(t == a and b is not None and tf == b for a, b in titles):
        return "exact"
    if any(t == a for a, _ in titles):
        return "title_only"
    return "none"


# ---------- wayback availability ----------

MODERN_SITE = dt.date(2023, 3, 1)   # API v2 and the /study/ pages went public in 2023; earlier only ct2/show exists


def wayback_targets(nct: str, before: dt.date) -> list[str]:
    legacy = [f"https://clinicaltrials.gov/ct2/show/{nct}"]
    if before <= MODERN_SITE:
        return legacy
    return [f"https://clinicaltrials.gov/api/v2/studies/{nct}"] + legacy + [f"https://clinicaltrials.gov/study/{nct}"]


COOLDOWN = 600   # seconds to wait out a block of the availability index before up to three more rounds of tries


def lookup_before(g: dict, mode: str = "disclosure") -> dt.date:
    """The day a capture must precede: disclosure, or (strict mode, "completion") the day after the actual primary
    completion when that is earlier - a capture on the completion day still counts."""
    before = day(g["disclosure"])
    if mode == "completion" and g.get("primary_completion_type") == "ACTUAL" and g.get("primary_completion"):
        before = min(before, day(g["primary_completion"]) + dt.timedelta(days=1))
    return before


def wayback_lookup(nct: str, before: dt.date, pause=1.0) -> dict:
    """Closest Internet Archive capture of the record (API v2 JSON, then the legacy page) to the day before disclosure.
    Only a capture strictly before disclosure counts; the index may return a later one even when an earlier exists."""
    stamp = (before - dt.timedelta(days=1)).strftime("%Y%m%d")
    res = {"nct_id": nct, "look_before": before.isoformat(), "captures": []}
    for target in wayback_targets(nct, before):
        q = urllib.parse.urlencode({"url": target, "timestamp": stamp})
        c, err = None, None
        for attempt in range(4 + 3 * 4):   # the index throttles: back off on 429 and 5xx, give up on other errors
            if attempt and attempt % 4 == 0:
                if err != "HTTP429":
                    break
                time.sleep(COOLDOWN)   # a long block on the index: wait it out instead of recording errors
            try:
                req = urllib.request.Request(f"{WAYBACK}?{q}", headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=60) as r:
                    c = (json.load(r).get("archived_snapshots") or {}).get("closest")
                err = None
                break
            except urllib.error.HTTPError as ex:
                err = f"HTTP{ex.code}"
                if ex.code != 429 and ex.code < 500:
                    break
                time.sleep(10 * 2 ** (attempt % 4))
            except Exception as ex:
                err = type(ex).__name__
                time.sleep(5 * 2 ** (attempt % 4))
        if err:   # recorded, the run goes on; such a trial is looked up again by --retry-errors
            res["captures"].append({"target": target, "error": err})
            time.sleep(pause)
            continue
        time.sleep(pause)
        if c and c.get("available") and str(c.get("status")) == "200":
            ts = c["timestamp"]
            cd = dt.date(int(ts[:4]), int(ts[4:6]), int(ts[6:8]))
            res["captures"].append({"target": target, "timestamp": ts, "url": c["url"], "before_disclosure": cd < before})
    res["capture_before_disclosure"] = any(c.get("before_disclosure") for c in res["captures"])
    return res


# ---------- versions ----------

def load_snapshots(folder: Path) -> dict[str, list[dict]]:
    """Dated record versions: *.json files, each {"nct_id", "public_date", "source", "study": <API v2 study JSON>} or a
    bare API v2 study with the date in "public_date" next to it. Several per trial are allowed."""
    out = collections.defaultdict(list)
    for p in sorted(folder.rglob("*.json")):
        obj = json.loads(p.read_text(encoding="utf-8"))
        study = obj.get("study", obj)
        d = parse_study(study)
        nct = obj.get("nct_id") or d["nct_id"]
        out[nct].append({"public_date": obj.get("public_date"), "source": obj.get("source", p.name),
                         "primary_outcomes": d["primary_outcomes"]})
    return out


def check_versions(gate_rows, snaps: dict[str, list[dict]]):
    for g in gate_rows:
        if g["gate"] != "G3_prospective" or g["nct_id"] not in snaps:   # only trials that have some dated version
            continue
        disc = day(g["disclosure"])
        vs = [v for v in snaps.get(g["nct_id"], []) if day(v["public_date"]) and day(v["public_date"]) < disc]
        if not vs:
            yield {"nct_id": g["nct_id"], "version_check": "no_version_before_disclosure"}
            continue
        v = max(vs, key=lambda v: day(v["public_date"]))
        m = [{"outcome": t["outcome"], "timeframe": t["timeframe"], "match": outcome_match(t, v["primary_outcomes"])}
             for t in g.get("targets", [])]
        verdict = ("no_target" if not m else
                   "plan_names_target" if any(x["match"] == "exact" for x in m) else
                   "time_frame_differs" if any(x["match"] == "title_only" for x in m) else "plan_differs")
        yield {"nct_id": g["nct_id"], "version_check": verdict, "version_date": v["public_date"],
               "version_source": v["source"], "targets": m, "planned_primary": v["primary_outcomes"]}


# ---------- fetch captures (needs access to web.archive.org) ----------

def raw_capture_url(url: str) -> str:
    """The unmodified capture: web.archive.org/web/<ts>id_/<original> (no archive toolbar or rewritten links)."""
    m = re.match(r"https?://web\.archive\.org/web/(\d+)(?:id_)?/(.+)", url)
    return f"https://web.archive.org/web/{m.group(1)}id_/{m.group(2)}" if m else url


def legacy_primary_outcomes(html: str) -> list[dict]:
    """Primary outcomes of a legacy ct2/show page, parsed as ctgov_record_meta does: sections cut at the next heading,
    items 'Measure [ Time Frame: ... ]', and outcomes listed without a time frame kept with time_frame_missing=True.
    Empty when the page has no primary outcome section (then it is not used)."""
    from scripts.data.ctgov_record_meta import legacy_outcomes, page_text
    return legacy_outcomes(page_text(html))[0]


def snapshot_from_capture(nct: str, capture: dict, body: bytes) -> dict | None:
    """A dated version from a capture body: API v2 JSON as is; a legacy page reduced to its primary outcomes. The public
    date is the capture day: the archived text was public then."""
    ts = capture["timestamp"]
    date = f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}"
    text = body.decode("utf-8", "replace")
    try:
        study = json.loads(text)
        if "protocolSection" in study:
            return {"nct_id": nct, "public_date": date, "source": capture["url"], "kind": "api_v2", "study": study}
    except ValueError:
        pass
    prim = legacy_primary_outcomes(text)
    if not prim:
        return None
    return {"nct_id": nct, "public_date": date, "source": capture["url"], "kind": "legacy_html",
            "study": {"protocolSection": {"identificationModule": {"nctId": nct},
                                          "outcomesModule": {"primaryOutcomes": prim}}}}


def fetch_captures(captures: Path, out: Path, pause=2.0):
    out.mkdir(parents=True, exist_ok=True)
    stats = collections.Counter()
    for rec in read_jsonl(captures):
        for c in rec.get("captures", []):
            if not c.get("before_disclosure"):
                continue
            dest = out / f"{rec['nct_id']}-{c['timestamp']}.json"
            if dest.exists():
                stats["cached"] += 1
                continue
            try:
                req = urllib.request.Request(raw_capture_url(c["url"]), headers={"User-Agent": UA})
                with urllib.request.urlopen(req, timeout=120) as r:
                    body = r.read()
            except Exception as ex:
                stats[f"error_{type(ex).__name__}"] += 1
                time.sleep(pause)
                continue
            snap = snapshot_from_capture(rec["nct_id"], c, body)
            if snap:
                dest.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
                stats[snap["kind"]] += 1
            else:
                stats["no_primary_outcomes"] += 1
            time.sleep(pause)
    return dict(stats)


# ---------- summary ----------

def summarize(rows: list[dict]) -> dict:
    c = collections.Counter(r["gate"] for r in rows)
    by_stage = collections.defaultdict(collections.Counter)
    by_pool = collections.defaultdict(collections.Counter)
    for r in rows:
        by_stage[r["stage"]][r["gate"]] += 1
        for p in r["pools"]:
            by_pool[p][r["gate"]] += 1
    g3 = [r["plan_lead_days"] for r in rows if r["gate"] == "G3_prospective"]
    return {"trials": len(rows), "gates": dict(sorted(c.items())),
            "by_stage": {k: dict(sorted(v.items())) for k, v in by_stage.items()},
            "by_pool": {k: dict(sorted(v.items())) for k, v in by_pool.items()},
            "g3_lead_days_median": sorted(g3)[len(g3) // 2] if g3 else None}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("dates"); a.add_argument("--ledger", type=Path, required=True); a.add_argument("--out", type=Path, required=True)
    a.add_argument("--all", action="store_true")
    b = sub.add_parser("screen"); b.add_argument("--ledger", type=Path, required=True); b.add_argument("--dates", type=Path, required=True)
    b.add_argument("--out", type=Path, required=True); b.add_argument("--summary", type=Path); b.add_argument("--all", action="store_true")
    c = sub.add_parser("wayback"); c.add_argument("--gate", type=Path, required=True); c.add_argument("--out", type=Path, required=True)
    c.add_argument("--before", choices=("disclosure", "completion"), default="disclosure",
                   help="capture before disclosure, or (strict) on/before the actual primary completion")
    c.add_argument("--limit", type=int); c.add_argument("--stage", action="append", help="only these ledger stages")
    c.add_argument("--workers", type=int, default=2)
    c.add_argument("--retry-errors", action="store_true", help="look up again the trials whose earlier lookup had an error")
    c.add_argument("--sample", type=int, help="a reproducible random sample of this size (seed fixed below)")
    f = sub.add_parser("fetch"); f.add_argument("--captures", type=Path, required=True); f.add_argument("--out", type=Path, required=True)
    e = sub.add_parser("versions"); e.add_argument("--gate", type=Path, required=True); e.add_argument("--snapshots", type=Path, required=True)
    e.add_argument("--out", type=Path, required=True)
    x = ap.parse_args(argv)
    if x.cmd == "dates":
        ncts = [r["nct_id"] for r in read_jsonl(x.ledger) if x.all or r.get("stage") in ESTIMATE_STAGES]
        print(json.dumps({"requested": len(ncts), "fetched_now": fetch_dates(ncts, x.out)}))
    elif x.cmd == "screen":
        rows = list(screen(x.ledger, x.dates, x.all))
        write_jsonl(x.out, rows)
        s = summarize(rows)
        if x.summary:
            x.summary.write_text(json.dumps(s, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        print(json.dumps(s["gates"]))
    elif x.cmd == "wayback":
        prev = list(read_jsonl(x.out)) if x.out.exists() else []
        if x.retry_errors:   # keep clean lookups, drop the rest so they are done again
            prev = [r for r in prev if not any(c.get("error") for c in r["captures"])]
            write_jsonl(x.out, prev)
        done = {r["nct_id"] for r in prev}
        rows = [g for g in read_jsonl(x.gate) if g["gate"] == "G3_prospective" and g["nct_id"] not in done
                and (not x.stage or g["stage"] in x.stage)]
        if x.sample and len(rows) > x.sample:
            rows = sorted(random.Random(SAMPLE_SEED).sample(sorted(rows, key=lambda g: g["nct_id"]), x.sample),
                          key=lambda g: g["nct_id"])
        rows = rows[:x.limit] if x.limit else rows
        with open(x.out, "a", encoding="utf-8") as f, cf.ThreadPoolExecutor(x.workers) as ex:
            for res in ex.map(lambda g: wayback_lookup(g["nct_id"], lookup_before(g, x.before)), rows):
                f.write(json.dumps(res, ensure_ascii=False) + "\n")
                f.flush()
        print(json.dumps({"looked_up": len(rows)}))
    elif x.cmd == "fetch":
        print(json.dumps(fetch_captures(x.captures, x.out)))
    elif x.cmd == "versions":
        write_jsonl(x.out, check_versions(read_jsonl(x.gate), load_snapshots(x.snapshots)))


if __name__ == "__main__":
    main()
