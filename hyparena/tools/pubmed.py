"""PubMed via NCBI E-utilities: search (optionally as of a date) and fetch of full abstracts, which the verifier
needs to check that every quote is verbatim. Cached in memory and in data/cache/pubmed (gitignored).
Without an API key NCBI allows about 3 requests per second; calls are spaced accordingly."""
from __future__ import annotations

import json
import re
import threading
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Optional

import httpx

BASE = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
CACHE = Path(__file__).resolve().parents[2] / "data" / "cache" / "pubmed"
_lock = threading.Lock()
_last = [0.0]


def _get(path: str, params: dict) -> httpx.Response:
    with _lock:                                   # ≤ 3 requests per second, across threads
        wait = 0.35 - (time.time() - _last[0])
        if wait > 0:
            time.sleep(wait)
        _last[0] = time.time()
    for attempt in range(5):
        try:
            r = httpx.get(f"{BASE}/{path}", params=params, timeout=40)
            if r.status_code == 429:
                time.sleep(2 ** attempt)
                continue
            r.raise_for_status()
            return r
        except httpx.HTTPError:
            if attempt == 4:
                raise
            time.sleep(2 ** attempt)
    raise RuntimeError("PubMed request failed")


def search(query: str, retmax: int = 8, as_of: Optional[str] = None) -> list[str]:
    """PMIDs by relevance; with `as_of`, only records published on or before that date."""
    params = {"db": "pubmed", "term": query, "retmax": retmax, "sort": "relevance", "retmode": "json"}
    if as_of:
        params.update({"datetype": "pdat", "mindate": "1800/01/01", "maxdate": as_of.replace("-", "/")})
    for attempt in range(5):
        res = _get("esearch.fcgi", params).json().get("esearchresult", {})
        if "ERROR" not in res:
            return res.get("idlist", [])
        # NCBI can answer HTTP 200 with an error in the body ("Search is temporarily unavailable ... Cannot connect to
        # SOLR", 2026-11-05): that is not an empty result, so it is retried and then raised, never read as no papers
        if attempt < 4:
            time.sleep(2 ** attempt)
    raise RuntimeError(f"PubMed search failed: {str(res.get('ERROR'))[:200]}")


def count(query: str, as_of: Optional[str] = None) -> int:
    """Total PubMed hit count for `query` published on or before `as_of` (cached under data/cache/pubmed/counts)."""
    import hashlib

    key = hashlib.sha256(f"{as_of or ''}\n{query}".encode("utf-8")).hexdigest()[:24]
    cdir = CACHE / "counts"
    cfile = cdir / f"{key}.json"
    if cfile.exists():
        return int(json.loads(cfile.read_text(encoding="utf-8"))["count"])
    params = {"db": "pubmed", "term": query, "retmax": 0, "retmode": "json"}
    if as_of:
        params.update({"datetype": "pdat", "mindate": "1800/01/01", "maxdate": as_of.replace("-", "/")})
    for attempt in range(5):
        res = _get("esearch.fcgi", params).json().get("esearchresult", {})
        if "ERROR" not in res and "count" in res:
            n = int(res["count"])
            cdir.mkdir(parents=True, exist_ok=True)
            cfile.write_text(json.dumps({"query": query, "as_of": as_of, "count": n}, ensure_ascii=False), encoding="utf-8")
            return n
        if attempt < 4:
            time.sleep(2 ** attempt)
    raise RuntimeError(f"PubMed count failed: {str(res.get('ERROR'))[:200]}")


def fetch(pmids: list[str]) -> dict[str, dict]:
    """PMID → {pmid, title, abstract, year, date, pubtypes, first_author, journal}; cached."""
    out, todo = {}, []
    CACHE.mkdir(parents=True, exist_ok=True)
    for p in pmids:
        f = CACHE / f"{p}.json"
        if f.exists():
            out[p] = json.loads(f.read_text())
        else:
            todo.append(p)
    for i in range(0, len(todo), 50):
        batch = todo[i:i + 50]
        root = ET.fromstring(_get("efetch.fcgi", {"db": "pubmed", "id": ",".join(batch), "retmode": "xml"}).content)
        for art in root.iter("PubmedArticle"):
            pmid = art.findtext(".//MedlineCitation/PMID") or ""
            parts = []
            for t in art.iterfind(".//Abstract/AbstractText"):
                text = "".join(t.itertext()).strip()
                label = t.get("Label")
                parts.append(f"{label}: {text}" if label and label.upper() not in text.upper()[:len(label) + 2] else text)
            year = art.findtext(".//Article/Journal/JournalIssue/PubDate/Year") or \
                (art.findtext(".//Article/Journal/JournalIssue/PubDate/MedlineDate") or "")[:4]
            rec = {"pmid": pmid, "title": "".join(art.find(".//ArticleTitle").itertext()).strip()
                   if art.find(".//ArticleTitle") is not None else "",
                   "abstract": " ".join(parts), "year": year,
                   "pubtypes": [p.text for p in art.iterfind(".//PublicationType") if p.text],
                   "retraction_in": [c.findtext("PMID") or "" for c in art.iterfind(".//CommentsCorrections")
                                     if c.get("RefType") == "RetractionIn"],
                   "first_author": art.findtext(".//AuthorList/Author/LastName") or "",
                   "journal": art.findtext(".//Journal/Title") or ""}
            out[pmid] = rec
            (CACHE / f"{pmid}.json").write_text(json.dumps(rec, ensure_ascii=False))
    return out


def is_retracted(rec: dict) -> bool:
    """PubMed marks the paper itself as retracted (publication type or a RetractionIn link). Cached records fetched before
    2026-11-05 carry only the publication type."""
    return "Retracted Publication" in rec.get("pubtypes", []) or bool(rec.get("retraction_in"))


def is_review(rec: dict) -> bool:
    return any(re.search(r"review|meta-analysis", t, re.I) for t in rec.get("pubtypes", []))
