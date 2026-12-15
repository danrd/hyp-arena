"""Multi-domain open-access PMC systematic review harvester & JATS table parser.

Harvests Creative-Commons / Public-Domain systematic reviews & meta-analyses from PubMed Central
across 6 balanced non-infectious biomedical domains (`aging_geroscience`, `cardiovascular`,
`metabolic_endocrine`, `neurology_psychiatry`, `oncology`, `musculoskeletal_immune`), saves the
raw gzipped JATS XMLs + manifest separately (e.g. `longevity-kg/systematic_reviews/`), and parses:
  1. Literature search cutoff date `T` from Methods/Abstract text.
  2. `<ref-list>` metadata (`rid -> {pmid, doi, first_author, year, title}`).
  3. Included-studies tables -> linked primary study PMIDs.
  4. Textual Risk-of-Bias tables (RoB 2 / Cochrane RoB 1) -> human domain-level judgments linked to
     each included trial's PMID.

All parsing (`parse_jats_bytes`) runs deterministically offline on saved `.xml.gz` files so
downstream benchmarks (Stage 3 Search + Stage 7B RoB Threats) are reproducible without network.

Usage:
    python -m scripts.validation.sysreview_harvest harvest --out-dir /path/to/longevity-kg/systematic_reviews
    python -m scripts.validation.sysreview_harvest parse --in-dir /path/to/longevity-kg/systematic_reviews
"""
from __future__ import annotations

import argparse
import collections
import gzip
import hashlib
import json
import re
import time
import unicodedata
from pathlib import Path
from typing import Any, Optional

import httpx

from hyparena.tools import jats

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

# 6 balanced non-infectious biomedical domains (aging is one slice, not the whole benchmark)
DOMAIN_QUERIES: dict[str, str] = {
    "aging_geroscience": (
        '("systematic review"[Title] OR "meta-analysis"[Title]) '
        'AND ("randomization process"[Body - All Words] OR "allocation concealment"[Body - All Words]) '
        'AND ("sarcopenia"[Title] OR "frailty"[Title] OR "older adults"[Title] OR "elderly"[Title] '
        'OR "aging"[Title] OR "ageing"[Title] OR "longevity"[Title]) '
        'AND open access[filter] AND 2019:2025[pdat]'
    ),
    "cardiovascular": (
        '("systematic review"[Title] OR "meta-analysis"[Title]) '
        'AND ("randomization process"[Body - All Words] OR "allocation concealment"[Body - All Words]) '
        'AND ("heart failure"[Title] OR "hypertension"[Title] OR "atrial fibrillation"[Title] '
        'OR "coronary"[Title] OR "hyperlipidemia"[Title] OR "atherosclerosis"[Title]) '
        'AND open access[filter] AND 2019:2025[pdat]'
    ),
    "metabolic_endocrine": (
        '("systematic review"[Title] OR "meta-analysis"[Title]) '
        'AND ("randomization process"[Body - All Words] OR "allocation concealment"[Body - All Words]) '
        'AND ("type 2 diabetes"[Title] OR "obesity"[Title] OR "osteoporosis"[Title] '
        'OR "fatty liver"[Title] OR "NAFLD"[Title] OR "MASLD"[Title] OR "metabolic syndrome"[Title]) '
        'AND open access[filter] AND 2019:2025[pdat]'
    ),
    "neurology_psychiatry": (
        '("systematic review"[Title] OR "meta-analysis"[Title]) '
        'AND ("randomization process"[Body - All Words] OR "allocation concealment"[Body - All Words]) '
        'AND ("Alzheimer"[Title] OR "dementia"[Title] OR "Parkinson"[Title] OR "stroke"[Title] '
        'OR "depression"[Title] OR "migraine"[Title] OR "cognitive"[Title]) '
        'AND open access[filter] AND 2019:2025[pdat]'
    ),
    "oncology": (
        '("systematic review"[Title] OR "meta-analysis"[Title]) '
        'AND ("randomization process"[Body - All Words] OR "allocation concealment"[Body - All Words]) '
        'AND ("breast cancer"[Title] OR "colorectal cancer"[Title] OR "lung cancer"[Title] '
        'OR "prostate cancer"[Title] OR "melanoma"[Title] OR "carcinoma"[Title]) '
        'AND open access[filter] AND 2019:2025[pdat]'
    ),
    "musculoskeletal_immune": (
        '("systematic review"[Title] OR "meta-analysis"[Title]) '
        'AND ("randomization process"[Body - All Words] OR "allocation concealment"[Body - All Words]) '
        'AND ("osteoarthritis"[Title] OR "rheumatoid arthritis"[Title] OR "low back pain"[Title] '
        'OR "psoriasis"[Title] OR "ulcerative colitis"[Title] OR "Crohn"[Title]) '
        'AND open access[filter] AND 2019:2025[pdat]'
    ),
}

# Safety exclusion filter (consistent with longevity-kg/pool/ safety rules: exclude infectious agents/pathogens/toxins)
SAFETY_EXCLUDE_RE = re.compile(
    r"\b(?:covid[- ]?19|sars[- ]?cov|coronavirus|influenza|hiv|aids|hepatitis\s+[abcde]|tuberculosis|"
    r"malaria|dengue|ebola|zika|sepsis|septic\s+shock|pneumonia|bacteremia|fungemia|candidiasis|"
    r"antimicrobial|antibiotic|antiviral|antifungal|vaccine|vaccination|immunization|pathogen|"
    r"botulinum\s+toxin|ricin|anthrax|staphylococcus|streptococcus|clostridium|pseudomonas|"
    r"helicobacter|herpes|papillomavirus|hpv|cytomegalovirus|epstein[- ]barr|infectious\s+disease)\b",
    re.I,
)

MONTHS = {
    "jan": 1, "january": 1, "feb": 2, "february": 2, "mar": 3, "march": 3,
    "apr": 4, "april": 4, "may": 5, "jun": 6, "june": 6, "jul": 7, "july": 7,
    "aug": 8, "august": 8, "sep": 9, "sept": 9, "september": 9,
    "oct": 10, "october": 10, "nov": 11, "november": 11, "dec": 12, "december": 12,
}
_MONTH_END = {1: 31, 2: 28, 3: 31, 4: 30, 5: 31, 6: 30, 7: 31, 8: 31, 9: 30, 10: 31, 11: 30, 12: 31}

_MONTH_PAT = "|".join(sorted(MONTHS.keys(), key=len, reverse=True))

_SEARCH_DATE_PATTERNS = [
    # "from inception to March 15, 2023" / "up to July 2024" / "through December 31, 2022"
    re.compile(
        rf"(?:up\s+to|until|through|to|through\s+the\s+end\s+of|prior\s+to|ending(?:\s+on)?|searched\s+(?:in|on))\s+"
        rf"(?:the\s+end\s+of\s+)?(?:(?P<d1>\d{{1,2}})\s+)?(?P<m1>{_MONTH_PAT})\.?\s*(?:(?P<d2>\d{{1,2}}),?\s*)?(?P<y1>20\d{{2}})\b",
        re.I,
    ),
    # "from inception to 2023-05-31" or "to 15/03/2023"
    re.compile(
        r"(?:up\s+to|until|through|to)\s+(?P<y1>20\d{2})-(?P<mnum>0?[1-9]|1[0-2])(?:-(?P<d1>0?[1-9]|[12]\d|3[01]))?\b",
        re.I,
    ),
    # "searched ... in May 2023"
    re.compile(
        rf"(?:literature\s+search|electronic\s+search|databases?\s+were\s+searched|systematic\s+search)[^.{{}}]{{0,160}}?"
        rf"(?:(?P<d1>\d{{1,2}})\s+)?(?P<m1>{_MONTH_PAT})\.?\s*(?:(?P<d2>\d{{1,2}}),?\s*)?(?P<y1>20\d{{2}})\b",
        re.I,
    ),
]

# Canonical RoB domain column detectors (supports RoB 2 and Cochrane RoB 1)
_ROB_COL_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("randomization_process", re.compile(
        r"\b(?:randomi[sz]ation(?:\s+process)?|random\s+sequence|sequence\s+generation|\bD1\b|selection\s+bias|domain\s*1)\b", re.I
    )),
    ("allocation_concealment", re.compile(r"\ballocation\s+concealment\b", re.I)),
    ("deviations", re.compile(
        r"\b(?:deviations?\s+from\s+intended|intended\s+intervention|\bD2\b|domain\s*2)\b", re.I
    )),
    ("blinding_participants", re.compile(
        r"\b(?:blinding\s+of\s+participants|performance\s+bias|participants\s+and\s+personnel|use\s+of\s+blinding)\b", re.I
    )),
    ("blinding_assessors", re.compile(
        r"\b(?:blinding\s+of\s+outcome|detection\s+bias|outcome\s+assess(?:or|ment)|measurement\s+of\s+(?:the\s+)?outcomes?|\bD4\b|domain\s*4)\b", re.I
    )),
    ("missing_outcome_data", re.compile(
        r"\b(?:missing\s+outcome\s+data|incomplete\s+outcome|attrition\s+bias|\bD3\b|domain\s*3)\b", re.I
    )),
    ("selective_reporting", re.compile(
        r"\b(?:selection\s+of\s+(?:the\s+)?reported|selective\s+reporting|reporting\s+bias|\bD5\b|domain\s*5)\b", re.I
    )),
    ("overall", re.compile(r"\b(?:overall(?:\s+risk|\s+bias|\s+judg|\s+rob)?|total\s+risk)\b", re.I)),
]


def _norm_surname(text: str) -> str:
    s = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode("ascii").lower()
    s = re.sub(r"[^a-z]", "", s)
    return s


def _extract_license(meta) -> Optional[str]:
    if meta is None:
        return None
    lic_el = meta.find(".//license")
    if lic_el is None:
        return None
    hrefs = [v for k, v in lic_el.attrib.items() if k.endswith("href")]
    for ext in lic_el.findall(".//ext-link"):
        hrefs.extend(v for k, v in ext.attrib.items() if k.endswith("href"))
    for h in hrefs:
        code = jats.license_code(h)
        if code:
            return code
    return jats.license_code(jats.inline(lic_el))


def _extract_pub_date(meta) -> str:
    if meta is None:
        return ""
    for ptype in ("epub", "ppub", "collection", None):
        for pd in meta.findall("pub-date"):
            if ptype is not None and pd.get("pub-type") != ptype and pd.get("date-type") != ptype:
                continue
            y = jats.inline(pd.find("year"))
            if not re.fullmatch(r"(?:19|20)\d{2}", y):
                continue
            m = jats.inline(pd.find("month"))
            d = jats.inline(pd.find("day"))
            mi = int(m) if m.isdigit() and 1 <= int(m) <= 12 else MONTHS.get(m.lower().rstrip("."), 1)
            di = int(d) if d.isdigit() and 1 <= int(d) <= 31 else 1
            return f"{int(y):04d}-{mi:02d}-{di:02d}"
    return ""


def extract_search_date(text: str, pub_date: str = "") -> Optional[str]:
    """Extract the review's latest literature search cutoff date `T` (YYYY-MM-DD) from Methods/Abstract."""
    candidates: list[str] = []
    pub_year = int(pub_date[:4]) if len(pub_date) >= 4 and pub_date[:4].isdigit() else 2026
    for pat in _SEARCH_DATE_PATTERNS:
        for m in pat.finditer(text or ""):
            gd = m.groupdict()
            y = int(gd["y1"])
            if y < 2005 or y > pub_year:
                continue
            if gd.get("mnum"):
                mo = int(gd["mnum"])
            else:
                mo = MONTHS.get((gd.get("m1") or "").lower().rstrip("."), 0)
            if not 1 <= mo <= 12:
                continue
            day_s = gd.get("d1") or gd.get("d2")
            day = int(day_s) if (day_s and day_s.isdigit() and 1 <= int(day_s) <= 31) else _MONTH_END[mo]
            day = min(day, _MONTH_END[mo])
            dt = f"{y:04d}-{mo:02d}-{day:02d}"
            if not pub_date or dt <= pub_date:
                candidates.append(dt)
    if not candidates:
        return None
    return max(candidates)


def parse_rob_judgment(cell_text: str) -> Optional[str]:
    """Normalize a RoB table cell into `low` | `some_concerns` | `high`, or None if unreadable."""
    raw = (cell_text or "").strip()
    if not raw:
        return None
    low = re.sub(r"\s+", " ", raw.lower()).strip(" .,:;*†‡")
    # Symbol-only Cochrane encodings
    if low in ("+", "l", "low", "low risk", "low risk of bias", "yes", "y", "green"):
        return "low"
    if low in ("?", "u", "m", "sc", "s", "some concerns", "some concern", "unclear", "unclear risk",
               "unclear risk of bias", "moderate", "moderate risk", "yellow", "amber", "neutral"):
        return "some_concerns"
    if low in ("-", "−", "h", "high", "high risk", "high risk of bias", "no", "n", "red", "critical", "serious"):
        return "high"
    # Phrase-prefix matching (avoid matching long prose paragraphs)
    if len(low) <= 45:
        if re.search(r"\blow(?:\s+risk)?\b", low) and not re.search(r"\b(?:high|some\s+concern|unclear)\b", low):
            return "low"
        if re.search(r"\b(?:some\s+concerns?|unclear(?:\s+risk)?|moderate(?:\s+risk)?)\b", low) and not re.search(r"\bhigh\b", low):
            return "some_concerns"
        if re.search(r"\b(?:high(?:\s+risk)?|serious|critical)\b", low) and not re.search(r"\blow\b", low):
            return "high"
    return None


def _parse_ref_list(art) -> tuple[dict[str, dict[str, Any]], dict[tuple[str, int], list[dict[str, Any]]]]:
    by_rid: dict[str, dict[str, Any]] = {}
    by_ay: dict[tuple[str, int], list[dict[str, Any]]] = collections.defaultdict(list)
    for ref in art.findall(".//ref-list//ref"):
        rid = ref.get("id") or ""
        pmid_el = ref.find(".//pub-id[@pub-id-type='pmid']")
        doi_el = ref.find(".//pub-id[@pub-id-type='doi']")
        pmid = re.sub(r"\D", "", jats.inline(pmid_el)) if pmid_el is not None else ""
        doi = jats.inline(doi_el).lower().removeprefix("https://doi.org/") if doi_el is not None else ""
        year_el = ref.find(".//year")
        year_m = re.search(r"\b((?:19|20)\d{2})\b", jats.inline(year_el) if year_el is not None else jats.inline(ref))
        year = int(year_m.group(1)) if year_m else None
        surname_el = ref.find(".//surname")
        if surname_el is not None:
            surname = _norm_surname(jats.inline(surname_el))
        else:
            txt = jats.inline(ref)
            m_au = re.match(r"^(?:\d+\.?\s*)?([A-Za-zÀ-ÿ'-]{2,30})\b", txt)
            surname = _norm_surname(m_au.group(1)) if m_au else ""
        title_el = ref.find(".//article-title")
        title = jats.inline(title_el) if title_el is not None else ""
        info = {"rid": rid, "pmid": pmid, "doi": doi, "surname": surname, "year": year, "title": title}
        if rid:
            by_rid[rid] = info
        if surname and year:
            by_ay[(surname, year)].append(info)
    return by_rid, by_ay


def _resolve_row_refs(tr, first_cell_text: str, by_rid: dict, by_ay: dict) -> list[dict[str, Any]]:
    """Link a JATS table row to `<ref-list>` entries via `<xref ref-type='bibr'>` first, then exact (surname, year)."""
    found: list[dict[str, Any]] = []
    seen_rids: set[str] = set()
    for xr in tr.findall(".//xref[@ref-type='bibr']"):
        for rid in (xr.get("rid") or "").split():
            if rid in by_rid and rid not in seen_rids:
                seen_rids.add(rid)
                found.append(by_rid[rid])
    if found:
        return found
    # Unambiguous (surname, year) fallback on the study label cell
    ym = re.search(r"\b((?:19|20)\d{2})\b", first_cell_text or "")
    am = re.match(r"^\s*([A-Za-zÀ-ÿ'-]{2,30})\b", first_cell_text or "")
    if ym and am:
        key = (_norm_surname(am.group(1)), int(ym.group(1)))
        matches = by_ay.get(key) or []
        if len(matches) == 1:
            return [matches[0]]
    return []


def _extract_table_headers(tw) -> list[str]:
    thead = tw.find(".//thead")
    if thead is None:
        first_tr = tw.find(".//tr")
        if first_tr is None:
            return []
        return [jats.inline(c) for c in first_tr.findall("./*")]
    trs = thead.findall("tr")
    if not trs:
        return []
    # Use the leaf-most header row if multi-row headers exist and have more cells
    best = max(trs, key=lambda r: len(r.findall("./*")))
    return [jats.inline(c) for c in best.findall("./*")]


def _detect_rob_columns(headers: list[str]) -> dict[int, str]:
    col_map: dict[int, str] = {}
    used: set[str] = set()
    for idx, h in enumerate(headers):
        h_clean = re.sub(r"([a-zA-Z])[-‐‑]\s*([a-zA-Z])", r"\1\2", h or "")
        for dom_name, rx in _ROB_COL_PATTERNS:
            if dom_name not in used and rx.search(h_clean):
                col_map[idx] = dom_name
                used.add(dom_name)
                break
    return col_map


def parse_jats_bytes(raw_xml: bytes, *, domain: str = "unknown") -> Optional[dict[str, Any]]:
    """Parse one JATS XML article (deterministically, offline) into structured review + included PMIDs + RoB table rows."""
    try:
        root = jats.xml(raw_xml)
    except Exception:
        return None
    art = root if root.tag == "article" else root.find(".//article")
    if art is None:
        return None
    meta = art.find(".//article-meta")
    if meta is None:
        return None
    ids = jats.jats_ids(meta)
    pmcid = ids.get("pmcid", "")
    if not pmcid:
        return None
    lic = _extract_license(meta)
    title = jats.inline(meta.find(".//article-title"))
    abstract = jats.inline(meta.find(".//abstract"))
    pub_date = _extract_pub_date(meta)

    if SAFETY_EXCLUDE_RE.search(f"{title} {abstract}"):
        return {"pmcid": pmcid, "safety": "excluded", "title": title}

    # Extract methods + abstract text to find exact search date T
    methods_parts = [abstract]
    for sec in art.findall(".//body//sec"):
        stitle = jats.inline(sec.find("title")).lower()
        if any(k in stitle for k in ("method", "search", "eligib", "strategy", "data source")):
            methods_parts.append(jats.inline(sec))
    search_date = extract_search_date(" ".join(methods_parts), pub_date=pub_date)

    by_rid, by_ay = _parse_ref_list(art)
    included_pmids: dict[str, dict[str, Any]] = {}
    rob_rows: list[dict[str, Any]] = []
    rob_tool = ""

    for tw in art.findall(".//table-wrap"):
        cap = jats.inline(tw.find("caption"))
        cap_low = cap.lower()
        headers = _extract_table_headers(tw)
        tbody = tw.find(".//tbody")
        trs = tbody.findall("tr") if tbody is not None else tw.findall(".//tr")[1:]
        if not trs or not headers:
            continue

        rob_cols = _detect_rob_columns(headers)
        is_rob = len(rob_cols) >= 3 or (
            len(rob_cols) >= 2 and any(k in cap_low for k in ("risk of bias", "rob 2", "rob2", "rob-2", "quality assessment"))
        )
        is_included = any(
            k in cap_low
            for k in ("characteristic", "included stud", "included trial", "summary of stud", "summary of trial",
                      "baseline characteristic", "study design", "overview of included")
        ) or (
            headers and re.search(r"\b(?:study|author|trial|first\s+author)\b", headers[0], re.I)
            and any(re.search(r"\b(?:intervention|control|population|sample|design|outcome|participants|n\b)\b", h, re.I) for h in headers[1:])
        )

        if is_rob:
            rob_tool = "rob2" if ("deviations" in rob_cols.values() or "randomization_process" in rob_cols.values()) else "cochrane_rob1"
            for tr in trs:
                cells = [jats.inline(c) for c in tr.findall("./*")]
                if not cells or len(cells) < max(rob_cols.keys()) + 1:
                    continue
                study_label = cells[0]
                if not study_label or re.match(r"^(?:total|overall|summary|mean|author|study)\b", study_label, re.I):
                    continue
                judgments: dict[str, str] = {}
                for c_idx, dom_name in rob_cols.items():
                    j = parse_rob_judgment(cells[c_idx])
                    if j is not None:
                        judgments[dom_name] = j
                if len(judgments) < 2:
                    continue
                refs = _resolve_row_refs(tr, study_label, by_rid, by_ay)
                pmid_ref = next((r for r in refs if r.get("pmid")), None)
                if pmid_ref is None:
                    continue
                pmid = pmid_ref["pmid"]
                rob_rows.append(
                    {
                        "study_label": study_label,
                        "pmid": pmid,
                        "doi": pmid_ref.get("doi", ""),
                        "year": pmid_ref.get("year"),
                        "title": pmid_ref.get("title", ""),
                        "rob_tool": rob_tool,
                        "domains": judgments,
                        "table_caption": cap[:180],
                    }
                )
                included_pmids.setdefault(
                    pmid,
                    {
                        "pmid": pmid,
                        "doi": pmid_ref.get("doi", ""),
                        "year": pmid_ref.get("year"),
                        "study_label": study_label,
                        "title": pmid_ref.get("title", ""),
                        "from_table": "rob",
                    },
                )
        elif is_included:
            for tr in trs:
                cells = [jats.inline(c) for c in tr.findall("./*")]
                if not cells:
                    continue
                study_label = cells[0]
                if not study_label or re.match(r"^(?:total|overall|summary|mean)\b", study_label, re.I):
                    continue
                refs = _resolve_row_refs(tr, study_label, by_rid, by_ay)
                for r in refs:
                    pmid = r.get("pmid")
                    if pmid:
                        included_pmids.setdefault(
                            pmid,
                            {
                                "pmid": pmid,
                                "doi": r.get("doi", ""),
                                "year": r.get("year"),
                                "study_label": study_label,
                                "title": r.get("title", ""),
                                "from_table": "included",
                            },
                        )

    # Deduplicate rob_rows per pmid (keep row with most parsed domains)
    dedup_rob: dict[str, dict[str, Any]] = {}
    for rr in rob_rows:
        prev = dedup_rob.get(rr["pmid"])
        if prev is None or len(rr["domains"]) > len(prev["domains"]):
            dedup_rob[rr["pmid"]] = rr

    return {
        "pmcid": pmcid,
        "pmid": ids.get("pmid", ""),
        "doi": ids.get("doi", ""),
        "domain": domain,
        "license": lic,
        "source_url": f"https://pmc.ncbi.nlm.nih.gov/articles/{pmcid}/",
        "pub_date": pub_date,
        "search_date": search_date,
        "title": title,
        "abstract": abstract,
        "safety": "ok",
        "rob_tool": rob_tool,
        "included_studies": list(included_pmids.values()),
        "rob_trials": list(dedup_rob.values()),
        "n_included": len(included_pmids),
        "n_rob_trials": len(dedup_rob),
    }


def _split_article_xmls(bundle_xml: bytes) -> list[tuple[str, bytes]]:
    """Split a multi-article PMC efetch XML bundle into individual `<article>...</article>` UTF-8 byte strings."""
    import xml.etree.ElementTree as ET
    root = jats.xml(bundle_xml)
    out: list[tuple[str, bytes]] = []
    for art in root.findall(".//article"):
        meta = art.find(".//article-meta")
        ids = jats.jats_ids(meta) if meta is not None else {}
        pmcid = ids.get("pmcid", "")
        if pmcid:
            out.append((pmcid, ET.tostring(art, encoding="utf-8", xml_declaration=True)))
    return out


def harvest_reviews(
    out_dir: Path,
    *,
    per_domain_scan: int = 45,
    min_included: int = 4,
    batch_size: int = 15,
    sleep_s: float = 0.4,
) -> dict[str, Any]:
    """Harvest open-access CC systematic reviews across all 6 biomedical domains into `out_dir`."""
    jats_dir = out_dir / "jats"
    jats_dir.mkdir(parents=True, exist_ok=True)
    parsed_dir = out_dir / "parsed"
    parsed_dir.mkdir(parents=True, exist_ok=True)

    client = httpx.Client(timeout=35.0)
    seen_pmcids: set[str] = set()
    manifest: list[dict[str, Any]] = []
    stats: dict[str, dict[str, int]] = {}

    try:
        for domain, query in DOMAIN_QUERIES.items():
            d_stats = {"scanned": 0, "kept": 0, "with_rob": 0, "rob_trials": 0, "with_search_date": 0, "included_studies": 0}
            r = client.get(
                f"{EUTILS}/esearch.fcgi",
                params={"db": "pmc", "term": query, "retmode": "json", "retmax": str(per_domain_scan), "tool": "hyp-arena"},
            )
            r.raise_for_status()
            idlist = r.json().get("esearchresult", {}).get("idlist") or []
            time.sleep(sleep_s)

            for start in range(0, len(idlist), batch_size):
                chunk = [x for x in idlist[start:start + batch_size] if f"PMC{x}" not in seen_pmcids]
                if not chunk:
                    continue
                try:
                    fx = client.get(
                        f"{EUTILS}/efetch.fcgi",
                        params={"db": "pmc", "id": ",".join(chunk), "retmode": "xml", "tool": "hyp-arena"},
                    )
                    fx.raise_for_status()
                except httpx.HTTPError:
                    time.sleep(1.5)
                    continue
                time.sleep(sleep_s)

                for pmcid, art_bytes in _split_article_xmls(fx.content):
                    if pmcid in seen_pmcids:
                        continue
                    seen_pmcids.add(pmcid)
                    d_stats["scanned"] += 1
                    parsed = parse_jats_bytes(art_bytes, domain=domain)
                    if not parsed or parsed.get("safety") != "ok":
                        continue
                    if not parsed.get("license"):
                        continue
                    # Keep reviews that provide either a textual RoB table (>=3 trials) OR clean included studies (>=min_included with search_date)
                    has_rob = parsed["n_rob_trials"] >= 3
                    has_inc = parsed["n_included"] >= min_included and bool(parsed.get("search_date"))
                    if not (has_rob or has_inc):
                        continue

                    gz_path = jats_dir / f"{pmcid}.xml.gz"
                    gz_path.write_bytes(gzip.compress(art_bytes, compresslevel=6, mtime=0))
                    xml_sha = hashlib.sha256(art_bytes).hexdigest()
                    parsed["xml_sha256"] = xml_sha
                    (parsed_dir / f"{pmcid}.json").write_text(
                        json.dumps(parsed, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
                    )
                    manifest.append(
                        {
                            "pmcid": pmcid,
                            "pmid": parsed["pmid"],
                            "doi": parsed["doi"],
                            "domain": domain,
                            "license": parsed["license"],
                            "source_url": parsed["source_url"],
                            "pub_date": parsed["pub_date"],
                            "search_date": parsed["search_date"],
                            "title": parsed["title"],
                            "rob_tool": parsed["rob_tool"],
                            "n_included": parsed["n_included"],
                            "n_rob_trials": parsed["n_rob_trials"],
                            "has_rob_table": has_rob,
                            "has_search_target": has_inc,
                            "safety": "ok",
                            "xml_sha256": xml_sha,
                        }
                    )
                    d_stats["kept"] += 1
                    d_stats["with_rob"] += int(has_rob)
                    d_stats["rob_trials"] += parsed["n_rob_trials"]
                    d_stats["with_search_date"] += int(bool(parsed.get("search_date")))
                    d_stats["included_studies"] += parsed["n_included"]
            stats[domain] = d_stats
            print(f"[{domain}] {d_stats}", flush=True)
    finally:
        client.close()

    manifest.sort(key=lambda x: (x["domain"], x["pmcid"]))
    with (out_dir / "manifest.jsonl").open("w", encoding="utf-8") as fh:
        for row in manifest:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")

    summary = {
        "n_reviews": len(manifest),
        "n_with_rob_table": sum(1 for r in manifest if r["has_rob_table"]),
        "total_rob_trials": sum(r["n_rob_trials"] for r in manifest),
        "n_with_search_target": sum(1 for r in manifest if r["has_search_target"]),
        "total_included_studies": sum(r["n_included"] for r in manifest),
        "by_domain": stats,
    }
    (out_dir / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return summary


def reparse_local(in_dir: Path) -> dict[str, Any]:
    """Deterministically re-parse all saved `jats/*.xml.gz` offline using manifest domain assignments."""
    domain_by_pmc: dict[str, str] = {}
    mpath = in_dir / "manifest.jsonl"
    if mpath.exists():
        for line in mpath.read_text(encoding="utf-8").splitlines():
            if line.strip():
                row = json.loads(line)
                domain_by_pmc[row["pmcid"]] = row.get("domain", "unknown")

    parsed_dir = in_dir / "parsed"
    parsed_dir.mkdir(parents=True, exist_ok=True)
    n_ok = 0
    total_rob = 0
    total_inc = 0
    for gz in sorted((in_dir / "jats").glob("*.xml.gz")):
        pmcid = gz.name.removesuffix(".xml.gz")
        raw = gzip.decompress(gz.read_bytes())
        parsed = parse_jats_bytes(raw, domain=domain_by_pmc.get(pmcid, "unknown"))
        if parsed and parsed.get("safety") == "ok":
            parsed["xml_sha256"] = hashlib.sha256(raw).hexdigest()
            (parsed_dir / f"{pmcid}.json").write_text(
                json.dumps(parsed, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
            )
            n_ok += 1
            total_rob += parsed["n_rob_trials"]
            total_inc += parsed["n_included"]
    return {"reparsed": n_ok, "total_rob_trials": total_rob, "total_included_studies": total_inc}


def main() -> None:
    ap = argparse.ArgumentParser(description="Multi-domain PMC OA systematic review harvester & JATS parser")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_h = sub.add_parser("harvest")
    p_h.add_argument("--out-dir", required=True)
    p_h.add_argument("--per-domain", type=int, default=55)
    p_p = sub.add_parser("parse")
    p_p.add_argument("--in-dir", required=True)
    args = ap.parse_args()

    if args.cmd == "harvest":
        s = harvest_reviews(Path(args.out_dir), per_domain_scan=args.per_domain)
        print(json.dumps(s, indent=2, ensure_ascii=False))
    else:
        s = reparse_local(Path(args.in_dir))
        print(json.dumps(s, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
