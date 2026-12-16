"""Stage 7B Human Risk-of-Bias (RoB 2 / Cochrane) Methodological Threats Benchmark.

Builds a multi-domain benchmark of real RCTs with human expert Risk-of-Bias ratings extracted
from open-access PMC systematic reviews (`sysreview_harvest.py`), enriched with PubMed metadata
and pre-results ClinicalTrials.gov v2 protocol fields where linked by NCT ID.

Separates a priori design domains (scorable before results from protocol/registry text):
  - `control_allocation`    <- worst(`randomization_process`, `allocation_concealment`)
  - `blinding`              <- `blinding_assessors`
  - `attention_expectation` <- `blinding_participants`
  - `multiplicity`          <- `selective_reporting`
from post-hoc execution domains (`missing_outcome_data`, `deviations`), which are preserved for
auditability but excluded from pre-trial design scoring.

Usage:
    python -m scripts.validation.rob_threats_bench build --reviews-dir /path/to/systematic_reviews --out-dir /path/to/rob-threats-benchmark
    python -m scripts.validation.rob_threats_bench evaluate /path/to/rob-threats-benchmark/benchmark.json --out baseline_v5.json
    python -m scripts.validation.rob_threats_bench score /path/to/rob-threats-benchmark/benchmark.json baseline_v5.json
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional

import httpx

from hyparena.alternatives import threats
from hyparena.card.models import (
    Claim,
    ClaimVerification,
    DecisiveExperiment,
    Entity,
    HypothesisCard,
    Intervention,
    Outcome,
    Pico,
    Population,
)
from hyparena.scoring import rules_v5
from hyparena.tools import compounds
from scripts.validation.sysreview_harvest import MONTHS, SAFETY_EXCLUDE_RE

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
CTGOV_API = "https://clinicaltrials.gov/api/v2/studies"

RISK_RANK = {"low": 0, "some_concerns": 1, "high": 2}
STATUS_TO_RISK = {"addressed": "low", "unreported": "some_concerns", "violated": "high"}
NCT_RE = re.compile(r"\bNCT\d{8}\b", re.I)


def worst_risk(levels: list[Optional[str]]) -> Optional[str]:
    valid = [x for x in levels if x in RISK_RANK]
    if not valid:
        return None
    return max(valid, key=lambda x: RISK_RANK[x])


def map_rob_to_apriori_domains(rob_domains: dict[str, str]) -> dict[str, Any]:
    """Map raw RoB 2 / Cochrane 1 domain ratings onto a priori `threats.checklist_v5` domains."""
    apriori: dict[str, str] = {}
    ca = worst_risk([rob_domains.get("randomization_process"), rob_domains.get("allocation_concealment")])
    if ca:
        apriori["control_allocation"] = ca
    if rob_domains.get("blinding_assessors") in RISK_RANK:
        apriori["blinding"] = rob_domains["blinding_assessors"]
    if rob_domains.get("blinding_participants") in RISK_RANK:
        apriori["attention_expectation"] = rob_domains["blinding_participants"]
    if rob_domains.get("selective_reporting") in RISK_RANK:
        apriori["multiplicity"] = rob_domains["selective_reporting"]

    post_hoc = {k: rob_domains[k] for k in ("missing_outcome_data", "deviations") if rob_domains.get(k) in RISK_RANK}
    return {
        "apriori_domains": apriori,
        "post_hoc_domains": post_hoc,
        "design_worst_risk": worst_risk(list(apriori.values())),
        "overall_rob": rob_domains.get("overall"),
    }


def _fetch_pubmed_metadata(pmids: list[str], cache_path: Path) -> dict[str, dict[str, Any]]:
    cache: dict[str, dict[str, Any]] = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    missing = [p for p in pmids if p not in cache]
    if missing:
        client = httpx.Client(timeout=30.0)
        try:
            for start in range(0, len(missing), 100):
                chunk = missing[start:start + 100]
                try:
                    r = client.get(
                        f"{EUTILS}/efetch.fcgi",
                        params={"db": "pubmed", "id": ",".join(chunk), "retmode": "xml", "tool": "hyp-arena"},
                    )
                    r.raise_for_status()
                except httpx.HTTPError:
                    time.sleep(1.5)
                    continue
                root = ET.fromstring(r.content)
                for art in root.findall(".//PubmedArticle"):
                    pmid = (art.findtext(".//MedlineCitation/PMID") or "").strip()
                    if not pmid:
                        continue
                    title = " ".join("".join(art.find(".//ArticleTitle").itertext()).split()) if art.find(".//ArticleTitle") is not None else ""
                    abs_parts = [" ".join("".join(ab.itertext()).split()) for ab in art.findall(".//Abstract/AbstractText")]
                    abstract = " ".join(p for p in abs_parts if p)
                    # Publication date
                    pd = art.find(".//Journal/JournalIssue/PubDate")
                    y = (pd.findtext("Year") if pd is not None else None) or ""
                    if not y and pd is not None:
                        ym = re.search(r"\b((?:19|20)\d{2})\b", pd.findtext("MedlineDate") or "")
                        y = ym.group(1) if ym else ""
                    m_raw = (pd.findtext("Month") if pd is not None else None) or "1"
                    m = int(m_raw) if m_raw.isdigit() and 1 <= int(m_raw) <= 12 else MONTHS.get(m_raw.lower().rstrip("."), 1)
                    d_raw = (pd.findtext("Day") if pd is not None else None) or "1"
                    d = int(d_raw) if d_raw.isdigit() and 1 <= int(d_raw) <= 31 else 1
                    pub_date = f"{int(y):04d}-{m:02d}-{d:02d}" if y.isdigit() else ""
                    pub_types = [pt.text.strip() for pt in art.findall(".//PublicationTypeList/PublicationType") if pt.text]
                    # Linked ClinicalTrials.gov NCT IDs (databank + abstract)
                    ncts: list[str] = []
                    for db in art.findall(".//DataBankList/DataBank"):
                        if (db.findtext("DataBankName") or "").strip().lower() == "clinicaltrials.gov":
                            for acc in db.findall(".//AccessionNumber"):
                                if acc.text and NCT_RE.fullmatch(acc.text.strip()):
                                    ncts.append(acc.text.strip().upper())
                    for m_nct in NCT_RE.findall(abstract):
                        if m_nct.upper() not in ncts:
                            ncts.append(m_nct.upper())
                    cache[pmid] = {
                        "pmid": pmid,
                        "title": title,
                        "abstract": abstract,
                        "pub_date": pub_date,
                        "pub_types": pub_types,
                        "nct_ids": ncts,
                        "retracted": any("retracted" in pt.lower() for pt in pub_types),
                    }
                time.sleep(0.35)
        finally:
            client.close()
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return cache


def _extract_ctgov_protocol(study_json: dict[str, Any]) -> dict[str, Any]:
    ps = study_json.get("protocolSection") or {}
    ident = ps.get("identificationModule") or {}
    status = ps.get("statusModule") or {}
    design = ps.get("designModule") or {}
    dinfo = design.get("designInfo") or {}
    minfo = dinfo.get("maskingInfo") or {}
    arms_mod = ps.get("armsInterventionsModule") or {}
    out_mod = ps.get("outcomesModule") or {}
    cond_mod = ps.get("conditionsModule") or {}
    desc_mod = ps.get("descriptionModule") or {}
    elig_mod = ps.get("eligibilityModule") or {}

    alloc_raw = (dinfo.get("allocation") or "").upper()
    allocation = "randomized" if alloc_raw == "RANDOMIZED" else ("non_randomized" if alloc_raw in ("NON_RANDOMIZED", "NA") else "unknown")
    model = (dinfo.get("interventionModel") or "").lower().replace("_", " ")
    who_masked = [w.lower().replace("_", " ") for w in (minfo.get("whoMasked") or [])]
    masking_level = (minfo.get("masking") or "").upper()
    arms = [
        {"label": a.get("label", ""), "type": (a.get("type") or "").lower().replace("_", " "), "description": (a.get("description") or "")[:240]}
        for a in (arms_mod.get("armGroups") or [])
    ]
    interventions = [
        {"type": (iv.get("type") or "").lower(), "name": iv.get("name", "")}
        for iv in (arms_mod.get("interventions") or [])
    ]
    prim_outs = [
        f"{o.get('measure', '')} ({o.get('timeFrame', '')})".strip()
        for o in (out_mod.get("primaryOutcomes") or [])
        if o.get("measure")
    ]
    n_planned = (design.get("enrollmentInfo") or {}).get("count")
    submit_date = (status.get("studyFirstSubmitDate") or status.get("startDateStruct", {}).get("date") or "")[:10]

    # Clean pre-results protocol text (no results section!)
    proto_lines = [
        f"Title: {ident.get('briefTitle') or ident.get('officialTitle') or ''}",
        f"Conditions: {', '.join(cond_mod.get('conditions') or [])}",
        f"Design: allocation={allocation}; model={model or 'unknown'}; masking={masking_level or 'unknown'} ({', '.join(who_masked) or 'none'}); N={n_planned}",
        f"Arms: {'; '.join(f'{a['label']} [{a['type']}]' for a in arms[:6])}",
        f"Primary outcomes: {'; '.join(prim_outs[:6])}",
        f"Summary: {(desc_mod.get('briefSummary') or '').strip()[:900]}",
    ]
    return {
        "nct_id": ident.get("nctId", ""),
        "submit_date": submit_date,
        "brief_title": ident.get("briefTitle", ""),
        "conditions": cond_mod.get("conditions") or [],
        "sex": (elig_mod.get("sex") or "").lower(),
        "allocation": allocation,
        "model": model,
        "masking": masking_level,
        "masked": who_masked,
        "arms": arms,
        "interventions": interventions,
        "n_planned": int(n_planned) if isinstance(n_planned, int) else None,
        "primary_outcomes": prim_outs,
        "protocol_text": "\n".join(proto_lines),
    }


def _fetch_ctgov_protocols(nct_ids: list[str], cache_path: Path) -> dict[str, dict[str, Any]]:
    cache: dict[str, dict[str, Any]] = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    missing = [
        n for n in sorted(set(nct_ids))
        if n not in cache or cache[n].get("error") or cache[n].get("rate_limited") or cache[n].get("not_found")
    ]
    if missing:
        client = httpx.Client(timeout=20.0)
        try:
            for nct in missing:
                got = None
                for attempt in range(4):
                    try:
                        r = client.get(f"{CTGOV_API}/{nct}")
                        if r.status_code == 429:
                            time.sleep(2.5 * (attempt + 1))
                            continue
                        if r.status_code == 200:
                            got = _extract_ctgov_protocol(r.json())
                        else:
                            got = {"nct_id": nct, "not_found": True}
                        break
                    except httpx.HTTPError:
                        time.sleep(1.5 * (attempt + 1))
                cache[nct] = got if got is not None else {"nct_id": nct, "error": True}
                time.sleep(0.25)
        finally:
            client.close()
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return cache


def _card_from_ctgov(case: dict[str, Any]) -> HypothesisCard:
    """Build a deterministic `HypothesisCard` directly from CT.gov pre-results protocol fields."""
    proto = case["ctgov_protocol"]
    arm_types = [a.get("type", "") for a in (proto.get("arms") or [])]
    if any("placebo" in t for t in arm_types):
        ctrl = "placebo"
    elif any("sham" in t for t in arm_types):
        ctrl = "placebo"
    elif any("active" in t for t in arm_types):
        ctrl = "active"
    elif any("no intervention" in t for t in arm_types) or len(arm_types) >= 2:
        ctrl = "usual_care"
    elif len(arm_types) <= 1 or "single group" in (proto.get("model") or ""):
        ctrl = "none"
    else:
        ctrl = "unknown"

    alloc = proto.get("allocation") or "unknown"
    if len(arm_types) <= 1 or "single group" in (proto.get("model") or ""):
        design = "single_arm"
    elif alloc == "randomized":
        design = "rct"
    elif alloc == "non_randomized":
        design = "other"
    else:
        design = "unknown"

    masked = set(proto.get("masked") or [])
    mlvl = (proto.get("masking") or "").upper()
    if {"participant", "outcomes assessor"} <= masked or mlvl in ("DOUBLE", "TRIPLE", "QUADRUPLE"):
        blinding = "double_blind"
    elif "outcomes assessor" in masked:
        blinding = "assessor_blind"
    elif mlvl == "NONE":
        blinding = "open_label"
    else:
        blinding = "unknown"

    prim_list = list(proto.get("primary_outcomes") or [])
    prim_one = prim_list[0] if prim_list else "clinical outcome"
    # Distinguish lab biomarker vs functional/clinical endpoint roughly from primary outcome label
    is_bio = bool(re.search(r"\b(?:serum|plasma|blood|level|concentration|biomarker|hba1c|cholesterol|glucose|crp|il-6|cytokine)\b", prim_one, re.I))
    ep = "biomarker" if is_bio else "healthspan"
    iv_name = (proto.get("interventions") or [{}])[0].get("name") or "study intervention"
    cond = (proto.get("conditions") or ["trial participants"])[0]

    return HypothesisCard(
        id=case["case_id"],
        raw_id=case["case_id"],
        hypothesis_type="interventional",
        claim_plain=proto.get("brief_title") or case["title"],
        pico=Pico(
            population=Population(taxon="NCBITaxon:9606", label=cond, condition=cond, span=cond),
            intervention=[Intervention(type="other", label=iv_name, span=iv_name)],
            outcome=Outcome(endpoint=ep, metric=prim_one[:120], direction="improve", span=prim_one[:120]),
        ),
        claims=[
            Claim(
                id="c1",
                subject=Entity(label=iv_name),
                relation="improves_healthspan_in" if ep != "biomarker" else "changes_biomarker",
                object=Entity(label="human" if ep != "biomarker" else prim_one[:120]),
                qualifiers={"species": "human", "measure": prim_one[:120]},
                role="outcome",
                link="outcome",
                primary=True,
                stated_as="claimed",
                part="chain",
                level="organism",
                source_span=(proto.get("brief_title") or case["title"])[:160],
            )
        ],
        decisive_experiment=DecisiveExperiment(
            system="human",
            endpoint=ep,
            design=design,
            control=ctrl,
            duration_class="months",
            n_planned=proto.get("n_planned"),
            primary_outcome=prim_one[:160],
            primary_outcomes=[x[:160] for x in prim_list[:10]],
            arms=[a.get("label", "") for a in (proto.get("arms") or []) if a.get("label")],
            registry={
                "allocation": alloc,
                "model": proto.get("model") or "",
                "masked": list(masked),
                "arms": proto.get("arms") or [],
            },
            blinding=blinding,
            randomization=alloc if alloc in ("randomized", "non_randomized") else "unknown",
            tested_scope="direct",
            span=proto.get("protocol_text", "")[:900],
        ),
    )


def build_benchmark(reviews_dir: Path, out_dir: Path) -> dict[str, Any]:
    """Assemble the multi-domain Stage 7B Human RoB benchmark from saved parsed systematic reviews."""
    out_dir.mkdir(parents=True, exist_ok=True)
    by_pmid: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for pf in sorted((reviews_dir / "parsed").glob("*.json")):
        rev = json.loads(pf.read_text(encoding="utf-8"))
        if rev.get("safety") != "ok":
            continue
        for rr in rev.get("rob_trials") or []:
            pmid = rr.get("pmid")
            if not pmid:
                continue
            by_pmid[pmid].append(
                {
                    "review_pmcid": rev["pmcid"],
                    "review_pmid": rev.get("pmid", ""),
                    "review_domain": rev.get("domain", "unknown"),
                    "review_pub_date": rev.get("pub_date", ""),
                    "rob_tool": rr.get("rob_tool", rev.get("rob_tool", "")),
                    "study_label": rr.get("study_label", ""),
                    "domains": rr.get("domains") or {},
                }
            )

    pmids = sorted(by_pmid.keys())
    pm_meta = _fetch_pubmed_metadata(pmids, out_dir / "pubmed_meta_cache.json")

    # Collect linked NCT IDs
    all_ncts = [n for p in pmids for n in (pm_meta.get(p, {}).get("nct_ids") or [])[:1]]
    ctgov_cache = _fetch_ctgov_protocols(all_ncts, out_dir / "ctgov_cache.json")

    cases: list[dict[str, Any]] = []
    multi_review_checks: list[dict[str, Any]] = []
    idx = 0

    for pmid in pmids:
        meta = pm_meta.get(pmid)
        if not meta or not meta.get("title"):
            continue
        if SAFETY_EXCLUDE_RE.search(f"{meta['title']} {meta.get('abstract', '')}"):
            continue

        entries = by_pmid[pmid]
        # Prefer the review entry with the most parsed a priori domains
        ranked = sorted(entries, key=lambda e: len(map_rob_to_apriori_domains(e["domains"])["apriori_domains"]), reverse=True)
        primary_e = ranked[0]
        mapped = map_rob_to_apriori_domains(primary_e["domains"])
        if not mapped["apriori_domains"]:
            continue

        if len(ranked) >= 2:
            m2 = map_rob_to_apriori_domains(ranked[1]["domains"])
            multi_review_checks.append(
                {
                    "pmid": pmid,
                    "review_1": primary_e["review_pmcid"],
                    "review_2": ranked[1]["review_pmcid"],
                    "apriori_1": mapped["apriori_domains"],
                    "apriori_2": m2["apriori_domains"],
                    "overall_1": mapped["overall_rob"],
                    "overall_2": m2["overall_rob"],
                }
            )

        nct_id = (meta.get("nct_ids") or [None])[0]
        proto = ctgov_cache.get(nct_id) if nct_id else None
        has_proto = bool(proto and not proto.get("not_found") and not proto.get("error"))

        idx += 1
        cases.append(
            {
                "case_id": f"ROB-{idx:03d}",
                "pmid": pmid,
                "domain": primary_e["review_domain"],
                "title": meta["title"],
                "abstract": meta.get("abstract", ""),
                "pub_date": meta.get("pub_date", ""),
                "pub_types": meta.get("pub_types") or [],
                "retracted": bool(meta.get("retracted")),
                "source_review": {
                    "pmcid": primary_e["review_pmcid"],
                    "pmid": primary_e["review_pmid"],
                    "pub_date": primary_e["review_pub_date"],
                    "rob_tool": primary_e["rob_tool"],
                    "study_label": primary_e["study_label"],
                    "n_independent_reviews": len(entries),
                },
                "human_rob_raw": primary_e["domains"],
                "expected": mapped,
                "nct_id": nct_id if has_proto else None,
                "has_ctgov_protocol": has_proto,
                "ctgov_protocol": proto if has_proto else None,
            }
        )

    by_domain = collections.Counter(c["domain"] for c in cases)
    n_ctgov = sum(1 for c in cases if c["has_ctgov_protocol"])
    doc = {
        "name": "rob-threats-benchmark",
        "version": "v1-2026-12-15",
        "n_cases": len(cases),
        "n_with_ctgov_protocol": n_ctgov,
        "n_multi_review_overlap": len(multi_review_checks),
        "by_domain": dict(sorted(by_domain.items())),
        "multi_review_checks": multi_review_checks,
        "cases": cases,
    }
    raw = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    (out_dir / "benchmark.json").write_text(raw, encoding="utf-8")
    return {
        "n_cases": len(cases),
        "n_with_ctgov_protocol": n_ctgov,
        "n_multi_review_overlap": len(multi_review_checks),
        "by_domain": dict(sorted(by_domain.items())),
        "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12],
    }


def evaluate_ctgov_baseline(bench: dict[str, Any]) -> dict[str, Any]:
    """Run deterministic `threats.checklist_v5` + `rules_v5.evaluate` on all CT.gov-matched trials."""
    orig_lookup = compounds.lookup
    compounds.lookup = lambda *a, **kw: None
    try:
        preds: dict[str, Any] = {}
        for c in bench["cases"]:
            if not c.get("has_ctgov_protocol"):
                continue
            card = _card_from_ctgov(c)
            ck = threats.checklist_v5(card, experiment_text=card.decisive_experiment.span or "")
            cv = ClaimVerification(id="c1", evidence=[], counterevidence=[])
            res = rules_v5.evaluate(card, [cv], experiment_text=card.decisive_experiment.span or "")
            mapped_risk = {k: STATUS_TO_RISK[v] for k, v in (ck.get("domains") or {}).items() if v in STATUS_TO_RISK}
            preds[c["case_id"]] = {
                "domains_status": ck.get("domains") or {},
                "domains_risk": mapped_risk,
                "worst_domain_risk": ck.get("worst_domain_risk"),
                "adequacy": res.adequacy,
            }
        return {"engine": "ctgov_fields+threats.checklist_v5", "n_evaluated": len(preds), "predictions": preds}
    finally:
        compounds.lookup = orig_lookup


def score_benchmark(bench: dict[str, Any], pred_doc: dict[str, Any]) -> dict[str, Any]:
    """Score predicted domain risks (`low`/`some_concerns`/`high`) against human RoB a priori ratings."""
    preds = pred_doc["predictions"]
    per_rob_dom: dict[str, dict[str, int]] = collections.defaultdict(
        lambda: {"n": 0, "exact": 0, "human_high": 0, "flagged_on_human_high": 0, "false_low_on_high": 0}
    )
    per_med_dom: dict[str, dict[str, int]] = collections.defaultdict(
        lambda: {"n_trials": 0, "design_worst_exact": 0, "flagged_on_human_high": 0, "human_high": 0}
    )

    n_eval = 0
    for c in bench["cases"]:
        cid = c["case_id"]
        if cid not in preds:
            continue
        n_eval += 1
        p = preds[cid]
        p_doms = p.get("domains_risk") or {}
        exp_ap = c["expected"]["apriori_domains"]
        med_d = c["domain"]
        per_med_dom[med_d]["n_trials"] += 1

        # Compare each overlapping a priori domain
        shared_pred_levels = []
        for dom_k, h_lvl in exp_ap.items():
            g_lvl = p_doms.get(dom_k)
            if g_lvl not in RISK_RANK:
                continue
            shared_pred_levels.append(g_lvl)
            st = per_rob_dom[dom_k]
            st["n"] += 1
            if g_lvl == h_lvl:
                st["exact"] += 1
            if h_lvl == "high":
                st["human_high"] += 1
                if g_lvl in ("some_concerns", "high"):
                    st["flagged_on_human_high"] += 1
                else:
                    st["false_low_on_high"] += 1

        h_worst = c["expected"]["design_worst_risk"]
        g_worst = worst_risk(shared_pred_levels) or p.get("worst_domain_risk")
        if h_worst in RISK_RANK and g_worst in RISK_RANK:
            if g_worst == h_worst:
                per_med_dom[med_d]["design_worst_exact"] += 1
            if h_worst == "high":
                per_med_dom[med_d]["human_high"] += 1
                if g_worst in ("some_concerns", "high"):
                    per_med_dom[med_d]["flagged_on_human_high"] += 1

    rob_summary = {}
    for k, st in sorted(per_rob_dom.items()):
        rob_summary[k] = {
            **st,
            "exact_rate": round(st["exact"] / max(st["n"], 1), 4),
            "high_risk_recall": round(st["flagged_on_human_high"] / max(st["human_high"], 1), 4) if st["human_high"] else None,
            "false_low_rate_on_high": round(st["false_low_on_high"] / max(st["human_high"], 1), 4) if st["human_high"] else None,
        }
    tot_n = sum(st["n"] for st in per_rob_dom.values())
    tot_exact = sum(st["exact"] for st in per_rob_dom.values())
    tot_hh = sum(st["human_high"] for st in per_rob_dom.values())
    tot_flag = sum(st["flagged_on_human_high"] for st in per_rob_dom.values())
    tot_fl = sum(st["false_low_on_high"] for st in per_rob_dom.values())

    return {
        "n_evaluated_trials": n_eval,
        "total_domain_comparisons": tot_n,
        "domain_exact_rate": round(tot_exact / max(tot_n, 1), 4),
        "human_high_total": tot_hh,
        "high_risk_flagged_rate": round(tot_flag / max(tot_hh, 1), 4) if tot_hh else None,
        "false_low_on_high_rate": round(tot_fl / max(tot_hh, 1), 4) if tot_hh else None,
        "by_rob_domain": rob_summary,
        "by_biomed_domain": dict(sorted(per_med_dom.items())),
    }


_NCT_RE = re.compile(r"\bNCT\d{8}\b", re.I)
_TITLE_STOP = frozenset({
    "the", "and", "for", "with", "from", "that", "this", "into", "over", "under", "randomized",
    "randomised", "controlled", "trial", "study", "clinical", "double", "blind", "placebo",
    "patients", "adults", "effect", "effects", "efficacy", "safety", "phase", "multicenter",
    "open", "label", "parallel", "group", "prospective", "comparing", "comparison", "versus",
})


def _fetch_pubmed_xml_ncts(pmids: list[str]) -> dict[str, str]:
    """Batch-fetch PubMed XML `<DataBankList>` + abstract text to extract exact `NCTxxxxxxxx` IDs."""
    import xml.etree.ElementTree as ET

    out: dict[str, str] = {}
    client = httpx.Client(timeout=30.0)
    try:
        for i in range(0, len(pmids), 120):
            batch = pmids[i : i + 120]
            try:
                r = client.get(
                    "https://eutils.ncbi.nlm.nih.gov/entrez/eutils/efetch.fcgi",
                    params={"db": "pubmed", "id": ",".join(batch), "retmode": "xml"},
                )
                r.raise_for_status()
                root = ET.fromstring(r.text)
            except Exception:  # noqa: BLE001
                continue
            for art in root.findall(".//PubmedArticle"):
                p_el = art.find(".//MedlineCitation/PMID")
                pmid = (p_el.text or "").strip() if p_el is not None else ""
                if not pmid:
                    continue
                found_nct = ""
                for acc in art.findall(".//DataBankList/DataBank/AccessionNumberList/AccessionNumber"):
                    txt = (acc.text or "").strip().upper()
                    if _NCT_RE.fullmatch(txt):
                        found_nct = txt
                        break
                if not found_nct:
                    all_txt = " ".join(
                        (el.text or "") for el in art.findall(".//AbstractText")
                    ) + " " + "".join(art.findtext(".//ArticleTitle") or "")
                    m = _NCT_RE.search(all_txt)
                    if m:
                        found_nct = m.group(0).upper()
                if found_nct:
                    out[pmid] = found_nct
            time.sleep(0.35)
    finally:
        client.close()
    return out


def _title_tokens(s: str) -> set[str]:
    return {
        w for w in re.findall(r"[a-z0-9]{3,}", (s or "").lower())
        if w not in _TITLE_STOP and not w.isdigit()
    }


def _match_ctgov_by_title(title: str, pub_year: int, client: httpx.Client) -> Optional[str]:
    """Conservative title-based CT.gov v2 lookup: requires >=4 shared content tokens AND >=0.55 Jaccard."""
    toks = _title_tokens(title)
    if len(toks) < 4:
        return None
    q_words = [w for w in re.findall(r"[A-Za-z0-9]{3,}", title) if w.lower() not in _TITLE_STOP][:7]
    if len(q_words) < 3:
        return None
    try:
        r = client.get(
            "https://clinicaltrials.gov/api/v2/studies",
            params={"query.titles": " ".join(q_words), "pageSize": 5, "format": "json"},
        )
        if r.status_code != 200:
            return None
        studies = r.json().get("studies") or []
    except Exception:  # noqa: BLE001
        return None

    best_nct: Optional[str] = None
    best_score = 0.0
    for st in studies:
        proto = st.get("protocolSection") or {}
        ident = proto.get("identificationModule") or {}
        st_mod = proto.get("statusModule") or {}
        nct = str(ident.get("nctId") or "").strip().upper()
        if not nct:
            continue
        sub_y = str(st_mod.get("studyFirstSubmitDate") or (st_mod.get("startDateStruct") or {}).get("date") or "")[:4]
        if pub_year and sub_y.isdigit() and int(sub_y) > pub_year + 1:
            continue
        for cand_t in (ident.get("briefTitle") or "", ident.get("officialTitle") or ""):
            ctoks = _title_tokens(cand_t)
            if not ctoks:
                continue
            inter = len(toks & ctoks)
            if inter < 4:
                continue
            jacc = inter / len(toks | ctoks)
            cov = inter / min(len(toks), len(ctoks))
            score = max(jacc, 0.85 * cov if inter >= 5 else jacc)
            if score >= 0.55 and score > best_score:
                best_score = score
                best_nct = nct
    return best_nct


def enrich_ctgov_links(bench_path: Path, *, max_title_lookups: int = 250) -> dict[str, Any]:
    """Deepen CT.gov pre-results protocol linkage on an existing `rob-threats-benchmark` JSON."""
    bench = json.loads(bench_path.read_text(encoding="utf-8"))
    cases = bench["cases"]
    unlinked = [c for c in cases if not c.get("has_ctgov_protocol") and c.get("pmid")]
    n_before = sum(1 for c in cases if c.get("has_ctgov_protocol"))

    # Pass 1: PubMed XML DataBankList + Abstract NCT extraction
    xml_ncts = _fetch_pubmed_xml_ncts([c["pmid"] for c in unlinked])
    matched_by_xml = 0
    for c in unlinked:
        nct = xml_ncts.get(c["pmid"])
        if nct:
            c["nct_id"] = nct
            c["nct_link_method"] = "pubmed_xml_databank"
            matched_by_xml += 1

    # Pass 2: Conservative CT.gov v2 title matching for post-2004 unlinked RCTs
    still_unlinked = [
        c for c in unlinked
        if not c.get("nct_id") and str(c.get("pub_date") or "")[:4].isdigit() and int(str(c.get("pub_date"))[:4]) >= 2005
    ][:max_title_lookups]
    matched_by_title = 0
    client = httpx.Client(timeout=15.0)
    try:
        for c in still_unlinked:
            py = int(str(c.get("pub_date"))[:4])
            nct = _match_ctgov_by_title(c.get("title", ""), py, client)
            if nct:
                c["nct_id"] = nct
                c["nct_link_method"] = "ctgov_title_match"
                matched_by_title += 1
            time.sleep(0.08)
    finally:
        client.close()

    # Fetch full pre-results CT.gov v2 protocols for all newly linked NCTs
    new_ncts = [c["nct_id"] for c in cases if c.get("nct_id") and not c.get("has_ctgov_protocol")]
    cache_path = bench_path.parent / "ctgov_protocol_cache.json"
    protos = _fetch_ctgov_protocols(new_ncts, cache_path)
    newly_attached = 0
    for c in cases:
        if not c.get("has_ctgov_protocol") and c.get("nct_id"):
            p = protos.get(c["nct_id"])
            if p and not p.get("not_found") and not p.get("error"):
                c["ctgov_protocol"] = p
                c["has_ctgov_protocol"] = True
                newly_attached += 1

    n_after = sum(1 for c in cases if c.get("has_ctgov_protocol"))
    method_counts = collections.Counter(
        c.get("nct_link_method", "original_review_or_abstract")
        for c in cases
        if c.get("has_ctgov_protocol")
    )
    bench["n_with_ctgov_protocol"] = n_after
    bench["ctgov_enrichment"] = {
        "n_initial": method_counts.get("original_review_or_abstract", 0),
        "n_after": n_after,
        "linked_by_method": dict(sorted(method_counts.items())),
    }
    raw_text = json.dumps(bench, indent=2, ensure_ascii=False) + "\n"
    bench_path.write_bytes(raw_text.encode("utf-8"))
    new_sha = hashlib.sha256(raw_text.encode("utf-8")).hexdigest()[:12]

    # Re-run deterministic CT.gov + threats.checklist_v5 baseline & score
    pred = evaluate_ctgov_baseline(bench)
    sc = score_benchmark(bench, pred)
    (bench_path.parent / "baseline_ctgov_v5.json").write_text(
        json.dumps(pred, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    (bench_path.parent / "score_ctgov_v5.json").write_text(
        json.dumps(sc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    return {
        "sha256": new_sha,
        "n_before": n_before,
        "n_after": n_after,
        "matched_by_pubmed_xml": matched_by_xml,
        "matched_by_ctgov_title": matched_by_title,
        "score": sc,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 7B human RoB methodological threats benchmark")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_b = sub.add_parser("build")
    p_b.add_argument("--reviews-dir", required=True)
    p_b.add_argument("--out-dir", required=True)
    p_e = sub.add_parser("evaluate")
    p_e.add_argument("benchmark")
    p_e.add_argument("--out", required=True)
    p_s = sub.add_parser("score")
    p_s.add_argument("benchmark")
    p_s.add_argument("predictions")
    p_s.add_argument("--out", default="")
    p_en = sub.add_parser("enrich-ctgov")
    p_en.add_argument("benchmark")
    p_en.add_argument("--max-title-lookups", type=int, default=250)
    args = ap.parse_args()

    if args.cmd == "build":
        info = build_benchmark(Path(args.reviews_dir), Path(args.out_dir))
        print(json.dumps(info, indent=2, ensure_ascii=False))
    elif args.cmd == "enrich-ctgov":
        info = enrich_ctgov_links(Path(args.benchmark), max_title_lookups=args.max_title_lookups)
        print(json.dumps(info, indent=2, ensure_ascii=False))
    elif args.cmd == "evaluate":
        b = json.loads(Path(args.benchmark).read_text(encoding="utf-8"))
        res = evaluate_ctgov_baseline(b)
        Path(args.out).write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Evaluated {res['n_evaluated']} CT.gov-linked trials -> {args.out}")
    else:
        b = json.loads(Path(args.benchmark).read_text(encoding="utf-8"))
        p = json.loads(Path(args.predictions).read_text(encoding="utf-8"))
        sc = score_benchmark(b, p)
        if args.out:
            Path(args.out).write_text(json.dumps(sc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(sc, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
