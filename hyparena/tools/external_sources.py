"""Source-specific retrieval with a common cache and separate search and reading outputs."""
from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date

from hyparena.tools import pmc, trials
from hyparena.tools.source_cache import SourceCache

NCBI_PMC = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi"
EUROPE_PMC = "https://www.ebi.ac.uk/europepmc/webservices/rest"
UNIPROT = "https://rest.uniprot.org/uniprotkb"
TARGETS = "https://api.platform.opentargets.org/api/v4/graphql"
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
    evidences(efoIds: [$disease], size: 10) {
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


class ExternalSources:
    def __init__(self, cache: SourceCache, as_of: str | None):
        self.cache = cache
        self.cutoff = date.fromisoformat(as_of) if as_of else None

    def search_leads(self, claim, card, mechanism_query: str, trace: list[dict]) -> SearchLeads:
        leads = SearchLeads()
        qualifiers = claim.qualifiers
        species = qualifiers.get("species") or card.pico.population.taxon or ""
        taxon = TAXA.get(species.casefold())
        target = (getattr(claim, "mechanism_facets", {}).get("target") or "").strip()
        entities = (claim.subject, claim.object)
        if not target and getattr(claim, "link", None) in ("engagement", "pathway", "step", "effect"):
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
                                  if re.fullmatch(r"[0-9]+", str(p))))[:5]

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
