"""Source-specific retrieval with a common cache and separate search and reading outputs."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date

from hyparena.tools import compounds, drugage, pmc, trials
from hyparena.tools.source_cache import SourceCache

NCBI_PMC = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
OPENALEX_API = "https://api.openalex.org"
EUROPE_PMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"
UNIPROT = "https://rest.uniprot.org/uniprotkb"
TARGETS = "https://api.platform.opentargets.org/api/v4/graphql"
PUBTATOR3 = "https://www.ncbi.nlm.nih.gov/research/pubtator3-api/search/"
OPEN_GENES = "https://open-genes.com/api/gene"
CHEMBL_API = "https://www.ebi.ac.uk/chembl/api/data"
OPENFDA_LABEL = "https://api.fda.gov/drug/label.json"
MPD_ITP_API = "https://phenome.jax.org/api/itp/interventions"
NCT = re.compile(r"\bNCT[0-9]{8}\b", re.I)
REGISTERED = re.compile(r"regist(?:ered|ration)|clinicaltrials\.gov|trial identifi", re.I)
NAME = re.compile(r"[A-Za-z][A-Za-z0-9-]{1,17}")
SYMBOL = re.compile(r"\b[A-Z][A-Z0-9]{2,14}\b")
TAXA = {"human": 9606, "homo sapiens": 9606, "mouse": 10090, "mus musculus": 10090,
        "rat": 10116, "rattus norvegicus": 10116}
DISEASE_NAMES = {"copd": "chronic obstructive pulmonary disease"}
UNIPROT_FIELDS = "accession,gene_names,organism_id,xref_ensembl,xref_reactome"

DISEASE_QUERY = """
query Disease($name: String!) {
  search(queryString: $name, entityNames: ["disease"], page: {index: 0, size: 8}) {
    hits { id name entity }
  }
}
"""
EVIDENCE_QUERY = """
query Evidence($target: String!, $disease: String!) {
  target(ensemblId: $target) {
    id
    evidences(efoIds: [$disease], size: 25) {
      rows { id datasourceId datatypeId literature }
    }
  }
  disease(efoId: $disease) { id }
}
"""


@dataclass
class SearchLeads:
    queries: list[tuple[str, str]] = field(default_factory=list)
    pmids: list[str] = field(default_factory=list)


@dataclass
class ArticleContext:
    full_text: str = ""
    pmcid: str = ""
    trial_results: list[str] = field(default_factory=list)
    trial_ids: list[str] = field(default_factory=list)
    provenance: list[dict] = field(default_factory=list)


def _parse_cutoff(as_of: str | None) -> date | None:
    s = (as_of or "").strip()
    if not s:
        return None
    if len(s) == 4 and s.isdigit():
        return date(int(s), 1, 1)
    if len(s) == 7 and s[4] == "-":
        return date.fromisoformat(f"{s}-01")
    return date.fromisoformat(s[:10])


class ExternalSources:
    def __init__(self, cache: SourceCache, as_of: str | None):
        self.cache = cache
        self.cutoff = _parse_cutoff(as_of)

    def search_leads(self, claim, card, mechanism_query: str, trace: list[dict]) -> SearchLeads:
        leads = SearchLeads()
        qualifiers = claim.qualifiers
        species = qualifiers.get("species") or card.pico.population.taxon or ""
        taxon = TAXA.get(species.casefold())
        target = (getattr(claim, "mechanism_facets", {}).get("target") or "").strip()
        entities = (claim.subject, claim.object)
        if not target:
            target = next((m.group() for e in reversed(entities) if (m := SYMBOL.search(e.label))), "")
        if not taxon or not NAME.fullmatch(target):
            return leads
        snapshot = self.cache.get("uniprot", f"{UNIPROT}/search", cutoff=self.cutoff, params={
            "query": f"(gene_exact:{target}) AND (organism_id:{taxon}) AND (reviewed:true)",
            "format": "json", "fields": UNIPROT_FIELDS, "size": 5,
        })
        data = snapshot.json()
        matches = [entry for entry in data.get("results", [])
                   if entry.get("organism", {}).get("taxonId") == taxon and entry.get("primaryAccession")]
        trace.append({**snapshot.provenance(), "target": target, "taxon": taxon, "resolved_count": len(matches)})
        if len(matches) != 1:
            return leads
        entry = matches[0]
        symbols = [row.get("geneName", {}).get("value", "") for row in entry.get("genes", [])]
        gene = next((s for s in symbols if NAME.fullmatch(s)), "")
        if not gene:
            return leads
        refs = entry.get("uniProtKBCrossReferences", [])
        paths = [
            {"id": row["id"], "name": prop["value"]} for row in refs
            if row.get("database") == "Reactome" and row.get("id", "").startswith("R-")
            for prop in row.get("properties", [])
            if prop.get("key") == "PathwayName" and prop.get("value")
        ]
        if paths:
            # Prefer a pathway sharing the wording of this search. The baseline still occupies its own slots.
            search_terms = set(re.findall(r"[a-z0-9]+", mechanism_query.casefold()))
            path = max(paths, key=lambda x: len(search_terms & set(re.findall(r"[a-z0-9]+", x["name"].casefold()))))
            trace.append({**snapshot.provenance(), "source": "reactome",
                          "via": "uniprot", "pathway_id": path["id"], "accession": entry["primaryAccession"]})
            leads.queries.append(("reactome", f"{mechanism_query} {path['name']}"))
        if gene.casefold() != target.casefold():
            leads.queries.append(("uniprot", f"{mechanism_query} {gene}"))
        if taxon != 9606:
            return leads
        ids = {prop["value"].split(".")[0] for row in refs if row.get("database") == "Ensembl"
               for prop in row.get("properties", [])
               if prop.get("key") == "GeneId" and re.fullmatch(r"ENSG[0-9]+(?:\.[0-9]+)?", prop.get("value", ""))}
        disease = qualifiers.get("condition") or card.pico.population.condition or ""
        disease = DISEASE_NAMES.get(disease.casefold(), disease)
        if len(ids) == 1 and disease.casefold() not in ("", "unknown"):
            leads.pmids = self._target_literature(ids.pop(), disease, trace)
        return leads

    def _target_literature(self, ensembl: str, name: str, trace: list[dict]) -> list[str]:
        snapshot = self.cache.get("open_targets", TARGETS, cutoff=self.cutoff,
                                  payload={"query": DISEASE_QUERY, "variables": {"name": name}})
        trace.append(snapshot.provenance())
        values = snapshot.json()
        hits = (values.get("data") or {}).get("search", {}).get("hits", [])
        diseases = {row["id"] for row in hits if row.get("entity") == "disease" and row.get("id")
                    and row.get("name", "").casefold() == name.casefold()}
        if not diseases:
            # Relaxed unambiguous match: all alphanumeric query tokens appear in exactly one disease hit
            q_toks = set(re.findall(r"[a-z0-9]{3,}", name.casefold()))
            if q_toks:
                fuzzy = {
                    row["id"] for row in hits
                    if row.get("entity") == "disease" and row.get("id")
                    and q_toks <= set(re.findall(r"[a-z0-9]{3,}", (row.get("name") or "").casefold()))
                }
                if len(fuzzy) == 1:
                    diseases = fuzzy
        if len(diseases) != 1 or values.get("errors"):
            return []
        disease = diseases.pop()
        snapshot = self.cache.get("open_targets", TARGETS, cutoff=self.cutoff,
                                  payload={"query": EVIDENCE_QUERY, "variables": {"target": ensembl, "disease": disease}})
        trace.append({**snapshot.provenance(), "target": ensembl, "disease": disease})
        values = snapshot.json()
        data = values.get("data") or {}
        target = data.get("target") or {}
        if values.get("errors") or target.get("id") != ensembl or (data.get("disease") or {}).get("id") != disease:
            return []
        rows = (target.get("evidences") or {}).get("rows", [])
        return list(dict.fromkeys(str(p) for row in rows for p in (row.get("literature") or [])
                                  if re.fullmatch(r"[0-9]+", str(p))))[:15]

    def article_context(self, pmid: str, abstract: str, *, full_text: bool = True,
                        registry: bool = True) -> ArticleContext:
        context = ArticleContext()
        metadata = self.cache.get("europe_pmc", f"{EUROPE_PMC}/search", params={
            "query": f"SRC:MED AND EXT_ID:{pmid}", "resultType": "core", "format": "json",
        })
        context.provenance.append(metadata.provenance())
        article = next((a for a in (metadata.json().get("resultList") or {}).get("result", [])
                        if a.get("pmid") == pmid and a.get("source") == "MED"), {})
        cutoff = self.cutoff or self.cache.today
        pmcid = article.get("pmcid", "")
        if (full_text and article.get("isOpenAccess") == "Y" and re.fullmatch(r"PMC[0-9]+", pmcid)
                and "0000-00-00" < (article.get("firstPublicationDate") or "") <= cutoff.isoformat()):
            response = self.cache.get("europe_pmc", f"{EUROPE_PMC}/{pmcid}/fullTextXML", cutoff=self.cutoff)
            context.provenance.append({**response.provenance(), "pmcid": pmcid})
            if response.status in ("ConnectError", "ConnectTimeout", "ReadTimeout", "http_500",
                                    "http_502", "http_503", "http_504"):
                response = self.cache.get("pmc", NCBI_PMC, cutoff=self.cutoff, params={
                    "db": "pmc", "id": pmcid, "retmode": "xml", "tool": "hyp-arena",
                })
                context.provenance.append({**response.provenance(), "pmcid": pmcid})
            if response.status == "ok":
                try:
                    context.full_text = pmc._sections(response.text)[:4500]
                    if context.full_text:
                        context.pmcid = pmcid
                    else:
                        context.provenance[-1]["status"] = "no_methods_or_results"
                except ET.ParseError:
                    context.provenance[-1]["status"] = "invalid_xml"
        if registry:
            checked_text = abstract + "\n" + context.full_text
            declared = list(dict.fromkeys(n.upper() for n in NCT.findall(checked_text)))
            linked = [row.get("trialId", "").upper() for row in
                      (article.get("clinicalTrialList") or {}).get("clinicalTrial", [])]
            for nct in list(dict.fromkeys(declared + [n for n in linked if NCT.fullmatch(n)]))[:2]:
                self._add_trial(context, pmid, nct, checked_text, cutoff)
        return context

    def _add_trial(self, context: ArticleContext, pmid: str, nct: str, text: str, cutoff: date) -> None:
        response = self.cache.get("clinicaltrials", f"{trials.API}/{nct}", cutoff=self.cutoff, allow_newer_snapshot=True)
        diagnostic = {**response.provenance(), "nct_id": nct}
        context.provenance.append(diagnostic)
        if response.status != "ok":
            return
        study = response.json()
        proto = study.get("protocolSection") or {}
        if (proto.get("identificationModule") or {}).get("nctId") != nct:
            diagnostic["status"] = "study_id_mismatch"
            return
        references = (proto.get("referencesModule") or {}).get("references", [])
        exposed = any(str(row.get("pmid")) == pmid and row.get("type") in ("RESULT", "DERIVED")
                      for row in references)
        stated = any(REGISTERED.search(text[max(0, m.start()-120):m.end()+70])
                     for m in NCT.finditer(text) if m.group().upper() == nct)
        if not exposed and not stated:
            diagnostic["status"] = "unverified_article_link"
            return
        result = trials.outcome_snapshot(study, cutoff)
        diagnostic.update(status=result["status"], version=result.get("snapshot_posted") or "",
                          results_first_posted=result.get("results_first_posted") or "")
        if result["status"] not in ("posted_results", "protocol_only"):
            return
        context.trial_ids.append(nct)
        context.trial_results.append(_trial_context(result))

    # ------------------------------------------------------------------
    # Package 1: Curated aging & normalized biomedical PMID leads
    # (DrugAge, Open Genes, PubTator3) — all strictly cached & provenance-logged
    # ------------------------------------------------------------------
    def _compound_aliases(self, name: str) -> list[str]:
        """Return canonical candidate names for `name`: itself, `compounds.resolve_alias`, and any cached PubChem/ChEMBL synonyms."""
        return compounds.cached_synonyms(name) or ([name.strip()] if (name or "").strip() else [])

    def _chembl_pref_name(self, comp: str) -> str:
        """Resolve an alias/synonym (e.g. 'dimethylbiguanide' -> 'metformin') via cached ChEMBL search."""
        if not comp or comp.lower() == "unknown":
            return ""
        resp = self.cache.get(
            "chembl", f"{CHEMBL_API}/molecule/search.json",
            params={"q": comp, "limit": 5}, cutoff=self.cutoff, allow_newer_snapshot=True,
        )
        if resp.status != "ok":
            return ""
        mols = resp.json().get("molecules") or []
        if not mols:
            return ""
        def _rank(m: dict) -> tuple[int, float]:
            hier = m.get("molecule_hierarchy") or {}
            is_parent = 1 if (hier.get("parent_chembl_id") and hier.get("parent_chembl_id") == m.get("molecule_chembl_id")) else 0
            return (is_parent, float(m.get("max_phase") or 0))
        mols.sort(key=_rank, reverse=True)
        return str(mols[0].get("pref_name") or "").strip().lower()

    def drugage_leads(self, card, trace: list[dict], *, limit: int = 8) -> dict:
        """Query local curated DrugAge database for intervention lifespan PMIDs
        and structured observations respecting `self.cutoff`."""
        ivs = [getattr(i, "label", "") for i in getattr(getattr(card, "pico", None), "intervention", None) or []]
        raw_ivs = [s.strip() for s in ivs if s and s.strip().lower() != "unknown"]
        keys = {
            re.sub(r"[^a-z0-9]+", "", cand.lower())
            for s in raw_ivs for cand in self._compound_aliases(s)
        }
        if not keys:
            return {"pmids": [], "records": []}
        try:
            all_rows = drugage.rows()
        except Exception:
            all_rows = []

        target_species = (
            getattr(getattr(getattr(card, "pico", None), "population", None), "taxon", "")
            or getattr(getattr(getattr(card, "pico", None), "population", None), "species", "")
            or getattr(getattr(getattr(card, "pico", None), "population", None), "who", "")
            or ""
        ).lower()
        want_mammal = any(w in target_species for w in ("human", "9606", "adult", "elder", "mouse", "mice", "mus", "rat", "mammal"))

        def _row_priority(row: dict) -> tuple[int, int, int]:
            sp = str(row.get("species") or "").lower()
            strain = str(row.get("strain") or "")
            bib = str(row.get("bibliographic_details") or "")
            is_mammal = any(m in sp for m in ("mus musculus", "rattus", "mouse", "rat"))
            exact_sp = 1 if (target_species and sp and (
                ("mouse" in target_species and "mus" in sp)
                or ("rat" in target_species and "rattus" in sp)
                or ("worm" in target_species or "elegans" in target_species) and "elegans" in sp
                or ("fly" in target_species or "drosophila" in target_species) and "drosophila" in sp
                or ("yeast" in target_species or "cerevisiae" in target_species) and "cerevisiae" in sp
            )) else 0
            sp_rank = 2 if exact_sp else (1 if (want_mammal and is_mammal) else 0)
            is_itp = 1 if ("UM-HET3" in strain or re.search(r"\b(?:Miller|Harrison|Strong|Nadon)\b", bib)) else 0
            has_sig = 1 if str(row.get("significance") or "").strip().upper() in ("S", "NS") else 0
            return (sp_rank, is_itp, has_sig)

        def _scan(match_keys: set[str]) -> tuple[list[str], list[dict]]:
            matched_pairs: list[tuple[tuple[int, int, int], dict]] = []
            cutoff_yr = self.cutoff.year if self.cutoff else None
            for row in all_rows:
                cname = re.sub(r"[^a-z0-9]+", "", str(row.get("compound_name") or "").lower())
                if not cname or cname not in match_keys:
                    continue
                yr_raw = str(row.get("year") or row.get("pub_year") or "").strip()
                yr = int(yr_raw[:4]) if yr_raw[:4].isdigit() else None
                if cutoff_yr is not None and yr is not None and yr > cutoff_yr:
                    continue
                pmid = str(row.get("pubmed_id") or row.get("pmid") or "").strip()
                rec = {
                    "compound": row.get("compound_name"),
                    "species": row.get("species"),
                    "strain": row.get("strain"),
                    "gender": row.get("gender"),
                    "avg_lifespan_change": row.get("avg_lifespan_change"),
                    "significance": row.get("significance"),
                    "pmid": pmid if pmid.isdigit() else "",
                    "bibliographic_details": row.get("bibliographic_details", ""),
                }
                matched_pairs.append((_row_priority(row), rec))
            matched_pairs.sort(key=lambda x: x[0], reverse=True)
            matched_r = [rec for _, rec in matched_pairs]
            pmids_r: list[str] = []
            for rec in matched_r:
                p = rec["pmid"]
                if p and p not in pmids_r:
                    pmids_r.append(p)
            return pmids_r, matched_r

        pmids, matched = _scan(keys)
        if not matched and self.cache.client is not None:
            extra_keys = set(keys)
            for s in raw_ivs:
                pref = self._chembl_pref_name(s)
                if pref:
                    extra_keys.add(re.sub(r"[^a-z0-9]+", "", pref))
            if extra_keys != keys:
                pmids, matched = _scan(extra_keys)
        trace.append({"source": "drugage", "status": "ok" if matched else "no_match",
                      "matched_rows": len(matched), "pmids": len(pmids[:limit])})
        return {"pmids": pmids[:limit], "records": matched[:20]}

    def opengenes_leads(self, claim, card, trace: list[dict], *, limit: int = 5) -> list[str]:
        """Fetch curated aging-gene primary PMIDs from Open Genes API (cached via SourceCache),
        resolving DOI-only Open Genes entries via batched Europe PMC lookup when needed."""
        target = (getattr(claim, "mechanism_facets", {}).get("target") or "").strip()
        if not target:
            for e in (getattr(claim, "subject", None), getattr(claim, "object", None)):
                lbl = getattr(e, "label", "") if e is not None else ""
                m = SYMBOL.search(lbl)
                if m:
                    target = m.group()
                    break
        if not target or not NAME.fullmatch(target):
            return []
        resp = self.cache.get("open_genes", f"{OPEN_GENES}/{target}", cutoff=self.cutoff, allow_newer_snapshot=True)
        trace.append({**resp.provenance(), "gene": target})
        if resp.status != "ok":
            return []
        data = resp.json()
        pmids: list[str] = []
        dois: list[str] = []
        priority_keys = (
            "increaseLifespan",
            "geneAssociatedWithLongevityEffects",
            "interventionToGeneImprovesVitalProcesses",
            "geneAssociatedWithProgeriaSyndromes",
            "lifespan",
            "ageRelatedChangesOfGene",
            "proteinRegulatesOtherGenes",
            "additionalEvidences",
        )
        blocks: list = []
        res_block = data.get("researches")
        if isinstance(res_block, dict):
            seen_k: set[str] = set()
            for pk in priority_keys:
                if pk in res_block:
                    blocks.append(res_block[pk])
                    seen_k.add(pk)
            for k, v in res_block.items():
                if k not in seen_k:
                    blocks.append(v)
        elif isinstance(res_block, list):
            blocks.append(res_block)
        for sec in ("lifespan", "studies"):
            if sec in data:
                blocks.append(data[sec])
        for item in blocks:
            rows = item if isinstance(item, list) else ([item] if isinstance(item, dict) else [])
            for sub in rows:
                if not isinstance(sub, dict):
                    continue
                p = str(sub.get("pmid") or "").strip()
                if p.isdigit() and p not in pmids:
                    pmids.append(p)
                else:
                    doi = str(sub.get("doi") or "").strip()
                    if doi and doi.startswith("10.") and doi not in dois:
                        dois.append(doi)
        if len(pmids) < limit and dois:
            batch = dois[: max(limit * 2, 12)]
            doi_q = " OR ".join(f'DOI:"{d}"' for d in batch)
            epmc = self.cache.get(
                "europe_pmc_doi", f"{EUROPE_PMC}/search",
                params={"query": doi_q, "format": "json", "resultType": "lite", "pageSize": len(batch)},
                cutoff=self.cutoff, allow_newer_snapshot=True,
            )
            if epmc.status == "ok":
                cutoff_iso = self.cutoff.isoformat() if self.cutoff else None
                for row in (epmc.json().get("resultList") or {}).get("result") or []:
                    p = str(row.get("pmid") or "").strip()
                    fpub = str(row.get("firstPublicationDate") or "")
                    if cutoff_iso and fpub and fpub[:10] > cutoff_iso:
                        continue
                    if p.isdigit() and p not in pmids:
                        pmids.append(p)
                        if len(pmids) >= limit:
                            break
        return pmids[:limit]

    def pubtator_leads(self, claim, card, trace: list[dict], *, limit: int = 5, max_pages: int = 3) -> list[str]:
        """Query PubTator3 normalized biomedical entity search for co-occurring primary PMIDs,
        filtering result dates against `self.cutoff` and paginating up to `max_pages` when needed."""
        subj = getattr(getattr(claim, "subject", None), "label", "") or ""
        obj = getattr(getattr(claim, "object", None), "label", "") or ""
        q = f"{subj} {obj}".strip()
        if len(q) < 4:
            return []
        cutoff_iso = self.cutoff.isoformat() if self.cutoff else None
        pmids: list[str] = []
        pages = max(1, max_pages) if cutoff_iso else 1
        for page in range(1, pages + 1):
            resp = self.cache.get("pubtator3", PUBTATOR3, params={"text": q, "page": page},
                                  cutoff=self.cutoff, allow_newer_snapshot=True)
            trace.append({**resp.provenance(), "query": q, "page": page})
            if resp.status != "ok":
                break
            payload = resp.json()
            rows = payload.get("results") or []
            if not rows:
                break
            for row in rows:
                rdate = str(row.get("date") or "").strip()
                if cutoff_iso and rdate:
                    rdate_cmp = rdate[:10] if len(rdate) >= 10 else (f"{rdate[:4]}-01-01" if rdate[:4].isdigit() else "")
                    if rdate_cmp and rdate_cmp > cutoff_iso:
                        continue
                p = str(row.get("pmid") or "").strip()
                if p.isdigit() and p not in pmids:
                    pmids.append(p)
                if len(pmids) >= limit:
                    break
            total_pages = int(payload.get("total_pages") or 1)
            if len(pmids) >= limit or page >= total_pages:
                break
        return pmids

    def europe_pmc_leads(self, claim, card, trace: list[dict], *, limit: int = 15) -> list[str]:
        """Relaxed, relevance-sorted Europe PMC search with native server-side date cutoff (`FIRST_PDATE`)
        and a consecutive-failure circuit breaker so sluggish EBI responses never stall batch runs."""
        if getattr(self, "_epmc_failures", 0) >= 3:
            trace.append({"source": "europe_pmc_search", "status": "circuit_breaker_open"})
            return []
        subj = re.sub(r"[\"'()\[\]/]+", " ", getattr(getattr(claim, "subject", None), "label", "") or "").strip()
        obj = re.sub(r"[\"'()\[\]/]+", " ", getattr(getattr(claim, "object", None), "label", "") or "").strip()
        measure = re.sub(r"[\"'()\[\]/]+", " ", (getattr(claim, "qualifiers", None) or {}).get("measure", "") or "").strip()
        outcome = measure if (obj.lower() in ("human", "humans", "mouse", "mice", "rat", "rats", "worm", "fly") and measure) else obj
        if len(subj) < 3 or len(outcome) < 3 or outcome.lower() == "unknown":
            return []
        cutoff_iso = (self.cutoff or self.cache.today).isoformat()
        subj_toks = [t for t in re.findall(r"[A-Za-z0-9\-]{3,}", subj)][:2]
        out_toks = [t for t in re.findall(r"[A-Za-z0-9\-]{3,}", outcome)][:2]
        if not subj_toks or not out_toks:
            return []
        s_clause = "(" + " AND ".join(f"TITLE_ABS:{t}" for t in subj_toks) + ")"
        o_clause = "(" + " AND ".join(f"TITLE_ABS:{t}" for t in out_toks) + ")"
        q = f"{s_clause} AND {o_clause} AND FIRST_PDATE:[1800-01-01 TO {cutoff_iso}]"
        resp = self.cache.get(
            "europe_pmc_search", f"{EUROPE_PMC}/search",
            params={"query": q, "format": "json", "resultType": "lite", "pageSize": max(limit, 15)},
            cutoff=self.cutoff, allow_newer_snapshot=True,
        )
        trace.append({**resp.provenance(), "query": q})
        if resp.status != "ok":
            self._epmc_failures = getattr(self, "_epmc_failures", 0) + 1
            return []
        self._epmc_failures = 0
        pmids: list[str] = []
        for row in (resp.json().get("resultList") or {}).get("result") or []:
            fpub = str(row.get("firstPublicationDate") or "")
            if self.cutoff and fpub and fpub[:10] > self.cutoff.isoformat():
                continue
            p = str(row.get("pmid") or "").strip()
            if p.isdigit() and p not in pmids:
                pmids.append(p)
            if len(pmids) >= limit:
                break
        return pmids

    def openalex_leads(self, claim, card, trace: list[dict], *, limit: int = 20) -> list[str]:
        """Free OpenAlex `/works` search returning pre-cutoff PMIDs (`to_publication_date <= cutoff`,
        `has_pmid:true`), proven on Stage 3 ablation to recover primary papers missed by PubMed + elink."""
        subj = re.sub(r"[\"'()\[\]/]+", " ", getattr(getattr(claim, "subject", None), "label", "") or "").strip()
        obj = re.sub(r"[\"'()\[\]/]+", " ", getattr(getattr(claim, "object", None), "label", "") or "").strip()
        measure = re.sub(r"[\"'()\[\]/]+", " ", (getattr(claim, "qualifiers", None) or {}).get("measure", "") or "").strip()
        outcome = measure if (obj.lower() in ("human", "humans", "mouse", "mice", "rat", "rats", "worm", "fly") and measure) else obj
        parts = [x for x in (subj, outcome) if len(x) >= 3 and x.lower() != "unknown"]
        if not parts:
            return []
        cutoff_iso = (self.cutoff or self.cache.today).isoformat()
        q = " ".join(parts)
        resp = self.cache.get(
            "openalex_search", f"{OPENALEX_API}/works",
            params={
                "search": q,
                "filter": f"has_pmid:true,to_publication_date:{cutoff_iso}",
                "per-page": min(50, max(limit, 15)),
                "select": "ids,publication_date,type",
            },
            cutoff=self.cutoff, allow_newer_snapshot=True,
        )
        trace.append({**resp.provenance(), "query": q})
        if resp.status != "ok":
            return []
        pmids: list[str] = []
        for w in resp.json().get("results") or []:
            pdate = str(w.get("publication_date") or "")
            if self.cutoff and pdate and pdate[:10] > self.cutoff.isoformat():
                continue
            pmid_url = str((w.get("ids") or {}).get("pmid") or "")
            m = re.search(r"(\d+)$", pmid_url)
            if m and m.group(1) not in pmids:
                pmids.append(m.group(1))
            if len(pmids) >= limit:
                break
        return pmids

    # ------------------------------------------------------------------
    # Package 2: First-tier structured external evidence connectors
    # (Direct CT.gov posted results + ROB-ME, ChEMBL target potency, OpenFDA safety, MPD/ITP)
    # ------------------------------------------------------------------
    def ctgov_posted_results(self, card, trace: list[dict], *, limit: int = 10) -> dict:
        """Direct ClinicalTrials.gov v2 search for completed/terminated trials by intervention
        (+ optional condition) BEFORE `self.cutoff`, capturing both:
          1. Unpublished trials with directly posted results (`hasResults == True`, `resultsFirstPostDate <= cutoff`)
          2. Silent prior completed trials (`ROB-ME`: completed before `cutoff` with no posted results & no result pub)
        """
        ivs = [getattr(i, "label", "") for i in getattr(getattr(card, "pico", None), "intervention", None) or []]
        iv = next((s.strip() for s in ivs if s and s.strip().lower() != "unknown"), "")
        if not iv:
            return {"posted_trials": [], "unposted_trials": [], "silent_prior_count": 0, "total_prior_completed": 0}
        cond = (getattr(getattr(getattr(card, "pico", None), "population", None), "condition", "") or "").strip()
        params: dict[str, str | int] = {
            "query.intr": iv,
            "filter.overallStatus": "COMPLETED,TERMINATED",
            "pageSize": min(25, max(limit, 10)),
            "format": "json",
        }
        if cond and cond.lower() != "unknown":
            params["query.cond"] = cond
        resp = self.cache.get("clinicaltrials_search", trials.API, params=params,
                              cutoff=self.cutoff, allow_newer_snapshot=True)
        cutoff = self.cutoff or self.cache.today
        diag = {**resp.provenance(), "intervention": iv, "condition": cond}
        trace.append(diag)
        if resp.status != "ok":
            return {"posted_trials": [], "unposted_trials": [], "silent_prior_count": 0, "total_prior_completed": 0}

        posted: list[dict] = []
        unposted: list[dict] = []
        result_pmids: list[str] = []
        derived_pmids: list[str] = []
        silent_n = 0
        prior_n = 0
        card_id = str(getattr(card, "id", "") or "").upper()
        for study in (resp.json().get("studies") or []):
            proto = study.get("protocolSection") or {}
            id_mod = proto.get("identificationModule") or {}
            nct = id_mod.get("nctId", "")
            if not nct or nct.upper() == card_id:
                continue
            st_mod = proto.get("statusModule") or {}
            comp = ((st_mod.get("primaryCompletionDateStruct") or {}).get("date")
                    or (st_mod.get("completionDateStruct") or {}).get("date") or "")
            if not comp or comp[:10] > cutoff.isoformat():
                continue
            prior_n += 1
            res_post = (st_mod.get("resultsFirstPostDateStruct") or {}).get("date") or ""
            refs = (proto.get("referencesModule") or {}).get("references") or []
            has_res_pub = False
            for rf in refs:
                if not isinstance(rf, dict):
                    continue
                rtype = rf.get("type")
                if rtype in ("RESULT", "DERIVED"):
                    has_res_pub = True
                    pmid = str(rf.get("pmid") or "").strip()
                    if pmid.isdigit():
                        bucket = result_pmids if rtype == "RESULT" else derived_pmids
                        if pmid not in bucket:
                            bucket.append(pmid)
            if study.get("hasResults") and res_post and res_post[:10] <= cutoff.isoformat():
                snap = trials.outcome_snapshot(study, cutoff)
                if snap.get("status") == "posted_results":
                    title = str(id_mod.get("briefTitle") or id_mod.get("officialTitle") or "").strip()
                    conds = [str(c).strip() for c in ((proto.get("conditionsModule") or {}).get("conditions") or []) if c]
                    posted.append({
                        "nct_id": nct,
                        "brief_title": title,
                        "conditions": conds[:5],
                        "overall_status": st_mod.get("overallStatus", ""),
                        "primary_completion": comp[:10],
                        "results_posted": res_post[:10],
                        "summary": _trial_context(snap),
                    })
            elif not study.get("hasResults"):
                if not has_res_pub:
                    silent_n += 1
                title = str(id_mod.get("briefTitle") or id_mod.get("officialTitle") or "").strip()
                conds = [str(c).strip() for c in ((proto.get("conditionsModule") or {}).get("conditions") or []) if c]
                des_mod = proto.get("designModule") or {}
                phases = [str(ph).strip() for ph in (des_mod.get("phases") or []) if ph]
                study_type = str(des_mod.get("studyType") or "").strip()
                unposted.append({
                    "nct_id": nct,
                    "brief_title": title,
                    "conditions": conds[:5],
                    "overall_status": st_mod.get("overallStatus", ""),
                    "phase": phases,
                    "study_type": study_type,
                    "primary_completion": comp[:10],
                    "has_results": False,
                    "summary": f"{study_type or 'INTERVENTIONAL'} {', '.join(phases) if phases else ''} ({st_mod.get('overallStatus', '')}, completed {comp[:10]}, no posted results)".strip(),
                })
        all_result_pmids = list(dict.fromkeys(result_pmids + derived_pmids))
        diag.update(total_prior_completed=prior_n, posted_count=len(posted),
                    unposted_count=len(unposted),
                    result_pmid_count=len(all_result_pmids), silent_prior_count=silent_n)
        return {
            "posted_trials": posted[:limit],
            "unposted_trials": unposted[:limit],
            "result_pmids": all_result_pmids[: max(limit, 10)],
            "silent_prior_count": silent_n,
            "total_prior_completed": prior_n,
        }

    def ctgov_trial_leads(self, claim, card, trace: list[dict], *, limit: int = 10) -> list[str]:
        """Return pre-cutoff `RESULT` / `DERIVED` PubMed IDs linked to prior completed/terminated ClinicalTrials.gov
        studies for this card's intervention (reusing the cached `ctgov_posted_results` lookup)."""
        if card is None:
            return []
        res = self.ctgov_posted_results(card, trace, limit=limit)
        return list(res.get("result_pmids") or [])[:limit]

    def chembl_target_activity(
        self, compound_label: str, target_symbol: str, trace: list[dict], *, limit: int = 10
    ) -> dict:
        """Query ChEMBL REST API (cached) for measured binding/functional potency (`IC50 / Ki / EC50 / Kd`)
        of `compound_label` on `target_symbol`. Explicitly returns assay type, units, organism, and
        `pchembl_value` — never infers clinical efficacy from potency alone."""
        comp = (compound_label or "").strip()
        tgt = (target_symbol or "").strip()
        if not comp or not tgt or comp.lower() == "unknown":
            return {"status": "not_applicable", "activities": []}

        m_exact = self.cache.get(
            "chembl", f"{CHEMBL_API}/molecule.json",
            params={"pref_name__iexact": comp, "limit": 5}, cutoff=self.cutoff, allow_newer_snapshot=True,
        )
        mols = m_exact.json().get("molecules") or []
        if not mols:
            m_resp = self.cache.get(
                "chembl", f"{CHEMBL_API}/molecule/search.json",
                params={"q": comp, "limit": 10}, cutoff=self.cutoff, allow_newer_snapshot=True,
            )
            mols = m_resp.json().get("molecules") or []
        t_resp = self.cache.get(
            "chembl", f"{CHEMBL_API}/target/search.json",
            params={"q": tgt, "limit": 10}, cutoff=self.cutoff, allow_newer_snapshot=True,
        )
        exact_mols = [m for m in mols if str(m.get("pref_name") or "").casefold() == comp.casefold()]
        pool_mols = exact_mols or mols
        def _mol_rank(m: dict) -> tuple[int, float]:
            hier = m.get("molecule_hierarchy") or {}
            is_parent = 1 if (hier.get("parent_chembl_id") and hier.get("parent_chembl_id") == m.get("molecule_chembl_id")) else 0
            ph = float(m.get("max_phase") or 0)
            return (is_parent, ph)
        pool_mols.sort(key=_mol_rank, reverse=True)
        chosen_mol = pool_mols[0] if pool_mols else None
        mol_id = None
        if chosen_mol:
            hier = chosen_mol.get("molecule_hierarchy") or {}
            mol_id = hier.get("parent_chembl_id") or chosen_mol.get("molecule_chembl_id")

        tgts = [x for x in (t_resp.json().get("targets") or []) if x.get("target_type") == "SINGLE PROTEIN"]
        def _tgt_rank(x: dict) -> tuple[int, int]:
            is_human = 1 if str(x.get("organism") or "") == "Homo sapiens" else 0
            syns = {
                str(s.get("component_synonym") or "").casefold()
                for c in (x.get("target_components") or [])
                for s in (c.get("target_component_synonyms") or [])
            }
            exact_sym = 1 if (tgt.casefold() in syns or str(x.get("pref_name") or "").casefold() == tgt.casefold()) else 0
            return (exact_sym, is_human)
        tgts.sort(key=_tgt_rank, reverse=True)
        tgt_id = tgts[0].get("target_chembl_id") if tgts else None
        if not mol_id or not tgt_id:
            trace.append({"source": "chembl_activity", "status": "unresolved_id",
                          "compound": comp, "target": tgt, "mol_id": mol_id, "tgt_id": tgt_id})
            return {"status": "unresolved_id", "mol_id": mol_id, "tgt_id": tgt_id, "activities": []}

        a_resp = self.cache.get(
            "chembl", f"{CHEMBL_API}/activity.json",
            params={
                "molecule_chembl_id": mol_id,
                "target_chembl_id": tgt_id,
                "standard_type__in": "IC50,Ki,EC50,Kd,Potency,AC50",
                "limit": max(limit, 20),
            },
            cutoff=self.cutoff, allow_newer_snapshot=True,
        )
        cutoff_yr = self.cutoff.year if self.cutoff else None
        acts: list[dict] = []
        for row in (a_resp.json().get("activities") or []):
            st = str(row.get("standard_type") or "")
            if st not in ("IC50", "Ki", "EC50", "Kd", "Potency", "AC50"):
                continue
            yr = row.get("document_year")
            if cutoff_yr is not None and isinstance(yr, int) and yr > cutoff_yr:
                continue
            acts.append({
                "standard_type": st,
                "standard_relation": row.get("standard_relation"),
                "standard_value": row.get("standard_value"),
                "standard_units": row.get("standard_units"),
                "pchembl_value": row.get("pchembl_value"),
                "assay_type": row.get("assay_type"),
                "assay_organism": row.get("target_organism"),
                "document_year": yr,
                "document_chembl_id": row.get("document_chembl_id"),
            })
        trace.append({**a_resp.provenance(), "source": "chembl_activity", "mol_id": mol_id,
                      "tgt_id": tgt_id, "n_activities": len(acts)})
        return {"status": "ok" if acts else "no_match", "mol_id": mol_id, "tgt_id": tgt_id, "activities": acts}

    def openfda_safety(self, compound_label: str, trace: list[dict]) -> dict:
        """Query official OpenFDA Drug Label API (cached) for verified boxed warnings, contraindications,
        and FDA-approved administration routes (for grounded living-human `safety_flags` & `readiness`)."""
        comp = (compound_label or "").strip()
        if not comp or comp.lower() == "unknown":
            return {"status": "not_applicable", "boxed_warning_present": False, "approved_routes": []}
        cutoff_str = self.cutoff.strftime("%Y%m%d") if self.cutoff else None
        date_clause = f" AND effective_time:[19000101 TO {cutoff_str}]" if cutoff_str else ""

        def _query_openfda(name: str):
            q = f'openfda.generic_name:"{name}"{date_clause}'
            return self.cache.get("openfda", OPENFDA_LABEL, params={"search": q, "limit": 10},
                                  cutoff=self.cutoff, allow_newer_snapshot=True)

        candidates = self._compound_aliases(comp)
        resp = _query_openfda(candidates[0])
        resolved_name = candidates[0]
        if resp.status != "ok" and len(candidates) > 1:
            for alt in candidates[1:]:
                r2 = _query_openfda(alt)
                if r2.status == "ok":
                    resp, resolved_name = r2, alt
                    break
        if resp.status != "ok" and self.cache.client is not None:
            pref = self._chembl_pref_name(comp)
            if pref and pref.casefold() not in {c.casefold() for c in candidates}:
                r3 = _query_openfda(pref)
                if r3.status == "ok":
                    resp, resolved_name = r3, pref
        diag = {**resp.provenance(), "compound": comp, "resolved_name": resolved_name}
        trace.append(diag)
        if resp.status != "ok":
            return {"status": resp.status, "boxed_warning_present": False, "approved_routes": []}
        results = resp.json().get("results") or []
        eligible = []
        for row in results:
            eff = str(row.get("effective_time") or "")
            if cutoff_str and eff and eff[:8] > cutoff_str:
                continue
            eligible.append(row)
        if not eligible:
            diag["status"] = "no_pre_cutoff_label"
            return {"status": "no_pre_cutoff_label", "boxed_warning_present": False, "approved_routes": []}

        def _is_single_ingredient(lbl: dict) -> bool:
            gnames = (lbl.get("openfda") or {}).get("generic_name") or []
            if not gnames:
                return True
            return any(("," not in str(g)) and (" and " not in str(g).lower()) for g in gnames)

        mono = [r for r in eligible if _is_single_ingredient(r)]
        pool = mono or eligible
        # Prefer a single-ingredient label with a boxed warning if any eligible Rx label carries one
        # (OTC labels omit boxed_warning; multi-ingredient combo labels can carry warnings for other actives).
        row = next((r for r in pool if r.get("boxed_warning")), pool[0])
        bw = " ".join(row.get("boxed_warning") or []).strip() if mono else ""
        contra = " ".join(row.get("contraindications") or []).strip()
        routes = sorted({
            str(r).lower()
            for el in pool
            for r in ((el.get("openfda") or {}).get("route") or [])
        })
        diag.update(boxed_warning_present=bool(bw), approved_routes=routes)
        return {
            "status": "ok",
            "effective_time": str(row.get("effective_time") or ""),
            "boxed_warning_present": bool(bw),
            "boxed_warning_excerpt": bw[:500],
            "contraindications_excerpt": contra[:500],
            "approved_routes": routes,
        }

    def mpd_itp_lookup(self, compound_label: str, trace: list[dict]) -> dict:
        """Retrieve curated NIA Interventions Testing Program (ITP) sex-stratified mouse lifespan results
        (positive and null) respecting `self.cutoff` — matching via compound aliases and ChEMBL `pref_name`."""
        comp = (compound_label or "").strip()
        if not comp or comp.lower() == "unknown":
            return {"status": "not_applicable", "cohorts": [], "pmids": []}
        keys = {re.sub(r"[^a-z0-9]+", "", cand.lower()) for cand in self._compound_aliases(comp)}
        cutoff_yr = self.cutoff.year if self.cutoff else None
        try:
            all_rows = drugage.rows()
        except Exception:
            all_rows = []

        def _scan_itp(match_keys: set[str]) -> list[dict]:
            found: list[dict] = []
            for row in all_rows:
                cname = re.sub(r"[^a-z0-9]+", "", str(row.get("compound_name") or "").lower())
                if not cname or cname not in match_keys:
                    continue
                bib = str(row.get("bibliographic_details") or "")
                strain = str(row.get("strain") or "")
                if "UM-HET3" not in strain and not re.search(r"\b(?:Miller|Harrison|Strong|Nadon)\b", bib):
                    continue
                yr_m = re.search(r"\b(19|20)\d{2}\b", bib)
                yr = int(yr_m.group()) if yr_m else None
                if cutoff_yr is not None and yr is not None and yr > cutoff_yr:
                    continue
                found.append({
                    "compound": row.get("compound_name"),
                    "strain": strain,
                    "sex": row.get("gender"),
                    "avg_lifespan_change_pct": row.get("avg_lifespan_change"),
                    "max_lifespan_change_pct": row.get("max_lifespan_change"),
                    "significance": row.get("significance"),
                    "year": yr,
                    "pmid": str(row.get("pubmed_id") or "").strip(),
                })
            return found

        cohorts = _scan_itp(keys)
        if not cohorts and self.cache.client is not None:
            pref = self._chembl_pref_name(comp)
            if pref:
                extra = keys | {re.sub(r"[^a-z0-9]+", "", pref)}
                if extra != keys:
                    cohorts = _scan_itp(extra)
        pmids = list(dict.fromkeys(c["pmid"] for c in cohorts if c["pmid"].isdigit()))
        trace.append({"source": "mpd_itp", "status": "ok" if cohorts else "no_match",
                      "compound": comp, "n_cohorts": len(cohorts), "n_pmids": len(pmids)})
        return {"status": "ok" if cohorts else "no_match", "cohorts": cohorts, "pmids": pmids}

    def intervention_dossier(self, card, trace: list[dict]) -> dict:
        """One-call structured external dossier for a card (CT.gov posted results + ROB-ME,
        OpenFDA label safety, DrugAge, NIA ITP, and ChEMBL target potency if a target is named)."""
        ivs = [getattr(i, "label", "") for i in getattr(getattr(card, "pico", None), "intervention", None) or []]
        iv = next((s.strip() for s in ivs if s and s.strip().lower() != "unknown"), "")
        target = ""
        for cl in getattr(card, "claims", None) or []:
            t = (getattr(cl, "mechanism_facets", {}).get("target") or "").strip()
            if t:
                target = t
                break
        return {
            "intervention": iv,
            "ctgov": self.ctgov_posted_results(card, trace),
            "openfda": self.openfda_safety(iv, trace) if iv else {"status": "not_applicable"},
            "drugage": self.drugage_leads(card, trace),
            "mpd_itp": self.mpd_itp_lookup(iv, trace) if iv else {"status": "not_applicable"},
            "chembl_activity": self.chembl_target_activity(iv, target, trace) if (iv and target) else {"status": "not_applicable"},
        }


def _trial_context(result: dict) -> str:
    lines = [result["nct_id"]]
    if result["status"] == "posted_results":
        for label, key in (("Posted primary", "primary_results"), ("Posted secondary", "secondary_results")):
            for row in result[key]:
                group_names = {g["id"]: g.get("title", "") for g in row.get("groups", []) if g.get("id")}
                analyses = [{**{k: a[k] for k in ("paramType", "paramValue", "pValue", "ciPctValue",
                                                 "ciLowerLimit", "ciUpperLimit") if k in a},
                             "compared_groups": [group_names.get(g, g) for g in a.get("groupIds", [])]}
                            for a in row.get("analyses", [])][:3]
                lines.append(f"{label}: {row.get('title', '')} ({row.get('timeFrame', '')}), "
                             f"units: {row.get('unitOfMeasure', '')}. "
                             + (json.dumps(analyses, ensure_ascii=False) if analyses else ""))
    for label, key in (("Registered primary", "registered_primary"), ("Registered secondary", "registered_secondary")):
        if measures := result[key]:
            lines.append(f"{label}: " + "; ".join(f"{r.get('measure', '')} ({r.get('timeFrame', '')})" for r in measures))
    return "\n".join(lines)[:2200]
