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
API_MEASUREMENTS = "https://clinicaltrials.gov/api/v2/studies/{}?fields=resultsSection.outcomeMeasuresModule"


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


def slim_measurements(study: dict) -> dict:
    """Group values of every outcome measure (results section): denominators and, per class and category, the value,
    spread and limits of each group. Used to tell which two groups an estimate computed from the group table compares."""
    oms = ((study.get("resultsSection") or {}).get("outcomeMeasuresModule") or {}).get("outcomeMeasures") or []
    out = []
    for i, om in enumerate(oms):
        denoms = {}
        for d in om.get("denoms") or []:
            for c in d.get("counts") or []:
                denoms.setdefault(c.get("groupId"), c.get("value"))
        out.append({"i": i, "paramType": om.get("paramType"), "dispersionType": om.get("dispersionType"),
                    "unit": om.get("unitOfMeasure"), "groups": [g.get("id") for g in om.get("groups") or []],
                    "denoms": denoms,
                    "classes": [{"title": c.get("title"),
                                 "denoms": {x.get("groupId"): x.get("value") for d in c.get("denoms") or []
                                            for x in d.get("counts") or []},
                                 "categories": [{"title": k.get("title"),
                                                 "measurements": [{f: m.get(f) for f in ("groupId", "value", "spread",
                                                                                         "lowerLimit", "upperLimit")}
                                                                  for m in k.get("measurements") or []]}
                                                for k in c.get("categories") or []]}
                                for c in om.get("classes") or []]})
    return {"outcome_measures": out}


def slim_descriptions(study: dict) -> dict:
    """Title, type, description, parameter and unit of every outcome measure of the results section: what the posted
    measure is (a change from baseline or a value at a visit), read with the outcome rules."""
    oms = ((study.get("resultsSection") or {}).get("outcomeMeasuresModule") or {}).get("outcomeMeasures") or []
    return {"outcome_measures": [{"i": i, "type": om.get("type"), "title": om.get("title"),
                                  "description": om.get("description"), "timeFrame": om.get("timeFrame"),
                                  "paramType": om.get("paramType"), "unit": om.get("unitOfMeasure")}
                                 for i, om in enumerate(oms)]}


def fetch_results(ncts: list[str], out: Path, pause=0.35, slim=None) -> dict:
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
                    url = API.format(n) if slim is None else API_MEASUREMENTS.format(n)
                    req = urllib.request.Request(url, headers={"User-Agent": UA})
                    with urllib.request.urlopen(req, timeout=60) as r:
                        rec.update((slim or slim_results)(json.loads(r.read())))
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


NO_VALUE = re.compile(r"^(?:[†*·•]|\(submitted:[^)]*\)|Not Provided|Same as current|None|N/?A|-+)\.?$", re.I)
TIME_FRAME = re.compile(r"\[\s*Time Frame:", re.I)
TIME_FRAME_ITEM = re.compile(r"\[\s*Time Frame:\s*(.*?)\s*\]", re.I | re.S)
NUMBERING = re.compile(r"^(?:\(?\d{1,2}[.)](?!\d)\s*|\(?[a-h][.)]\s+|[•·]\s*|-(?!\d)\s*)")


def _strip_numbering(text: str) -> str:
    """Remove list numbering ('1.', '2)', '(3)', 'a.', '•', '- ') but not a number that belongs to the measure
    ('4-week', '6 minute walk', '1.5 mg', '25(OH)D')."""
    return NUMBERING.sub("", text.strip(), count=1).strip()


def _outcomes(block: str) -> list[dict]:
    """Outcome items of one section. Items with a time frame: one list item per outcome, 'Measure [ Time Frame: ... ]
    [ Designated as safety issue: ... ] Description' on one line (the description follows on the same line). The
    measure is the text before the time frame, together with the lines above it that are not part of an earlier item
    (a measure may wrap over lines); the rest of the line is the item's description, never the next item's measure.
    Lines after the last time frame are a description and are not an item. Leading list numbering ('1.', '2)', '•')
    is removed; a leading number that is part of the measure ('4-week abstinence', '6 minute walk') is kept. A section
    with no time frame at all (registrations before the field was required) keeps every listed outcome with timeFrame
    None and time_frame_missing True: the outcome was planned, its time frame is unknown, and it never counts as a
    match."""
    block = re.sub(r"(?is)\[\s*Designated as safety issue:[^\]]*\]", " ", block)
    block = re.sub(r"(?im)^\s*\(submitted:[^)]*\)\s*", "", block)
    lines = [re.sub(r"^[:;]\s*", "", ln.strip()) for ln in block.split("\n")]   # ": Overall survival" (2017-2018 layout)
    lines = [ln for ln in lines if ln and not NO_VALUE.match(ln)]
    out = []
    if any(TIME_FRAME.search(ln) for ln in lines):
        text = "\n".join(lines)
        items = list(TIME_FRAME_ITEM.finditer(text))
        start = 0
        for i, item in enumerate(items):
            measure = _strip_numbering(" ".join(text[start:item.start()].split()))
            # the rest of the line after the time frame describes this item; the next measure starts on a new line
            # (two items on one line cannot be told apart from a description: the old split is kept there)
            nxt = items[i + 1].start() if i + 1 < len(items) else len(text)
            eol = text.find("\n", item.end(), nxt)
            if eol >= 0:
                desc_end, start = eol, eol + 1
            elif i + 1 == len(items):
                desc_end, start = len(text), len(text)
            else:
                desc_end, start = item.end(), item.end()
            if measure:
                rec = {"measure": measure, "timeFrame": " ".join(item.group(1).split())}
                description = " ".join(text[item.end():desc_end].split())
                if description:
                    rec["description"] = description
                out.append(rec)
        return out
    items: list[str] = []
    for ln in lines:
        ln = _strip_numbering(ln)
        if not ln:
            continue
        # a line that starts in lower case after a line without final punctuation continues the same outcome
        if items and ln[0].islower() and not re.search(r"[.;:!?]$", items[-1]):
            items[-1] = f"{items[-1]} {ln}"
        else:
            items.append(ln)
    return [{"measure": m, "timeFrame": None, "time_frame_missing": True} for m in items]


OUTCOME_HEAD = re.compile(r"^(?:(Current|Original)\s+)?(Primary|Secondary|Other(?:\s+Pre-?specified)?)\s+Outcome\s+"
                          r"Measures?\s*(?:ICMJE)?\s*[†*]?\s*:?\s*(?:\(submitted:[^)]*\))?\s*$", re.I)
OUTCOME_END = re.compile(
    r"^(?:(?:Change History|Detailed Description|Descriptive Information|Brief Summary|Study Design|Study Type|"
    r"Eligibility(?: Criteria)?|Criteria|Recruitment Information|Administrative Information|Arms and Interventions|"
    r"Arms?\s+Assigned Interventions|Study Arms?|Conditions?|Interventions?|Publications?|Contacts and Locations|"
    r"More Information|Sponsors and Collaborators|Investigators|Responsible Party|Go to|Top of Page|Outcome Measures|"
    r"Tracking Information|Biospecimen\w*|Study Description|Ages Eligible for Study|Groups/Cohorts|Arms|Study Results)"
    r"\s*(?:ICMJE)?\s*[†*]?\s*:?\s*$|Complete list of historical versions|"
    r"(?:Estimated |Actual )?(?:Enrollment|Study Start Date|Study Completion Date|Primary Completion Date|Last Updated|"
    r"First Received|First Posted|Record Verification)\s*(?:ICMJE)?\s*[†*]?\s*(?::.*)?$|"   # "Enrollment:", not "Enrollment rate"
    r"[A-Z][\w ,/()-]{0,60}\s(?:ICMJE|†)\s*:?\s*$)", re.I)   # any other heading of the tabular view ("Brief Title ICMJE")


def outcome_sections(text: str) -> list[dict]:
    """Outcome sections of a legacy page, cut at the next heading: [{which: current|original|'', kind: primary|
    secondary|other, lines}]. The tabular view lists Current and Original outcomes and a Change History between them;
    none of these may run into the primary list."""
    out, cur = [], None
    for line in text.split("\n"):
        s = line.strip()
        m = OUTCOME_HEAD.match(s)
        if m:
            cur = {"which": (m.group(1) or "").lower(), "kind": m.group(2).split()[0].lower(), "lines": []}
            out.append(cur)
            continue
        if cur is not None and OUTCOME_END.match(s):
            cur = None
            continue
        if cur is not None:
            cur["lines"].append(s)
    return out


def legacy_outcomes(text: str) -> tuple[list[dict], list[dict], str]:
    """(primary, secondary, how). Current and plain sections first; outcomes of an Original section (as first
    registered, shown with the current ones) are kept with original=True. Pages without a recognised heading fall back
    to the earlier block search."""
    secs = outcome_sections(text)
    if not any(x["kind"] == "primary" for x in secs):
        prim = _outcomes(_section(text, r"(?:Current )?Primary Outcome Measures?(?: ICMJE)?", STOPS) or "")
        sec = _outcomes(_section(text, r"(?:Current )?Secondary Outcome Measures?(?: ICMJE)?", STOPS) or "")
        return prim, sec, "block_search"

    def collect(kind):
        items = []
        for x in sorted((x for x in secs if x["kind"] == kind), key=lambda x: x["which"] == "original"):
            for o in _outcomes("\n".join(x["lines"])):
                items.append({**o, **({"original": True} if x["which"] == "original" else {})})
        return items
    return collect("primary"), collect("secondary"), "sections"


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
    cell = re.sub(r"(?i)<br\s*/?>|</(p|li|div|span)>|<div\b[^>]*>", "\n", cell)
    cell = htmlmod.unescape(re.sub(r"<[^>]+>", " ", cell))
    return [" ".join(x.split()) for x in cell.split("\n") if x.strip()]


ARM_TYPES = r"Experimental|Active Comparator|Placebo Comparator|Sham Comparator|No Intervention|Other"
INTERVENTION_TYPES = (r"Drug|Device|Biological|Procedure|Radiation|Behavioral|Genetic|Dietary Supplement|"
                      r"Combination Product|Diagnostic Test|Other")


def arms_from_table(raw: str) -> list[dict]:
    """Legacy 'Arm | Intervention/treatment' table (classic site, ~2017-2023) and the older 'Arms | Assigned
    Interventions' table (~2008-2012, header cells as <td>, arms as '1: Experimental'): one row per arm group."""
    for m in re.finditer(r"(?is)<table\b(.*?)</table>", raw):
        tab = m.group(1)
        heads = [" ".join(_cell_lines(h)) for h in re.findall(r"(?is)<th[^>]*>(.*?)</th>", tab)]
        rows = re.findall(r"(?is)<tr[^>]*>(.*?)</tr>", tab)
        header_row = None
        if not heads and rows:
            heads = [" ".join(_cell_lines(h)) for h in re.findall(r"(?is)<td[^>]*>(.*?)</td>", rows[0])]
            header_row = 0
        idx = next((i for i in range(len(heads) - 1) if re.match(r"(?i)^arms?$", heads[i])
                    and re.search(r"(?i)intervention", heads[i + 1])), None)
        if idx is None:
            continue
        arms = []
        for j, tr in enumerate(rows):
            if j == header_row:
                continue
            cells = re.findall(r"(?is)<td[^>]*>(.*?)</td>", tr)
            if not cells:
                continue
            first = _cell_lines(cells[0])
            if not first:
                continue
            hm = re.match(rf"(?i)^({ARM_TYPES})\s*:\s*(.+)$", first[0])
            old_style = None if hm else re.match(rf"(?i)^(.+?)\s*:\s*({ARM_TYPES})\s*$", first[0])
            if old_style:
                arms.append({"label": old_style.group(1).strip(),
                             "type": old_style.group(2).upper().replace(" ", "_"),
                             "description": " ".join(first[1:]) or None,
                             "interventions": [f"{im.group(1)}: {im.group(2).strip()}" for line in
                                               (_cell_lines(cells[1]) if len(cells) > 1 else [])
                                               if (im := re.match(rf"(?i)^({INTERVENTION_TYPES})\s*:\s*(.+)$", line))]})
                continue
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


CRITERIA_STOPS = ["Contacts and Locations", "Contacts", "Locations", "Sponsors and Collaborators", "More Information",
                  "Investigators", "Administrative Information", r"Sex/Gender(?:\s+ICMJE)?", r"Genders?(?:\s+ICMJE)?",
                  r"Sexes(?:\s+ICMJE)?", r"Ages(?:\s+ICMJE)?", r"Accepts Healthy Volunteers(?:\s+ICMJE)?",
                  r"Listed Location Countries(?:\s+ICMJE)?", r"Removed Location Countries",
                  r"[A-Z][\w ,/()-]{0,60}\s(?:ICMJE|†)"]


def meta_from_legacy(raw: str) -> dict:
    text = page_text(raw)
    stops = STOPS
    prim, sec, how = legacy_outcomes(text)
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
    # "Eligibility Criteria ICMJE" (tabular view, followed by Sex/Gender, Ages, ...), else "Criteria" (classic view);
    # a heading line in the page's table of contents ("Eligibility Criteria" right before "Contacts and Locations")
    # gives no text and is skipped
    # a "Criteria" line can also occur in a description: of the sections found, the first that lists inclusion or
    # exclusion criteria is taken, else the first one found
    found = []
    for start in (r"Eligibility\s+Criteria\s+ICMJE\s*[†*]?", r"Criteria", r"Eligibility\s+Criteria"):
        for m in re.finditer(rf"(?is)(?:^|\n){start}\s*:?\s*\n?(.*?)(?=\n(?:{'|'.join(CRITERIA_STOPS)})\s*:?\s*(?:\n|$)|$)",
                             text):
            c = re.sub(r"^(?:\s*(?:ICMJE|[†*])\s*(?:\n|$))+", "", m.group(1))   # the heading's marker on its own line
            first = c.strip().split("\n", 1)[0]
            if c.strip() and not re.fullmatch(rf"(?i)(?:{'|'.join(CRITERIA_STOPS)})\s*:?", first) \
                    and not re.fullmatch(r"(?is)\s*(?:not provided|none)\.?\s*", c):
                found.append(c)
    crit = next((c for c in found if re.search(r"(?i)\b(?:inclusion|exclusion)\b", c)), found[0] if found else None)
    cond = _field(text, r"Conditions?(?: ICMJE)?")
    return {
        "arms": arms, "interventions": inter, "conditions": [c.strip() for c in re.split(r";|\n", cond)] if cond else [],
        "eligibility": {"criteria": crit.strip()[:20000] if crit else None, "sex": _field(text, LEGACY_LABELS["sex"]),
                        "ages": _field(text, LEGACY_LABELS["ages"]),
                        "healthy_volunteers": _field(text, LEGACY_LABELS["healthy_volunteers"])},
        "design": {k: _field(text, LEGACY_LABELS[k]) for k in ("study_type", "allocation", "intervention_model", "masking",
                                                              "primary_purpose", "phases", "enrollment")},
        "primary_outcomes": prim, "secondary_outcomes": sec, "outcome_parse": how,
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
    r.add_argument("--measurements", action="store_true", help="group values of the outcome measures instead")
    r.add_argument("--descriptions", action="store_true", help="titles and descriptions of the outcome measures instead")
    m = sub.add_parser("meta"); m.add_argument("--snapshots", type=Path, action="append", default=[])
    m.add_argument("--raw", type=Path, action="append", default=[]); m.add_argument("--raw-log", type=Path, action="append", default=[])
    m.add_argument("--decisions", type=Path, required=True); m.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    if a.cmd == "results":
        ncts = [x.strip() for x in a.ncts.read_text().split() if x.strip()]
        slim = slim_measurements if a.measurements else slim_descriptions if a.descriptions else None
        print(json.dumps(fetch_results(ncts, a.out, a.pause, slim)))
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
