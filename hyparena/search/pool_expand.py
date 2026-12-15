"""Domain-general, zero-LLM candidate pool expansion & primary-first/review-backfill selection (Stage 3).

Provides modular, strictly pre-cutoff (`as_of=T`) retrieval levers shared between production search
(`hyparena/search/search.py`) and Stage 3 search benchmarks:
  1. Concept decomposition + MeSH / compound synonym expansion (`decompose_query_concepts`, `build_pubmed_queries`)
  2. Primary-first + review-backfill selection (`select_primary_first_with_review_backfill`)
  3. Review-donor reference mining (`mine_review_donor_refs`) + NCBI `elink` Related Articles (`pubmed_pubmed`)
     & citation graph (`pubmed_pubmed_refs`, `pubmed_pubmed_citedin`) strictly dated `<= as_of`
  4. Fast fail-fast multi-source connectors (`openalex_pmid_leads`, `europe_pmc_relaxed_leads`,
     `ctgov_concept_leads`, `drugage_concept_leads`) with strict `pubdates <= as_of` double-check.
"""
from __future__ import annotations

import re
import time
from collections import Counter
from typing import Any, Optional

import httpx

_PREPOSITIONS = frozenset({
    "in", "on", "for", "of", "with", "to", "versus", "vs", "as", "by", "from", "among",
    "between", "during", "after", "before", "without", "through", "across", "against", "into", "over", "under",
})

_FRAMING_STOP = frozenset({
    "the", "and", "or", "an", "a", "is", "are", "was", "were", "be", "can", "could", "may", "might", "does", "do",
    "effect", "effects", "effectiveness", "efficacy", "safety", "impact", "role", "roles", "evaluation",
    "assessment", "study", "studies", "trial", "trials", "clinical", "potential", "entering", "era", "explore",
    "exploring", "optimal", "subtype", "subtypes", "comparison", "comparative", "compare", "compared", "reduce",
    "reduces", "reducing", "improve", "improves", "improving", "promote", "promotes", "promoting", "prevent",
    "prevention", "treating", "treatment", "treatments", "therapy", "therapies", "therapeutic", "intervention",
    "interventions", "approach", "approaches", "strategy", "strategies", "management", "outcomes", "outcome",
    "overall", "patients", "patient", "adults", "adult", "older", "elderly", "people", "persons", "individuals",
    "individual", "participants", "community", "dwelling", "maintenance", "chronic", "novel", "new", "enhanced",
    "group", "based", "using", "used", "systematic", "review", "meta", "analysis", "umbrella", "scoping",
    "evidence", "current", "recent", "update", "updated", "associated", "association", "relationship",
    "risk", "factors", "status", "indices", "markers", "marker", "function", "functions", "centered", "centre",
    "living", "linn", "nutraceutical", "dietary", "supplement", "supplementation", "supplements",
    "technologies", "technology", "detection", "prediction", "physical", "psychological", "healthy",
})

_PRIMARY_EXCLUDE = "NOT (Review[pt] OR Meta-Analysis[pt] OR Editorial[pt] OR Comment[pt] OR Letter[pt])"
_RCT_FILTER = "(Randomized Controlled Trial[pt] OR Clinical Trial[pt] OR randomized[tiab] OR placebo[tiab])"
_REVIEW_FILTER = "(Systematic Review[pt] OR Meta-Analysis[pt])"

_REVIEW_PUBTYPES = frozenset({
    "review",
    "systematic review",
    "meta-analysis",
    "network meta-analysis",
    "scoping review",
    "umbrella review",
})

_LAST_ELINK = [0.0]


def _dated(pmids: list[str], as_of: Optional[str]) -> list[str]:
    if not as_of or not pmids:
        return list(dict.fromkeys(pmids))
    from hyparena.tools import pubdates

    d = pubdates.pubdates(list(dict.fromkeys(pmids)))
    return [p for p in dict.fromkeys(pmids) if p in d and d[p] <= as_of]


def decompose_query_concepts(raw_query: str) -> list[str]:
    """Extract 2-4 concise biomedical concept chunks from a free-text research question or review title."""
    txt = (raw_query or "").strip()
    # Remove trailing ": a systematic review and meta-analysis" clauses
    txt = re.split(r":\s*(?:a\s+)?(?:systematic\s+review|meta[- ]analysis|scoping|umbrella|narrative)", txt, flags=re.I)[0]
    txt = re.sub(r"[?\"'()\[\]―—–,;]+", " ", txt)
    txt = re.sub(r"[/]+", " ", txt)
    raw_tokens = [t.strip("-") for t in txt.split() if t.strip("-")]

    chunks: list[list[str]] = []
    cur: list[str] = []
    for tok in raw_tokens:
        low = tok.lower()
        if low in _PREPOSITIONS or low == "and":
            if cur:
                chunks.append(cur)
                cur = []
            continue
        if len(low) < 2 or low in _FRAMING_STOP:
            if cur and len(cur) >= 3:
                chunks.append(cur)
                cur = []
            continue
        cur.append(tok)
    if cur:
        chunks.append(cur)

    # Normalize & deduplicate chunks, keeping up to 3 words per chunk
    concepts: list[str] = []
    seen_low: set[str] = set()
    for ch in chunks:
        # Trim very long phrases to 3 words
        phrase = " ".join(ch[:3]).strip()
        low = phrase.lower()
        if len(low) >= 3 and low not in seen_low:
            seen_low.add(low)
            concepts.append(phrase)

    # Fallback: if aggressive stopword removal left <2 concepts, rescue longest non-stopword tokens
    if len(concepts) < 2:
        fallback_words = [
            t for t in raw_tokens
            if len(t) >= 4 and t.lower() not in _PREPOSITIONS and t.lower() not in {"the", "and", "with", "from", "that", "this", "for", "effects", "effect", "review", "meta", "analysis", "systematic", "study", "studies", "patients", "adults"}
        ]
        for w in fallback_words:
            if w.lower() not in seen_low:
                seen_low.add(w.lower())
                concepts.append(w)
            if len(concepts) >= 3:
                break

    # Prioritize biomedical specificity: prefer chunks with multi-word phrases or >=5 char domain terms
    return concepts[:4]


def _expand_concept_clause(concept: str, *, use_mesh: bool = True) -> str:
    """Build a PubMed OR-clause for one concept using optional MeSH heading + short synonyms."""
    terms = [concept]
    if use_mesh:
        try:
            from hyparena.tools import compounds, mesh

            syns = mesh.synonyms(concept, n=3)
            for s in syns:
                if s and s.lower() != concept.lower() and len(s.split()) <= 3:
                    terms.append(s)
            for al in compounds.cached_synonyms(concept, limit=2):
                if al and al.lower() != concept.lower() and len(al.split()) <= 3:
                    terms.append(al)
        except Exception:  # noqa: BLE001
            pass

    dedup: list[str] = []
    seen: set[str] = set()
    for t in terms:
        clean = re.sub(r"[\"'()\[\]]+", "", t).strip()
        if clean and clean.lower() not in seen:
            seen.add(clean.lower())
            dedup.append(clean)
        if len(dedup) >= 3:
            break

    parts_q = []
    for t in dedup:
        if " " in t or "-" in t:
            parts_q.append(f'"{t}"[tiab]')
        else:
            parts_q.append(f"{t}[tiab]")
    if use_mesh and len(dedup) > 1:
        # Add MeSH heading tag for the first resolved synonym (heading comes first in mesh.synonyms)
        parts_q.append(f'"{dedup[1]}"[mh]')
    return "(" + " OR ".join(dict.fromkeys(parts_q)) + ")"


def _head_token(concept: str) -> str:
    """Return the most informative single token (or 2-word pair) of a concept for broad recall."""
    toks = [t for t in concept.split() if len(t) >= 3]
    if not toks:
        return concept
    if len(toks) == 1:
        return toks[0]
    # Keep longest word or two-word core
    return max(toks, key=len) if len(toks) >= 3 else " ".join(toks)


def build_pubmed_queries(raw_query: str, *, use_mesh: bool = True) -> dict[str, Any]:
    """Build complementary primary-first + review-donor PubMed queries from a free-text query."""
    concepts = decompose_query_concepts(raw_query)
    if not concepts:
        clean = " ".join(re.findall(r"[A-Za-z0-9\-]{3,}", raw_query or "")[:5])
        return {
            "concepts": [clean] if clean else [],
            "primary_queries": [f"({clean}) {_PRIMARY_EXCLUDE}"] if clean else [],
            "review_queries": [f"({clean}) AND {_REVIEW_FILTER}"] if clean else [],
        }

    # Select anchor pair: first concept (usually intervention/exposure) + last/most specific outcome/condition
    c_first = concepts[0]
    c_second = concepts[-1] if len(concepts) >= 2 else ""
    c_mid = concepts[1] if len(concepts) >= 3 else ""

    cl1 = _expand_concept_clause(c_first, use_mesh=use_mesh)
    cl2 = _expand_concept_clause(c_second, use_mesh=use_mesh) if c_second else ""
    cl_mid = _expand_concept_clause(c_mid, use_mesh=use_mesh) if c_mid else ""

    primary_qs: list[str] = []
    if cl1 and cl2:
        # Q1: Core pair (first + last concept) with MeSH/synonyms, primary studies only
        primary_qs.append(f"{cl1} AND {cl2} {_PRIMARY_EXCLUDE}")
        # Q2: RCT / clinical-trial focused on core pair
        primary_qs.append(f"{cl1} AND {cl2} AND {_RCT_FILTER}")
        # Q3: If 3+ concepts, also pair first + middle (often intervention + outcome when last is population)
        if cl_mid:
            primary_qs.append(f"{cl1} AND {cl_mid} {_PRIMARY_EXCLUDE}")
        # Q4: Broad head-token conjunction (rescues exact-phrase misses on multi-word concepts)
        h1, h2 = _head_token(c_first), _head_token(c_second)
        q_broad = f"({h1}) AND ({h2}) {_PRIMARY_EXCLUDE}"
        if q_broad not in primary_qs:
            primary_qs.append(q_broad)
    else:
        primary_qs.append(f"{cl1} {_PRIMARY_EXCLUDE}")

    review_qs: list[str] = []
    if cl1 and cl2:
        review_qs.append(f"{cl1} AND {cl2} AND {_REVIEW_FILTER}")
        if cl_mid:
            review_qs.append(f"{cl1} AND {cl_mid} AND {_REVIEW_FILTER}")
    elif cl1:
        review_qs.append(f"{cl1} AND {_REVIEW_FILTER}")

    return {
        "concepts": concepts,
        "primary_queries": list(dict.fromkeys(primary_qs))[:4],
        "review_queries": list(dict.fromkeys(review_qs))[:2],
    }


_REVIEW_TITLE_RE = re.compile(
    r"\b(?:systematic\s+review|meta[- ]analysis|network\s+meta[- ]analysis|scoping\s+review|umbrella\s+review|narrative\s+review)\b",
    re.I,
)


def is_review_record(rec: Optional[dict[str, Any]]) -> bool:
    """True when PubMed pubtypes OR title explicitly classify the record as a secondary review or meta-analysis."""
    if not isinstance(rec, dict):
        return False
    pts = [str(x).strip().lower() for x in (rec.get("pubtypes") or [])]
    if any(pt in _REVIEW_PUBTYPES for pt in pts):
        return True
    title = str(rec.get("title") or "")
    return bool(title and _REVIEW_TITLE_RE.search(title))


def select_primary_first_with_review_backfill(
    ranked_pmids: list[str],
    recs: dict[str, dict[str, Any]],
    top_k: int,
    *,
    min_review_slots: int = 0,
) -> list[str]:
    """Select up to `top_k` PMIDs prioritizing primary studies and backfilling remaining slots with reviews.

    Reviews are never discarded if primary studies leave open slots; optionally `min_review_slots`
    reserves a small quota for the top-ranked secondary syntheses.
    """
    if top_k <= 0:
        return []
    primaries: list[str] = []
    reviews: list[str] = []
    for p in dict.fromkeys(ranked_pmids):
        if is_review_record(recs.get(p)):
            reviews.append(p)
        else:
            primaries.append(p)

    reserved_rev = reviews[: max(0, min(min_review_slots, top_k))]
    prim_budget = top_k - len(reserved_rev)
    chosen_prim = primaries[:prim_budget]
    rem = top_k - len(chosen_prim) - len(reserved_rev)
    backfill_rev = reviews[len(reserved_rev) : len(reserved_rev) + max(0, rem)]

    rank_pos = {p: i for i, p in enumerate(ranked_pmids)}
    combined = chosen_prim + reserved_rev + backfill_rev
    # Keep primary studies first in rank order, followed by backfilled reviews in rank order
    chosen_prim_sorted = sorted(chosen_prim, key=lambda p: rank_pos.get(p, 10**9))
    chosen_rev_sorted = sorted(reserved_rev + backfill_rev, key=lambda p: rank_pos.get(p, 10**9))
    return (chosen_prim_sorted + chosen_rev_sorted)[:top_k]


def _elink_call(pmid: str, linkname: str, timeout: float = 20.0) -> list[str]:
    wait = 0.35 - (time.time() - _LAST_ELINK[0])
    if wait > 0:
        time.sleep(wait)
    _LAST_ELINK[0] = time.time()
    try:
        r = httpx.get(
            "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/elink.fcgi",
            params={"dbfrom": "pubmed", "db": "pubmed", "id": pmid, "linkname": linkname, "retmode": "json"},
            timeout=timeout,
        )
        r.raise_for_status()
        data = r.json()
        return [
            str(x)
            for ls in data.get("linksets", [])
            for db in ls.get("linksetdbs", [])
            for x in db.get("links", [])
            if str(x).isdigit()
        ]
    except Exception:  # noqa: BLE001
        return []


def elink_expand(
    seed_pmids: list[str],
    *,
    existing: set[str] | None = None,
    linknames: tuple[str, ...] = ("pubmed_pubmed", "pubmed_pubmed_refs", "pubmed_pubmed_citedin"),
    as_of: Optional[str] = None,
    max_seeds: int = 5,
    per_seed_cap: int = 40,
    max_out: int = 120,
) -> list[str]:
    """Expand seed PMIDs via NCBI `elink` (Related Articles + refs + citedin), strictly dated `<= as_of`."""
    excl = set(existing or ()) | set(seed_pmids)
    counts: Counter[str] = Counter()
    for p in seed_pmids[:max_seeds]:
        for ln in linknames:
            hits = _elink_call(p, ln)
            # For pubmed_pubmed (Related Articles, ranked by NCBI PMRA similarity), keep top `per_seed_cap`
            if ln == "pubmed_pubmed":
                hits = hits[:per_seed_cap]
            for h in hits:
                if h not in excl:
                    counts[h] += 1
    top_cands = [p for p, _ in counts.most_common(max_out * 2)]
    dated = _dated(top_cands, as_of)
    return dated[:max_out]


def mine_review_donor_refs(
    review_pmids: list[str],
    *,
    existing: set[str] | None = None,
    as_of: Optional[str] = None,
    max_reviews: int = 5,
    max_out: int = 100,
) -> list[str]:
    """Mine primary references (`pubmed_pubmed_refs`) from pre-cutoff systematic reviews/meta-analyses."""
    if not review_pmids:
        return []
    dated_reviews = _dated(review_pmids[: max_reviews * 2], as_of)[:max_reviews]
    if not dated_reviews:
        return []
    return elink_expand(
        dated_reviews,
        existing=existing,
        linknames=("pubmed_pubmed_refs",),
        as_of=as_of,
        max_seeds=len(dated_reviews),
        max_out=max_out,
    )


def openalex_pmid_leads(
    concepts: list[str],
    *,
    as_of: Optional[str] = None,
    limit: int = 35,
    timeout: float = 8.0,
) -> list[str]:
    """Free OpenAlex `/works` search returning PMIDs strictly `<= as_of`."""
    if not concepts:
        return []
    q = " ".join(concepts[:3])
    filt = ["has_pmid:true"]
    if as_of:
        filt.append(f"to_publication_date:{as_of}")
    try:
        r = httpx.get(
            "https://api.openalex.org/works",
            params={
                "search": q,
                "filter": ",".join(filt),
                "per-page": min(50, max(limit, 10)),
                "select": "ids,publication_date,type",
            },
            headers={"User-Agent": "HypArena/1.0 (mailto:research@hyparena.org)"},
            timeout=timeout,
        )
        r.raise_for_status()
        results = r.json().get("results") or []
    except Exception:  # noqa: BLE001
        return []

    raw_pmids: list[str] = []
    for w in results:
        pdate = str(w.get("publication_date") or "")
        if as_of and pdate and pdate[:10] > as_of:
            continue
        pmid_url = str((w.get("ids") or {}).get("pmid") or "")
        m = re.search(r"(\d+)$", pmid_url)
        if m and m.group(1) not in raw_pmids:
            raw_pmids.append(m.group(1))
        if len(raw_pmids) >= limit:
            break
    return _dated(raw_pmids, as_of)


def europe_pmc_relaxed_leads(
    concepts: list[str],
    *,
    as_of: Optional[str] = None,
    limit: int = 25,
    timeout: float = 8.0,
) -> list[str]:
    """Relaxed, relevance-sorted, TITLE_ABS-scoped Europe PMC search with fail-fast timeout (`<= as_of`)."""
    if not concepts:
        return []
    clauses = []
    for c in concepts[:3]:
        toks = [t for t in re.findall(r"[A-Za-z0-9\-]{3,}", c)]
        if toks:
            clauses.append("(" + " AND ".join(f"TITLE_ABS:{t}" for t in toks[:2]) + ")")
    if not clauses:
        return []
    q = " AND ".join(clauses[:2])
    if as_of:
        q += f" AND FIRST_PDATE:[1800-01-01 TO {as_of}]"
    try:
        r = httpx.get(
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={"query": q, "format": "json", "resultType": "lite", "pageSize": min(50, max(limit, 10))},
            timeout=timeout,
        )
        r.raise_for_status()
        rows = (r.json().get("resultList") or {}).get("result") or []
    except Exception:  # noqa: BLE001
        return []

    raw_pmids: list[str] = []
    for row in rows:
        fpub = str(row.get("firstPublicationDate") or "")
        if as_of and fpub and fpub[:10] > as_of:
            continue
        p = str(row.get("pmid") or "").strip()
        if p.isdigit() and p not in raw_pmids:
            raw_pmids.append(p)
        if len(raw_pmids) >= limit:
            break
    return _dated(raw_pmids, as_of)


def ctgov_concept_leads(
    concepts: list[str],
    *,
    as_of: Optional[str] = None,
    limit: int = 15,
    timeout: float = 8.0,
) -> list[str]:
    """ClinicalTrials.gov v2 completed/terminated trials before `as_of` -> RESULT/DERIVED PMIDs."""
    if not concepts:
        return []
    params: dict[str, Any] = {
        "query.intr": concepts[0],
        "filter.overallStatus": "COMPLETED,TERMINATED",
        "pageSize": 25,
        "format": "json",
    }
    if len(concepts) >= 2:
        params["query.cond"] = concepts[-1]
    try:
        r = httpx.get("https://clinicaltrials.gov/api/v2/studies", params=params, timeout=timeout)
        r.raise_for_status()
        studies = r.json().get("studies") or []
    except Exception:  # noqa: BLE001
        return []

    raw_pmids: list[str] = []
    for st in studies:
        proto = st.get("protocolSection") or {}
        st_mod = proto.get("statusModule") or {}
        comp = (
            (st_mod.get("primaryCompletionDateStruct") or {}).get("date")
            or (st_mod.get("completionDateStruct") or {}).get("date")
            or ""
        )
        if as_of and comp and comp[:10] > as_of:
            continue
        refs = (proto.get("referencesModule") or {}).get("references") or []
        for rf in refs:
            if not isinstance(rf, dict):
                continue
            if rf.get("type") in ("RESULT", "DERIVED"):
                p = str(rf.get("pmid") or "").strip()
                if p.isdigit() and p not in raw_pmids:
                    raw_pmids.append(p)
        if len(raw_pmids) >= limit:
            break
    return _dated(raw_pmids, as_of)


def drugage_concept_leads(
    concepts: list[str],
    *,
    as_of: Optional[str] = None,
    limit: int = 15,
) -> list[str]:
    """Local DrugAge lookup for compound mentions in concepts (`<= as_of`, instant, offline)."""
    if not concepts:
        return []
    try:
        from hyparena.tools import drugage

        rows = drugage.rows()
    except Exception:  # noqa: BLE001
        return []

    cand_names = {c.lower().strip() for c in concepts} | {
        w.lower() for c in concepts for w in c.split() if len(w) >= 4
    }
    raw_pmids: list[str] = []
    for row in rows:
        cname = str(row.get("compound_name") or "").strip().lower()
        if cname and cname in cand_names:
            p = str(row.get("pubmed_id") or "").strip()
            if p.isdigit() and p not in raw_pmids:
                raw_pmids.append(p)
            if len(raw_pmids) >= limit:
                break
    return _dated(raw_pmids, as_of) if raw_pmids else []
