"""Literature search of one claim with model-written queries (calibration 2026-11-02, configs with `search: model`).

1. A model writes 4 PubMed queries (prompt search_queries/v1): concepts, synonyms, MeSH, brackets.
2. The light guard (hyparena.search.search_vocab, user decision 2026-11-02) drops direction words absent from the card, study
   acronyms, registry numbers and author searches; dropped terms are logged.
3. The queries run as of T and their lists are merged in turn (each query gets its best hits in).
4. Citation expansion: the references and citing papers of the top 5 hits (NCBI elink), most frequent first, dated by T.
5. The keyword queries of hyparena.reading.verifier.queries fill up to `retmax` if fewer were found.
Retrieval calibration (scripts/search/retrieval_eval.py): at least one gold paper among the 20 read for 38% of 48 claims, against 12%
for the keyword queries; relevance labels on 16 claims: 3.8 directly relevant papers per claim against 1.9.
"""
from __future__ import annotations

from collections import Counter
from itertools import zip_longest
from typing import Optional

import httpx

TOP_SEEDS, KEEP_SEEDS = 5, 10
PER_QUERY, LINKED_MAX, RATED, FILL, CAP = 200, 600, 100, 10, 20      # search mode "filtered" (retrieve_filtered)
FILTER_FAMILY, FILTER_BATCH, FILTER_ABSTRACT = "deepseek", 20, 900
ALTERNATIVE_NOTE = "proposed alternative"   # set by the pipeline on the claim made from a proposed alternative


def _dated(pmids: list[str], as_of: Optional[str]) -> list[str]:
    if not as_of or not pmids:
        return list(pmids)
    from hyparena.tools import pubdates
    d = pubdates.pubdates(pmids)
    return [p for p in pmids if p in d and d[p] <= as_of]


ORGANISM_RELATIONS = ("improves_healthspan_in", "extends_lifespan_in", "shortens_lifespan_in", "slows_aging_in",
                      "no_lifespan_effect_in")


def _synonyms(card, claim, sources=None) -> str:
    """MeSH headings/entry terms plus resolved compound aliases/ChEMBL preferred names for the card's entities."""
    from hyparena.tools import compounds, mesh
    names = [i.label for i in card.pico.intervention] + [card.pico.population.who, link_outcome(claim), claim.object.label]
    lines: list[str] = []
    seen_labels: set[str] = set()
    identifiers = getattr(card, "identifiers", None) or {}
    for lab in dict.fromkeys(n for n in names if n and n != "unknown"):
        syn_list: list[str] = []
        mesh_head = ""
        if lab in identifiers:
            syn_list.extend(mesh.synonyms(lab) or [])
            mesh_head = identifiers[lab].get("name", "")
        # Add local compound aliases/cached PubChem synonyms and cached ChEMBL preferred name for intervention terms
        is_iv = any(lab == i.label for i in card.pico.intervention) or lab == claim.subject.label
        if is_iv:
            for alias in compounds.cached_synonyms(lab, limit=4):
                if alias.casefold() != lab.casefold():
                    syn_list.append(alias)
            if sources is not None and hasattr(sources, "_chembl_pref_name"):
                cache = getattr(sources, "cache", None)
                if cache is not None and getattr(cache, "client", None) is not None:
                    try:
                        pref = sources._chembl_pref_name(lab)
                        if pref and pref.casefold() != lab.casefold():
                            syn_list.append(pref)
                    except Exception:  # noqa: BLE001
                        pass
        dedup = list(dict.fromkeys(s for s in syn_list if s and s.casefold() != lab.casefold()))
        if dedup and lab.casefold() not in seen_labels:
            seen_labels.add(lab.casefold())
            suffix = f" (MeSH heading: {mesh_head})" if mesh_head else ""
            lines.append(f"{lab}: " + "; ".join(dedup) + suffix)
    return "\n".join(lines)


def link_outcome(claim) -> str:
    """The outcome line of the query prompt is the link's own object (its measure where the object is the organism), not all
    outcomes of the trial (user decision 2026-11-11: on H49 the body-composition link got queries about SPPB)."""
    if claim.relation in ORGANISM_RELATIONS:
        m = claim.qualifiers.get("measure", "")
        return m if m and m != "unknown" else claim.relation.replace("_in", "").replace("_", " ")
    return claim.object.label


def model_queries(client, family: str, avoid, claim, card, as_of: Optional[str], log: Optional[list] = None,
                  sources=None) -> list[str]:
    from hyparena.card.llm import ask
    from hyparena.search.search_vocab import filter_query, vocabulary
    p = card.pico
    variables = {"as_of": as_of or "today", "claim_plain": card.claim_plain, "claim": claim,
                 "qualifiers": ", ".join(f"{k}: {v}" for k, v in claim.qualifiers.items() if v and v != "unknown"),
                 "intervention": "; ".join(i.label for i in p.intervention) or claim.subject.label,
                 "population": p.population.who, "outcome": link_outcome(claim), "synonyms": _synonyms(card, claim, sources=sources)}
    if claim.note == ALTERNATIVE_NOTE:      # a competing explanation is searched on its own terms, not the hypothesis's
        variables.update({"claim_plain": f"a competing explanation of the hypothesis's result: {claim.subject.label} — "
                                         f"{claim.relation} — {claim.object.label}",
                          "intervention": claim.subject.label, "outcome": claim.object.label})
    version = "v2" if variables["synonyms"] else "v1"        # v2: MeSH synonyms of the card's entities (code, docs/method/card.md)
    value, _ = ask(client, role="search_queries", family=family, template="search_queries", version=version, variables=variables,
                   validate=lambda v: [] if isinstance(v.get("queries"), list) and v["queries"] else ['"queries" must be a non-empty list'],
                   rounds=2, avoid=avoid, log=log)
    raw = [q for q in (value or {}).get("queries", []) if isinstance(q, str) and q.strip()][:4]
    vocab = vocabulary(card)
    out, dropped = [], []
    for q in raw:
        f, d = filter_query(q, vocab, "light")
        dropped += d
        if f:
            out.append(f)
    if log is not None:
        log.append({"kind": "search_plan", "claim": claim.id, "model_queries": raw, "guarded": out, "dropped_terms": dropped})
    return out


def citation_expand(seed: list[str], as_of: Optional[str], retmax: int) -> list[str]:
    import httpx
    count: Counter = Counter()
    for p in seed[:TOP_SEEDS]:
        for link in ("pubmed_pubmed_refs", "pubmed_pubmed_citedin"):
            try:
                r = httpx.get("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/elink.fcgi",
                              params={"dbfrom": "pubmed", "db": "pubmed", "id": p, "linkname": link, "retmode": "json"}, timeout=60).json()
                ids = [str(x) for ls in r.get("linksets", []) for db in ls.get("linksetdbs", []) for x in db.get("links", [])]
            except Exception:
                ids = []
            count.update(ids)
    extra = _dated([p for p, _ in count.most_common(60) if p not in seed], as_of)
    return list(dict.fromkeys(seed[:KEEP_SEEDS] + extra + seed[KEEP_SEEDS:]))[:retmax]


GENERIC_POPULATIONS = {"", "unknown", "human", "humans", "adults", "older adults", "elderly", "aged", "older people", "people",
                       "participants", "patients", "healthy adults", "older persons", "seniors"}


def population_query(claim, card) -> Optional[str]:
    """The exact population of the trial AND the intervention's words (any of them), for outcome claims; None when the population
    is generic. Added 2026-11-07 after a blind comparison: the most informative record of a pre-sarcopenia trial (a null SPPB
    result of a resistance programme in pre-sarcopenia) was missed by the model-written queries."""
    import re
    link = getattr(claim, "link", None)                # a declared alternative of the text has no link
    if not (link == "outcome" or (not link and claim.role == "outcome")):
        return None
    pop = re.sub(r"\s+", " ", (card.pico.population.who or "").strip().lower())
    pop = re.sub(r"^(older|elderly|aged|community-dwelling)\s+(adults|people|persons|women|men)\s+(with|at risk of)\s+", "", pop)
    if pop in GENERIC_POPULATIONS or len(pop.split()) > 5:
        return None
    words = [w for lab in (i.label for i in card.pico.intervention) for w in re.findall(r"[a-z][a-z-]{3,}", lab.lower())
             if w not in {"with", "and", "the", "for", "programme", "program", "intervention", "group", "based", "daily", "weekly"}]
    if not words:
        return None
    if set(words) & EXERCISE_WORDS:
        words += ["exercise", "training"]                  # another programme of the same kind counts (class, 1/3)
    variants = {pop, pop.replace("-", " "), pop.replace("-", "")}
    d = card.identifiers.get(card.pico.population.who) if getattr(card, "identifiers", None) else None
    if d:                                                  # the condition's MeSH heading (its entry terms come with [mh])
        variants.add(d["name"].lower())
    for v in list(variants):                               # sarcopenia -> sarcopenic
        if v.endswith("ia"):
            variants.add(v[:-2] + "ic")
    pq = " OR ".join(f'"{v}"[tiab]' if " " in v or "-" in v else f"{v}[tiab]" for v in sorted(variants))
    return f"({pq}) AND (" + " OR ".join(f"{w}[tiab]" for w in dict.fromkeys(words)) + ")"


EXERCISE_WORDS = {"exercise", "exercises", "training", "squat", "squats", "resistance", "walking", "physical", "aerobic", "strength",
                  "balance", "yoga", "physiotherapy", "rehabilitation"}


def retrieve(client, family: str, avoid, claim, card, as_of: Optional[str], retmax: int, log: Optional[list] = None,
             population_first: bool = False, sources=None) -> list[str]:
    """`population_first` (search mode "model_population", configs/v3-flash-n11.yaml): the exact-population query runs first
    and its hits lead the merge."""
    from hyparena.reading.verifier import queries
    from hyparena.tools import pubmed
    qs = model_queries(client, family, avoid, claim, card, as_of, log, sources=sources)
    pq = population_query(claim, card) if population_first else None
    if pq:
        qs = [pq] + qs
        if log is not None:
            log.append({"kind": "search_population", "claim": claim.id, "query": pq})
    lists = [pubmed.search(q, retmax=retmax, as_of=as_of) for q in qs]
    merged: list[str] = []
    for i in range(retmax):
        for lst in lists:
            if i < len(lst) and lst[i] not in merged:
                merged.append(lst[i])
    merged = _dated(merged, as_of)
    pmids = citation_expand(merged, as_of, retmax) if merged else []
    for q in queries(claim, card):                           # keyword fallback
        if len(pmids) >= retmax:
            break
        pmids += [p for p in pubmed.search(q, retmax=retmax, as_of=as_of) if p not in pmids]
    return pmids[:retmax]


def _target(claim) -> str:
    """What the relevance filter is told this search is about."""
    m = claim.qualifiers.get("measure", "")
    triple = f"{claim.subject.label} — {claim.relation} — {claim.object.label}" + (f" (measure: {m})" if m and m != "unknown" else "")
    if claim.note == ALTERNATIVE_NOTE:
        return f"a competing explanation of the hypothesis's result: {triple}"
    if claim.id.startswith("an"):
        return f"the same effect in another species or for a related intervention: {triple}"
    return f"claim of the hypothesis: {triple}"


def relevance(client, avoid, claim, card, queries: list[str], ids: list[str], recs: dict, log: Optional[list] = None,
              family: str = FILTER_FAMILY) -> dict[str, int]:
    """Ratings 0-3 of the candidates by a cheap model from title and abstract (prompt search_relevance/v1, batches of 20).
    A record the model leaves unrated gets no rating (it is not read unless the rated ones are too few)."""
    from hyparena.card.llm import ask
    p = card.pico
    base = {"claim_plain": card.claim_plain, "intervention": "; ".join(i.label for i in p.intervention) or claim.subject.label,
            "population": p.population.who, "target": _target(claim), "queries": " | ".join(queries)[:1500]}
    out: dict[str, int] = {}
    for b in range(0, len(ids), FILTER_BATCH):
        batch = ids[b:b + FILTER_BATCH]
        rows = [{"n": i + 1, "title": (recs.get(x) or {}).get("title", ""), "year": (recs.get(x) or {}).get("year", ""),
                 "types": ", ".join(((recs.get(x) or {}).get("pubtypes") or [])[:3]),
                 "abstract": ((recs.get(x) or {}).get("abstract") or "")[:FILTER_ABSTRACT]} for i, x in enumerate(batch)]
        n = len(batch)
        ok = lambda v, n=n: [] if isinstance(v.get("scores"), dict) and len(v["scores"]) >= n - 1 else [f'"scores" must rate all {n} records']
        value, _ = ask(client, role="search_relevance", family=family, template="search_relevance", version="v1",
                       variables={**base, "records": rows}, validate=ok, rounds=2, avoid=avoid, log=log)
        for i, x in enumerate(batch):
            s = ((value or {}).get("scores") or {}).get(str(i + 1))
            if isinstance(s, (int, float)) and 0 <= s <= 3:
                out[x] = int(s)
    return out


def _collect_external_leads(
    claim,
    card,
    seed_query: str,
    as_of: Optional[str],
    sources,
    source_trace: list[dict],
    *,
    search_fn=None,
    query_limit: int = 5,
    mech_as_curated: bool = False,
) -> tuple[dict[str, list[str]], dict[str, list[str]]]:
    """Collect structured pre-cutoff external leads from `ExternalSources` without raising on provider errors.

    Returns `(curated_opt, backfill_opt)` where each dict maps `source_name -> list[pmid]`:
      - `curated_opt`: exact intervention / prior-trial leads (`ctgov`, `drugage`, plus `open_targets`/`reactome` when `mech_as_curated=True`)
      - `backfill_opt`: broader gene/pathway/co-occurrence leads (`open_targets`, `reactome`, `open_genes`, `pubtator3`).
    """
    curated_opt: dict[str, list[str]] = {}
    backfill_opt: dict[str, list[str]] = {}
    if sources is None:
        return curated_opt, backfill_opt
    if search_fn is None:
        from hyparena.tools import pubmed
        search_fn = lambda q, r, d: pubmed.search(q, retmax=r, as_of=d)
    mech_bucket = curated_opt if mech_as_curated else backfill_opt

    if card is not None and hasattr(sources, "ctgov_trial_leads"):
        try:
            ct_pmids = sources.ctgov_trial_leads(claim, card, source_trace, limit=10) or []
            if ct_pmids:
                curated_opt["ctgov"] = [str(p) for p in ct_pmids]
        except Exception:  # noqa: BLE001 - external API trouble never fails retrieval
            source_trace.append({"source": "ctgov", "status": "unavailable"})

    if seed_query and hasattr(sources, "search_leads"):
        try:
            leads = sources.search_leads(claim, card, seed_query, source_trace)
            if leads.pmids:
                mech_bucket["open_targets"] = [str(p) for p in leads.pmids]
            for origin, query in leads.queries:
                try:
                    mech_bucket[origin] = [str(p) for p in (search_fn(query, query_limit, as_of) or [])]
                    source_trace.append({"source": origin, "query": query, "candidates": mech_bucket[origin]})
                except (httpx.HTTPError, RuntimeError):
                    source_trace.append({"source": origin, "status": "search_unavailable"})
        except Exception:  # noqa: BLE001
            source_trace.append({"source": "search_leads", "status": "unavailable"})

    if card is not None and hasattr(sources, "drugage_leads"):
        try:
            da_pmids = sources.drugage_leads(card, source_trace, limit=5).get("pmids") or []
            if da_pmids:
                curated_opt["drugage"] = [str(p) for p in da_pmids]
        except Exception:  # noqa: BLE001
            source_trace.append({"source": "drugage", "status": "unavailable"})

    if hasattr(sources, "opengenes_leads"):
        try:
            og_pmids = sources.opengenes_leads(claim, card, source_trace, limit=5) or []
            if og_pmids:
                backfill_opt["open_genes"] = [str(p) for p in og_pmids]
        except Exception:  # noqa: BLE001
            source_trace.append({"source": "open_genes", "status": "unavailable"})

    if hasattr(sources, "pubtator_leads"):
        try:
            pt_pmids = sources.pubtator_leads(claim, card, source_trace, limit=5) or []
            if pt_pmids:
                backfill_opt["pubtator3"] = [str(p) for p in pt_pmids]
        except Exception:  # noqa: BLE001
            source_trace.append({"source": "pubtator3", "status": "unavailable"})

    if hasattr(sources, "europe_pmc_leads"):
        try:
            ep_pmids = sources.europe_pmc_leads(claim, card, source_trace, limit=15) or []
            if ep_pmids:
                backfill_opt["europe_pmc"] = [str(p) for p in ep_pmids]
        except Exception:  # noqa: BLE001
            source_trace.append({"source": "europe_pmc", "status": "unavailable"})

    if hasattr(sources, "openalex_leads"):
        try:
            oa_pmids = sources.openalex_leads(claim, card, source_trace, limit=20) or []
            if oa_pmids:
                backfill_opt["openalex"] = [str(p) for p in oa_pmids]
        except Exception:  # noqa: BLE001
            source_trace.append({"source": "openalex", "status": "unavailable"})

    return curated_opt, backfill_opt


def _gather_filtered_candidates(
    client,
    family: str,
    avoid,
    claim,
    card,
    as_of: Optional[str],
    log: Optional[list] = None,
    population_first: bool = True,
    sources=None,
) -> dict:
    """Gather dated PubMed + ExternalSources + citation-expanded candidates and BM25 order for one claim."""
    from hyparena.search import search_rank as rank
    from hyparena.reading.verifier import queries as keyword_queries
    from hyparena.tools import pubmed

    qs = model_queries(client, family, avoid, claim, card, as_of, log, sources=sources)
    pq = population_query(claim, card) if population_first else None
    if pq:
        qs = [pq] + qs
    cand: list[str] = []
    for q in qs:
        cand += [p for p in pubmed.search(q, retmax=PER_QUERY, as_of=as_of) if p not in cand]
    cand = _dated(cand, as_of)

    source_trace: list[dict] = []
    curated_dated: list[str] = []
    ext_protected_dated: list[str] = []
    ext_origin: dict[str, str] = {}
    if sources is not None:
        seed_q = (two_stage_queries(claim, card).get("stage_1_mechanism") or [""])[0]
        curated_opt, backfill_opt = _collect_external_leads(
            claim, card, seed_q, as_of, sources, source_trace,
            search_fn=lambda q, r, d: pubmed.search(q, retmax=r, as_of=d),
            query_limit=5, mech_as_curated=False,
        )
        curated_raw: list[str] = []
        for origin, hits in curated_opt.items():
            for h in hits:
                if h and h.isascii() and h.isdigit():
                    ext_origin.setdefault(h, origin)
                    if h not in curated_raw:
                        curated_raw.append(h)
        backfill_raw: list[str] = []
        ext_broad_raw: list[str] = []
        for origin, hits in backfill_opt.items():
            for h in hits:
                if h and h.isascii() and h.isdigit():
                    ext_origin.setdefault(h, origin)
                    if h not in curated_raw and h not in backfill_raw:
                        backfill_raw.append(h)
                    if origin in ("openalex", "europe_pmc") and h not in curated_raw and h not in ext_broad_raw:
                        ext_broad_raw.append(h)
        all_ext_raw = curated_raw + backfill_raw
        if all_ext_raw:
            try:
                ext_dated_set = set(_dated(all_ext_raw, as_of))
            except (httpx.HTTPError, RuntimeError):
                ext_dated_set = set()
                source_trace.append({"source": "pubmed", "status": "lead_date_check_unavailable"})
            curated_dated = [p for p in curated_raw if p in ext_dated_set]
            ext_protected_dated = curated_dated + [p for p in ext_broad_raw if p in ext_dated_set]
            for p in all_ext_raw:
                if p in ext_dated_set and p not in cand:
                    cand.append(p)

    if not cand:
        out: list[str] = []
        for q in keyword_queries(claim, card):
            out += [p for p in pubmed.search(q, retmax=CAP, as_of=as_of) if p not in out]
            if len(out) >= CAP:
                break
        return {
            "qs": qs,
            "cand": [],
            "new": [],
            "order": [],
            "top": [],
            "must_rate": [],
            "recs": {},
            "curated_dated": [],
            "ext_origin": ext_origin,
            "source_trace": source_trace,
            "fallback_keywords": out[:CAP],
        }

    from hyparena.search import pool_expand as pe

    terms = rank.query_terms(qs)
    recs = pubmed.fetch(cand)
    doc = lambda p: rank.tokens(f"{(recs.get(p) or {}).get('title', '')} {(recs.get(p) or {}).get('abstract', '')}")
    order = rank.bm25(terms, {p: doc(p) for p in cand})
    linked: Counter = Counter()
    # Expand top-5 primary/general seeds via Related Articles (PMRA), refs, and citedin (<= as_of)
    for s in order[:TOP_SEEDS]:
        for name in ("pubmed_pubmed", "pubmed_pubmed_refs", "pubmed_pubmed_citedin"):
            hits = _links(s, name)
            if name == "pubmed_pubmed":
                hits = hits[:30]
            linked.update(hits)
    # Review-donor reference mining: extract primary studies cited by top pre-cutoff reviews/MAs in `cand`
    review_donors = [p for p in order if pe.is_review_record(recs.get(p))][:3]
    for rv in review_donors:
        linked.update(_links(rv, "pubmed_pubmed_refs"))
    new = _dated([p for p, _ in linked.most_common() if p not in cand][:LINKED_MAX], as_of)
    if new:
        recs.update(pubmed.fetch(new))
        order = rank.bm25(terms, {p: doc(p) for p in cand + new})

    top = list(order[:RATED])
    must_rate = [p for p in ext_protected_dated if p in recs and p not in top][:25]
    if must_rate:
        keep_n = max(0, RATED - len(must_rate))
        top = top[:keep_n] + must_rate

    return {
        "qs": qs,
        "cand": cand,
        "new": new,
        "order": order,
        "top": top,
        "must_rate": must_rate,
        "recs": recs,
        "curated_dated": curated_dated,
        "ext_origin": ext_origin,
        "source_trace": source_trace,
        "fallback_keywords": None,
    }


def retrieve_filtered(client, family: str, avoid, claim, card, as_of: Optional[str], log: Optional[list] = None,
                      population_first: bool = True, sources=None, reranker: str = "llm",
                      score_fn=None) -> list[str]:
    """Unified search mode "filtered" (search benchmark 2026-11-14 + ExternalSources/CT.gov 2026-12-11 +
    optional local ONNX `MedCPT-Cross-Encoder + BM25 RRF` 2026-12-12):
    1. model-written queries (and the exact-population query for an outcome claim), each up to 200 papers before T;
    2. structured external leads (ClinicalTrials.gov prior-trial RESULT/DERIVED PMIDs, DrugAge, Open Targets,
       Reactome, Open Genes, PubTator3, Europe PMC), strictly dated before T;
    3. candidates ordered by BM25 of the query terms against title and abstract;
    4. references and citing papers of the first 5 seeds join (dated before T), and BM25 orders all again;
    5. reranking of top-100 candidates (+ guaranteed curated CT.gov/DrugAge leads):
       - `reranker="llm"` (default): cheap model rates 0-3 (`search_relevance/v1`), read 3s + fill to 10 with 2s, cap 20;
       - `reranker="medcpt"`: local CPU ONNX `MedCPT-Cross-Encoder` + BM25 RRF (`w_medcpt=1.0, w_bm25=0.5, k=30`, $0),
         falling back cleanly to `"llm"` if ONNX dependencies are unavailable."""
    from hyparena.search import search_rank as rank

    g = _gather_filtered_candidates(
        client, family, avoid, claim, card, as_of, log=log, population_first=population_first, sources=sources
    )
    if g["fallback_keywords"] is not None:
        if log is not None:
            log.append({"kind": "search_filter", "claim": claim.id, "candidates": 0, "fallback": "keywords",
                        "selected": g["fallback_keywords"],
                        **({"external_sources": g["source_trace"]} if g["source_trace"] else {})})
        return g["fallback_keywords"]

    top = g["top"]
    recs = g["recs"]
    curated_dated = g["curated_dated"]
    ext_origin = g["ext_origin"]
    source_trace = g["source_trace"]
    must_rate = g["must_rate"]

    used_reranker = reranker
    ratings_summary: dict = {}
    rated_n = 0
    if reranker == "medcpt":
        from hyparena.search import medcpt
        if score_fn is not None or medcpt.is_available():
            try:
                q_text = medcpt.hypothesis_query(card, claim)
                scorer = score_fn or medcpt.get_reranker().score_pairs
                raw_sc = scorer(q_text, [medcpt.doc_text(recs.get(p)) for p in top])
                mc_scores = {p: float(s) for p, s in zip(top, raw_sc)}
                fused = medcpt.fuse_order_and_scores(top, mc_scores)
                keep_cap = min(CAP, 15)
                from hyparena.search import pool_expand as pe
                chosen = pe.select_primary_first_with_review_backfill(fused, recs, keep_cap, min_review_slots=2)
                # Preserve dated curated CT.gov/DrugAge leads inside the chosen cap
                cur_set = set(curated_dated)
                cur_keep = [p for p in fused if p in cur_set and p in recs][: min(5, keep_cap)]
                missing_cur = [p for p in cur_keep if p not in chosen]
                if missing_cur:
                    drop = set([p for p in reversed(chosen) if p not in cur_set][: len(missing_cur)])
                    pos_map = {p: i for i, p in enumerate(fused)}
                    chosen = sorted([p for p in chosen if p not in drop] + missing_cur,
                                    key=lambda p: pos_map.get(p, 10**9))[:keep_cap]
                rated_n = len(mc_scores)
            except Exception:  # noqa: BLE001 - fall back to LLM relevance if local ONNX fails
                used_reranker = "llm_fallback"
        else:
            used_reranker = "llm_fallback"

    if used_reranker != "medcpt":
        scores = relevance(client, avoid, claim, card, g["qs"], top, recs, log=log)
        chosen = rank.select(top, scores, fill=FILL, cap=CAP)
        rated_n = len(scores)
        ratings_summary = dict(Counter(scores.values()))

    if log is not None:
        ext_selected = {p: ext_origin[p] for p in chosen if p in ext_origin}
        extra_log = {}
        if source_trace:
            extra_log["external_sources"] = source_trace
        if sources is not None:
            extra_log["external_leads_rated"] = len(must_rate)
            extra_log["external_selected"] = ext_selected
        log.append({"kind": "search_filter", "claim": claim.id, "reranker": used_reranker,
                    "candidates": len(g["cand"]), "linked": len(g["new"]),
                    "rated": rated_n, "ratings": ratings_summary, "selected": chosen,
                    **extra_log})
    return chosen


def retrieve_unified_medcpt(
    client,
    family: str,
    avoid,
    claims: list,
    card,
    as_of: Optional[str],
    log: Optional[list] = None,
    population_first: bool = True,
    sources=None,
    top_k: int = 45,
    score_fn=None,
    tier0_provider=None,
    tier0_top_k: int = 100,
) -> dict[str, list[str]]:
    """Hypothesis-level unified pool retrieval with local ONNX `MedCPT-Cross-Encoder` + RRF ($0).

    Validated on Argon Pack 18:
      - PubMed only (`2026-12-12`): `MedCPT-CE + BM25 RRF` reaches 0.490 @ top-45 and 0.537 @ top-80 ($0).
      - PubMed U Tier 0 (`2026-12-24`, `guard=ON`, exact dates <= T): `Balanced CE + best-BM25 + Tier 0 (K=100)`
        reaches **0.611** (holdout **0.660**, 30/30 trials) @ top-80 and **0.631–0.651** @ top-88 ($0).

    Optional `tier0_provider` (or `sources.tier0_leads`) supplies pre-guarded Tier 0 candidate PMIDs for the
    hypothesis query; any missing abstracts are fetched via `pubmed.fetch`, verified against `avoid` and
    `as_of`, scored alongside PubMed candidates by FP32 `MedCPT-CE`, and routed to outcome claims (shared
    across links via `cross_link`). Raises `ImportError` if ONNX deps are unavailable so caller can fall back.
    """
    from hyparena.search import medcpt
    from hyparena.tools import pubmed

    if score_fn is None and not medcpt.is_available():
        raise ImportError("MedCPT ONNX dependencies (onnxruntime, tokenizers, huggingface_hub, numpy) not installed")

    bm25_orders: dict[str, list[str]] = {}
    all_recs: dict[str, dict] = {}
    curated_all: list[str] = []
    ext_origin_all: dict[str, str] = {}
    fallback_by_claim: dict[str, list[str]] = {}
    total_raw = 0

    for cl in claims:
        g = _gather_filtered_candidates(
            client, family, avoid, cl, card, as_of, log=log, population_first=population_first, sources=sources
        )
        ext_origin_all.update(g["ext_origin"])
        if g["fallback_keywords"] is not None:
            fallback_by_claim[cl.id] = g["fallback_keywords"]
            continue
        top = g["top"]
        bm25_orders[cl.id] = top
        total_raw += len(top)
        all_recs.update(g["recs"])
        for p in g["curated_dated"]:
            if p not in curated_all:
                curated_all.append(p)

    q_text = medcpt.hypothesis_query(card)

    # Optional Tier 0 candidate channel (strictly opt-in via tier0_provider or sources.tier0_leads)
    tier0_pmids: list[str] = []
    tier0_new = 0
    tier0_error = None
    t0_fn = tier0_provider or (getattr(sources, "tier0_leads", None) if sources is not None else None)
    if callable(t0_fn) and tier0_top_k > 0:
        try:
            raw_t0 = [str(p) for p in (t0_fn(q_text, as_of=as_of, top_k=tier0_top_k) or []) if p]
        except Exception as exc:  # noqa: BLE001 - PubMed alone goes on, and the log says that the channel was missing
            raw_t0, tier0_error = [], f"{type(exc).__name__}: {exc}"
        avoid_set = set(avoid or ())
        cand_t0 = [p for p in dict.fromkeys(raw_t0) if p not in avoid_set]
        if cand_t0:
            dated_t0 = _dated(cand_t0, as_of) if as_of else cand_t0
            missing_t0 = [p for p in dated_t0 if p not in all_recs]
            if missing_t0:
                fetched_t0 = pubmed.fetch(missing_t0) or {}
                all_recs.update(fetched_t0)
                tier0_new = sum(1 for p in missing_t0 if p in fetched_t0)
            for p in dated_t0:
                if p in all_recs:
                    tier0_pmids.append(p)
                    ext_origin_all.setdefault(p, "tier0")

    selected_raw, mc_scores = medcpt.select_unified(
        bm25_orders,
        all_recs,
        q_text,
        curated_pmids=curated_all,
        tier0_pmids=tier0_pmids or None,
        top_k=max(top_k * 2, top_k + 20),
        score_fn=score_fn,
    )
    from hyparena.search import pool_expand as pe
    selected = pe.select_primary_first_with_review_backfill(selected_raw, all_recs, top_k, min_review_slots=2)
    rank_pos = {p: i for i, p in enumerate(selected)}
    tier0_set = set(tier0_pmids)
    outcome_claim_ids = {cl.id for cl in claims if getattr(cl, "role", None) == "outcome"}
    if not outcome_claim_ids:
        outcome_claim_ids = {cl.id for cl in claims}

    per_claim: dict[str, list[str]] = {}
    for cl in claims:
        if cl.id in fallback_by_claim:
            per_claim[cl.id] = fallback_by_claim[cl.id]
            continue
        own_pool = set(bm25_orders.get(cl.id) or [])
        if tier0_set and cl.id in outcome_claim_ids:
            own_pool |= tier0_set
        own_hits = sorted([p for p in selected if p in own_pool], key=lambda p: rank_pos[p])[:CAP]
        if not own_hits and selected:
            # If a secondary/mechanism claim had zero overlap in the global top-K, keep its top-5 by MedCPT/BM25
            own_order = bm25_orders.get(cl.id) or []
            own_hits = medcpt.fuse_order_and_scores(
                own_order, {p: mc_scores[p] for p in own_order if p in mc_scores}
            )[:5]
        per_claim[cl.id] = own_hits

    if log is not None:
        unique_n = len(mc_scores)
        log.append({
            "kind": "search_unified_medcpt",
            "card": getattr(card, "id", ""),
            "claims": [cl.id for cl in claims],
            "total_raw": total_raw,
            "unique_candidates": unique_n,
            "dedup_saved": max(0, total_raw - unique_n),
            "tier0_candidates": len(tier0_pmids),
            "tier0_new_abstracts": tier0_new,
            **({"tier0_error": tier0_error} if tier0_error else {}),
            "tier0_selected": [p for p in selected if ext_origin_all.get(p) == "tier0"],
            "top_k": top_k,
            "selected": selected,
            "external_selected": {p: ext_origin_all[p] for p in selected if p in ext_origin_all},
        })
    return per_claim


def _links(pmid: str, name: str) -> list[str]:
    import httpx
    try:
        r = httpx.get("https://eutils.ncbi.nlm.nih.gov/entrez/eutils/elink.fcgi",
                      params={"dbfrom": "pubmed", "db": "pubmed", "id": pmid, "linkname": name, "retmode": "json"}, timeout=60).json()
        return [str(x) for ls in r.get("linksets", []) for db in ls.get("linksetdbs", []) for x in db.get("links", [])]
    except Exception:                                     # noqa: BLE001 - a failed link is no candidates, not an error
        return []


def two_stage_queries(claim, card) -> dict[str, list[str]]:
    """Build 2+2 diagnostic queries (evaluation-calibration-2026-11-25.md section 2):
    - stage_1_mechanism (up to 2 queries): canonical mechanism/class + phenotype, stripping brand-only names when a
      class/target facet or MeSH heading is present.
    - stage_2_contribution (up to 2 queries): exact claimed contribution + decisive contrast / population.
    """
    import re

    def _clean(s: str) -> str:
        return re.sub(r"[\"'()\[\]/]+", " ", (s or "")).strip()

    facets = getattr(claim, "mechanism_facets", None) or {}
    agent_or_class = _clean(facets.get("class") or facets.get("target") or facets.get("physical_action") or "")
    interventions = [_clean(i.label) for i in card.pico.intervention if i.label and i.label.lower() != "unknown"]
    subject = _clean(claim.subject.label)
    outcome = _clean(link_outcome(claim))
    pop = _clean(card.pico.population.who)
    if pop.lower() in GENERIC_POPULATIONS:
        pop = ""
    comparator = _clean(claim.qualifiers.get("comparator") or card.pico.comparator.label or "")
    if comparator.lower() in {"", "unknown", "none", "placebo", "sham", "untreated", "usual care", "standard care"}:
        comparator = ""

    # Stage 1: canonical mechanism / intervention class + phenotype (no narrow design words)
    mech_core = agent_or_class or (interventions[0] if interventions else subject)
    stage_1: list[str] = []
    if mech_core and outcome:
        stage_1.append(f"{mech_core} {outcome}".strip())
    if subject and outcome and subject.lower() != mech_core.lower():
        stage_1.append(f"{subject} {outcome}".strip())
    elif mech_core and pop:
        stage_1.append(f"{mech_core} {pop}".strip())
    stage_1 = list(dict.fromkeys(q for q in stage_1 if q))[:2]

    # Stage 2: exact contribution + population / decisive contrast / primary outcome
    stage_2: list[str] = []
    pq = population_query(claim, card)
    if pq:
        stage_2.append(pq)
    exact_parts = [p for p in (subject or mech_core, outcome, pop, comparator) if p]
    if exact_parts:
        stage_2.append(" ".join(dict.fromkeys(exact_parts)))
    exp_outcome = _clean(getattr(card.decisive_experiment, "primary_outcome", "") or card.pico.outcome.label or "")
    if exp_outcome and exp_outcome.lower() != "unknown" and exp_outcome.lower() != outcome.lower():
        stage_2.append(" ".join(dict.fromkeys(p for p in (subject or mech_core, exp_outcome, pop) if p)))
    stage_2 = list(dict.fromkeys(q for q in stage_2 if q and q not in stage_1))[:2]

    return {"stage_1_mechanism": stage_1, "stage_2_contribution": stage_2}


def retrieve_two_stage(
    claim,
    card,
    as_of: Optional[str] = None,
    retmax: int = CAP,
    log: Optional[list] = None,
    search_fn=None,
    sources=None,
) -> tuple[list[str], dict[str, str]]:
    """Run the 2+2 two-stage retrieval within the same CAP budget and return (pmids, provenance_by_pmid).

    `search_fn`: optional injectable callable `(query, retmax, as_of) -> list[str]` for deterministic offline tests.
    """
    if search_fn is None:
        from hyparena.tools import pubmed
        search_fn = lambda q, r, d: pubmed.search(q, retmax=r, as_of=d)

    plan = two_stage_queries(claim, card)
    per_stage_lists: list[tuple[str, list[str]]] = []
    for stage in ("stage_1_mechanism", "stage_2_contribution"):
        for q in plan[stage]:
            hits = [str(p) for p in (search_fn(q, retmax, as_of) or [])]
            per_stage_lists.append((stage, hits))

    merged: list[str] = []
    provenance: dict[str, str] = {}
    for idx in range(retmax):
        for stage, lst in per_stage_lists:
            if idx < len(lst):
                p = lst[idx]
                if p not in provenance:
                    provenance[p] = stage
                    merged.append(p)
                    if len(merged) >= retmax:
                        break
        if len(merged) >= retmax:
            break

    source_trace: list[dict] = []
    if sources is not None:
        # At production CAP (>= 10), only exact-match curated intervention/trial leads (CT.gov, DrugAge) may replace up to 2
        # uncorroborated tail PubMed slots; broader gene/pathway/co-occurrence leads (Open Targets, Reactome,
        # Open Genes, PubTator3) backfill unused CAP slots with zero displacement of baseline PubMed hits.
        seed_q = plan["stage_1_mechanism"][0] if plan["stage_1_mechanism"] else ""
        curated_opt, backfill_opt = _collect_external_leads(
            claim, card, seed_q, as_of, sources, source_trace,
            search_fn=search_fn, query_limit=min(5, retmax), mech_as_curated=(retmax < 10),
        )

        # Any baseline PubMed hit corroborated by an external source is protected from tail displacement
        corroborated: set[str] = set()
        for src_hits in (*curated_opt.values(), *backfill_opt.values()):
            for hit in src_hits:
                if hit in provenance:
                    corroborated.add(hit)

        curated_extra: dict[str, str] = {}
        if curated_opt:
            for hits in zip_longest(*curated_opt.values()):
                for origin, hit in zip(curated_opt, hits):
                    if hit and hit.isascii() and hit.isdigit() and hit not in provenance:
                        curated_extra.setdefault(hit, origin)

        backfill_extra: dict[str, str] = {}
        if backfill_opt:
            for hits in zip_longest(*backfill_opt.values()):
                for origin, hit in zip(backfill_opt, hits):
                    if (hit and hit.isascii() and hit.isdigit()
                            and hit not in provenance and hit not in curated_extra):
                        backfill_extra.setdefault(hit, origin)

        all_extra_ids = list(curated_extra) + list(backfill_extra)
        if all_extra_ids:
            try:
                dated_set = set(_dated(all_extra_ids, as_of))
            except (httpx.HTTPError, RuntimeError):
                dated_set = set()
                source_trace.append({"source": "pubmed", "status": "lead_date_check_unavailable"})

            dated_curated = [p for p in curated_extra if p in dated_set]
            dated_backfill = [p for p in backfill_extra if p in dated_set]

            # Fill empty slots first (zero displacement), then allow curated leads up to a tight tail budget
            free_slots = max(0, retmax - len(merged))
            max_replace = 2 if retmax >= 10 else min(3, max(0, retmax - 1))
            selected_curated = dated_curated[: free_slots + max_replace]
            need_drop = max(0, len(merged) + len(selected_curated) - retmax)
            if need_drop > 0:
                kept: list[str] = []
                dropped = 0
                for p in reversed(merged):
                    if dropped < need_drop and p not in corroborated:
                        dropped += 1
                        continue
                    kept.append(p)
                merged = list(reversed(kept))
            merged = merged + selected_curated[: max(0, retmax - len(merged))]

            # Broad co-occurrence leads (PubTator3) backfill ONLY unused CAP slots (never displace PubMed)
            rem_slots = max(0, retmax - len(merged))
            if rem_slots > 0 and dated_backfill:
                merged = merged + dated_backfill[:rem_slots]

            extra_map = {**curated_extra, **backfill_extra}
            provenance = {pmid: extra_map[pmid] if pmid in extra_map else provenance[pmid] for pmid in merged}

    if log is not None:
        log.append(
            {
                "kind": "search_two_stage",
                "claim": claim.id,
                "budget_cap": retmax,
                "stage_1_queries": plan["stage_1_mechanism"],
                "stage_2_queries": plan["stage_2_contribution"],
                "selected": merged,
                "pmid_provenance": provenance,
                **({"external_sources": source_trace} if source_trace else {}),
            }
        )
    return merged, provenance
