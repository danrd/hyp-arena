"""Design metadata of dated CT.gov record versions, and the groups each estimate compares.

    python -m scripts.data.ctgov_record_meta results --ncts ncts.txt --out results.jsonl     # current results groups
    python -m scripts.data.ctgov_record_meta meta --snapshots a.zip [--snapshots b.zip] [--raw raw.zip --raw-log log.jsonl]
        --decisions decisions.jsonl.gz --out meta.jsonl

meta: one row per (trial, version) dated before disclosure. From an API v2 capture the protocol modules are read as
they were archived; from a legacy ct2/show page the same fields are parsed from its text. The version's own text only:
nothing is filled from the current record (`source` and `public_date` say where each row comes from). A version that
cannot be parsed keeps a row with `parse_error`.

results: per trial, the current record's results groups and analyses (titles, group ids, parameter type and value).
They say which groups an estimate compares; they are results, not the plan, and are never written into a plan field.
Checkpointed: trials already in the output are skipped; a failed request is written with its error and retried on the
next run.
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import gzip
import html as htmlmod
import json
import re
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

UA = "hyp-arena-plan-gate/1.0"
API = "https://clinicaltrials.gov/api/v2/studies/{}?fields=resultsSection.outcomeMeasuresModule,protocolSection.armsInterventionsModule"


def read_jsonl(path) -> list[dict]:
    p = Path(path)
    op = gzip.open if p.suffix == ".gz" else open
    with op(p, "rt", encoding="utf-8") as f:
        return [json.loads(x) for x in f if x.strip()]


# ---------- current results groups ----------

def slim_results(study: dict) -> dict:
    oms = ((study.get("resultsSection") or {}).get("outcomeMeasuresModule") or {}).get("outcomeMeasures") or []
    out = []
    for i, om in enumerate(oms):
        out.append({"i": i, "type": om.get("type"), "title": om.get("title"), "timeFrame": om.get("timeFrame"),
                    "paramType": om.get("paramType"), "unit": om.get("unitOfMeasure"),
                    "groups": [{"id": g.get("id"), "title": g.get("title"), "description": (g.get("description") or "")[:600]}
                               for g in om.get("groups") or []],
                    "analyses": [{"groupIds": a.get("groupIds"), "paramType": a.get("paramType"),
                                  "paramValue": a.get("paramValue"), "ciLowerLimit": a.get("ciLowerLimit"),
                                  "ciUpperLimit": a.get("ciUpperLimit"), "pValue": a.get("pValue")}
                                 for a in om.get("analyses") or []]})
    arms = ((study.get("protocolSection") or {}).get("armsInterventionsModule") or {}).get("armGroups") or []
    return {"outcome_measures": out, "current_arm_labels": [a.get("label") for a in arms]}


def fetch_results(ncts: list[str], out: Path, pause=0.35) -> dict:
    done = set()
    if out.exists():
        done = {r["nct_id"] for r in read_jsonl(out) if not r.get("error")}
    stats = collections.Counter(skipped=len(done))
    with open(out, "a", encoding="utf-8") as f:
        for n in ncts:
            if n in done:
                continue
            rec = {"nct_id": n, "fetched": dt.date.today().isoformat()}
            for attempt in range(4):
                try:
                    req = urllib.request.Request(API.format(n), headers={"User-Agent": UA})
                    with urllib.request.urlopen(req, timeout=60) as r:
                        rec.update(slim_results(json.loads(r.read())))
                    rec.pop("error", None)
                    break
                except urllib.error.HTTPError as ex:
                    rec["error"] = f"HTTPError {ex.code}"
                    if ex.code < 500 and ex.code != 429:
                        break
                except Exception as ex:   # network: retried, then recorded
                    rec["error"] = f"{type(ex).__name__}: {str(ex)[:120]}"
                time.sleep(10 * 2 ** attempt)
            stats["error" if rec.get("error") else "ok"] += 1
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            f.flush()
            time.sleep(pause)
    return dict(stats)


# ---------- design metadata of a version ----------

def meta_from_api_v2(study: dict) -> dict:
    ps = study.get("protocolSection") or {}
    arm = ps.get("armsInterventionsModule") or {}
    el = ps.get("eligibilityModule") or {}
    de = ps.get("designModule") or {}
    di = de.get("designInfo") or {}
    om = ps.get("outcomesModule") or {}
    return {
        "arms": [{"label": a.get("label"), "type": a.get("type"), "description": a.get("description"),
                  "interventions": a.get("interventionNames") or []} for a in arm.get("armGroups") or []],
        "interventions": [{"type": i.get("type"), "name": i.get("name"), "description": i.get("description")}
                          for i in arm.get("interventions") or []],
        "conditions": (ps.get("conditionsModule") or {}).get("conditions") or [],
        "eligibility": {"criteria": el.get("eligibilityCriteria"), "sex": el.get("sex"), "minimum_age": el.get("minimumAge"),
                        "maximum_age": el.get("maximumAge"), "healthy_volunteers": el.get("healthyVolunteers"),
                        "std_ages": el.get("stdAges")},
        "design": {"study_type": de.get("studyType"), "phases": de.get("phases"), "allocation": di.get("allocation"),
                   "intervention_model": di.get("interventionModel"),
                   "masking": (di.get("maskingInfo") or {}).get("masking"), "primary_purpose": di.get("primaryPurpose"),
                   "enrollment": (de.get("enrollmentInfo") or {}).get("count"),
                   "enrollment_type": (de.get("enrollmentInfo") or {}).get("type")},
        "primary_outcomes": om.get("primaryOutcomes") or [],
        "secondary_outcomes": om.get("secondaryOutcomes") or [],
    }


def page_text(raw: str) -> str:
    """Visible text of a legacy page; every HTML entity decoded (numeric ones too: &#8805; is ≥)."""
    raw = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw)
    raw = re.sub(r"(?is)<!--.*?-->", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(li|tr|td|th|p|div|h\d|dt|dd)>", "\n", raw)
    raw = re.sub(r"<[^>]+>", " ", raw)
    raw = htmlmod.unescape(raw)
    return "\n".join(" ".join(line.split()) for line in raw.splitlines() if line.strip())


LEGACY_LABELS = {
    "study_type": r"Study Type", "allocation": r"Allocation", "intervention_model": r"Intervention Model",
    "masking": r"Masking", "primary_purpose": r"Primary Purpose", "phases": r"(?:Study )?Phase",
    "enrollment": r"(?:Estimated |Actual )?Enrollment", "sex": r"(?:Genders?|Sexes) Eligible for Study",
    "ages": r"Ages Eligible for Study", "healthy_volunteers": r"Accepts Healthy Volunteers",
}


def _field(text: str, label: str) -> str | None:
    m = re.search(rf"(?im)^\s*{label}\s*:\s*(.+)$", text) or re.search(rf"(?im)^\s*{label}\s*:?\s*\n\s*(.+)$", text)
    return m.group(1).strip() if m else None


def _outcomes(block: str) -> list[dict]:
    block = re.sub(r"(?is)\[\s*Designated as safety issue:[^\]]*\]", " ", block)
    out = []
    for item in re.finditer(r"(?s)(.+?)\[\s*Time Frame:\s*(.*?)\s*\]", block):
        measure = " ".join(item.group(1).split()).lstrip("0123456789.•- ").strip()
        if measure:
            out.append({"measure": measure, "timeFrame": item.group(2).strip()})
    return out


def _section(text: str, start: str, stops: list[str]) -> str | None:
    m = re.search(rf"(?is)(?:^|\n){start}\s*:?\s*\n?(.*?)(?=\n(?:{'|'.join(stops)})\s*:?\s*(?:\n|$)|$)", text)
    return m.group(1) if m else None


STOPS = ["Secondary Outcome Measures?", "Other Outcome Measures?", "Original Primary Outcome Measures?",
         "Original Secondary Outcome Measures?", "Current Secondary Outcome Measures?", "Detailed Description",
         "Eligibility", "Arms and Interventions", "Arms\\s+Assigned Interventions", "Study Design", "Biospecimen",
         "Contacts and Locations", "More Information", "Criteria", "Sponsors and Collaborators", "Locations",
         "Investigators", "Publications", "Responsible Party", "Outcome Measures", "Conditions?", "Interventions?"]


def _cell_lines(cell: str) -> list[str]:
    cell = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", cell)
    cell = re.sub(r"(?i)<br\s*/?>|</(p|li|div|span)>", "\n", cell)
    cell = htmlmod.unescape(re.sub(r"<[^>]+>", " ", cell))
    return [" ".join(x.split()) for x in cell.split("\n") if x.strip()]


ARM_TYPES = r"Experimental|Active Comparator|Placebo Comparator|Sham Comparator|No Intervention|Other"
INTERVENTION_TYPES = (r"Drug|Device|Biological|Procedure|Radiation|Behavioral|Genetic|Dietary Supplement|"
                      r"Combination Product|Diagnostic Test|Other")


def arms_from_table(raw: str) -> list[dict]:
    """Legacy 'Arm | Intervention/treatment' table (classic site, ~2017-2023): one row per arm group."""
    for m in re.finditer(r"(?is)<table\b(.*?)</table>", raw):
        tab = m.group(1)
        heads = [" ".join(_cell_lines(h)) for h in re.findall(r"(?is)<th[^>]*>(.*?)</th>", tab)]
        idx = next((i for i in range(len(heads) - 1) if re.match(r"(?i)^arms?$", heads[i])
                    and re.search(r"(?i)intervention", heads[i + 1])), None)
        if idx is None:
            continue
        arms = []
        for tr in re.findall(r"(?is)<tr[^>]*>(.*?)</tr>", tab):
            cells = re.findall(r"(?is)<td[^>]*>(.*?)</td>", tr)
            if not cells:
                continue
            first = _cell_lines(cells[0])
            if not first:
                continue
            hm = re.match(rf"(?i)^({ARM_TYPES})\s*:\s*(.+)$", first[0])
            label = hm.group(2).strip() if hm else first[0]
            inter = []
            for line in (_cell_lines(cells[1]) if len(cells) > 1 else []):
                im = re.match(rf"(?i)^({INTERVENTION_TYPES})\s*:\s*(.+)$", line)
                if im:
                    inter.append(f"{im.group(1)}: {im.group(2).strip()}")
            arms.append({"label": label, "type": hm.group(1).upper().replace(" ", "_") if hm else None,
                         "description": " ".join(first[1:]) or None, "interventions": inter})
        if arms:
            return arms
    return []


def is_spa_shell(raw: str) -> bool:
    """Page of the 2023+ site: an application shell whose record data is loaded by script, absent from the HTML."""
    return ("<app-root" in raw or "ng-version" in raw or "CTG Labs" in raw[:4000]) and "Primary Outcome" not in raw


def decode_body(data: bytes) -> str:
    if data[:2] == b"\x1f\x8b":
        import gzip
        data = gzip.decompress(data)
    return data.decode("utf-8", "replace")


def meta_from_legacy(raw: str) -> dict:
    text = page_text(raw)
    stops = STOPS
    prim = _outcomes(_section(text, r"(?:Current )?Primary Outcome Measures?(?: ICMJE)?", stops) or "")
    sec = _outcomes(_section(text, r"(?:Current )?Secondary Outcome Measures?(?: ICMJE)?", stops) or "")
    arms_block = _section(text, r"Arms and Interventions|Arms\s+Assigned Interventions|Study Arms?(?: ICMJE)?", stops) or ""
    arms = []
    for m in re.finditer(r"(?im)^(Experimental|Active Comparator|Placebo Comparator|Sham Comparator|No Intervention|Other)"
                         r"\s*:\s*(.+)$", arms_block):
        arms.append({"label": m.group(2).strip(), "type": m.group(1).upper().replace(" ", "_"), "description": None,
                     "interventions": []})
    if not arms:
        arms = arms_from_table(raw)
    inter = [{"type": m.group(1).upper(), "name": m.group(2).strip(), "description": None} for m in re.finditer(
        r"(?im)^(Drug|Device|Biological|Procedure|Radiation|Behavioral|Genetic|Dietary Supplement|Combination Product|"
        r"Diagnostic Test|Other)\s*:\s*(.+)$", arms_block or text)]
    crit = _section(text, r"Criteria", ["Contacts and Locations", "Contacts", "Locations", "Sponsors and Collaborators",
                                         "More Information", "Investigators", "Administrative Information"])
    cond = _field(text, r"Conditions?(?: ICMJE)?")
    return {
        "arms": arms, "interventions": inter, "conditions": [c.strip() for c in re.split(r";|\n", cond)] if cond else [],
        "eligibility": {"criteria": crit.strip()[:20000] if crit else None, "sex": _field(text, LEGACY_LABELS["sex"]),
                        "ages": _field(text, LEGACY_LABELS["ages"]),
                        "healthy_volunteers": _field(text, LEGACY_LABELS["healthy_volunteers"])},
        "design": {k: _field(text, LEGACY_LABELS[k]) for k in ("study_type", "allocation", "intervention_model", "masking",
                                                              "primary_purpose", "phases", "enrollment")},
        "primary_outcomes": prim, "secondary_outcomes": sec,
    }


def completeness(m: dict) -> dict:
    return {"arms": len(m.get("arms") or []), "interventions": len(m.get("interventions") or []),
            "eligibility_criteria": bool((m.get("eligibility") or {}).get("criteria")),
            "design_fields": sum(v is not None for v in (m.get("design") or {}).values()),
            "primary_outcomes": len(m.get("primary_outcomes") or []),
            "secondary_outcomes": len(m.get("secondary_outcomes") or [])}


def ts_date(ts: str) -> str:
    return f"{ts[:4]}-{ts[4:6]}-{ts[6:8]}"


def build_meta(snapshot_zips: list[Path], raw_zips: list[Path], raw_logs: list[Path], decisions: Path):
    """Rows for every version dated before the trial's disclosure (look_before of the decision record)."""
    look = {}
    for r in read_jsonl(decisions):
        for s in r["steps"]:
            if s["step"] == "archive_copy":
                look[r["nct_id"]] = (s.get("evidence") or {}).get("look_before")
    log = {}
    for p in raw_logs:
        for r in read_jsonl(p):
            log[(r["nct_id"], r["timestamp"])] = r
    seen = set()
    for z in snapshot_zips:
        with zipfile.ZipFile(z) as Z:
            for n in Z.namelist():
                d = json.loads(Z.read(n))
                if d.get("kind") != "api_v2":
                    continue
                key = (d["nct_id"], n[:-5].rsplit("-", 1)[1])
                seen.add(key)
                lb = look.get(d["nct_id"])
                yield {"nct_id": d["nct_id"], "timestamp": key[1], "public_date": d["public_date"], "source": d["source"],
                       "kind": "api_v2", "before_disclosure": bool(lb) and d["public_date"] < lb,
                       **meta_from_api_v2(d["study"])}
    for z in raw_zips:
        with zipfile.ZipFile(z) as Z:
            for n in Z.namelist():
                nct, ts = n[:-4].rsplit("-", 1)
                if (nct, ts) in seen:
                    continue
                seen.add((nct, ts))
                L = log.get((nct, ts), {})
                final_ts = L.get("final_timestamp") or ts
                date = ts_date(final_ts)
                lb = look.get(nct)
                row = {"nct_id": nct, "timestamp": ts, "final_timestamp": final_ts, "public_date": date,
                       "source": L.get("final_url") or L.get("url"), "before_disclosure": bool(lb) and date < lb}
                try:
                    body = decode_body(Z.read(n))
                except OSError as ex:
                    yield {**row, "kind": "unreadable", "parse_error": f"decode: {ex}"[:200]}
                    continue
                try:
                    st = json.loads(body)
                    if isinstance(st, dict) and "protocolSection" in st:
                        yield {**row, "kind": "api_v2", **meta_from_api_v2(st)}
                        continue
                except ValueError:
                    pass
                if is_spa_shell(body):
                    yield {**row, "kind": "spa_shell", "parse_error": "spa_shell_no_record_data"}
                    continue
                try:
                    m = meta_from_legacy(body)
                    yield {**row, "kind": "legacy_html", **m,
                           **({"parse_error": "no_record_sections"} if not any(completeness(m).values()) else {})}
                except Exception as ex:
                    yield {**row, "kind": "legacy_html", "parse_error": f"{type(ex).__name__}: {ex}"[:200]}


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("results"); r.add_argument("--ncts", type=Path, required=True); r.add_argument("--out", type=Path, required=True)
    r.add_argument("--pause", type=float, default=0.35)
    m = sub.add_parser("meta"); m.add_argument("--snapshots", type=Path, action="append", default=[])
    m.add_argument("--raw", type=Path, action="append", default=[]); m.add_argument("--raw-log", type=Path, action="append", default=[])
    m.add_argument("--decisions", type=Path, required=True); m.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "results":
        ncts = [x.strip() for x in a.ncts.read_text().split() if x.strip()]
        print(json.dumps(fetch_results(ncts, a.out, a.pause)))
    else:
        n = collections.Counter()
        op = gzip.open if a.out.suffix == ".gz" else open
        with op(a.out, "wt", encoding="utf-8") as f:
            for row in build_meta(a.snapshots, a.raw, a.raw_log, a.decisions):
                n[(row["kind"], row["before_disclosure"], bool(row.get("parse_error")))] += 1
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
        print(json.dumps({f"{k[0]}|before={k[1]}|error={k[2]}": v for k, v in sorted(n.items())}))


if __name__ == "__main__":
    main()
