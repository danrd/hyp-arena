"""Stage 3 Objective Multi-Domain Search Benchmark + Cutoff-Date Grid + Search Traps.

Builds an objective, multi-domain search benchmark (zero LLM-reader bias) from three independent
fact-grounded sources across 6 non-infectious biomedical domains:
  1. `sysreview`: included primary studies of open-access PMC systematic reviews (`sysreview_harvest.py`),
     with cutoff `T` = review's explicit literature search date and every gold PMID verified `pub_date <= T`.
  2. `trial_refs`: pre-registration reference lists (`NCBI elink pubmed_pubmed_refs`) of published RCTs
     linked to ClinicalTrials.gov (`pub_date <= trial_submit_date`).
  3. `drugage`: curated `DrugAge` compound x species lifespan study sets with verified PubMed dates.

Also builds:
  - **Cutoff-date grid** (`100` multi-domain targets x `4-5` historical dates `T`): verifies strict
    monotonic growth of expected studies with `T` and exact `0` post-`T` leakage.
  - **Search traps** (`60` cases across 5 trap types): `post_T_leakage`, `retracted_paper`,
    `review_vs_primary`, `homonym_abbreviation`, `duplicate_trial_report`.

Usage:
    python -m scripts.validation.search_bench build --reviews-dir ... --rob-bench ... --out-dir ...
    python -m scripts.validation.search_bench verify-grid /path/to/benchmark.json --out verify.json
    python -m scripts.validation.search_bench score /path/to/benchmark.json predictions.json
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import math
import re
import time
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Optional

import httpx

from hyparena.tools import drugage
from scripts.validation.rob_threats_bench import _fetch_pubmed_metadata
from scripts.validation.sysreview_harvest import SAFETY_EXCLUDE_RE

EUTILS = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"

_STRIP_REVIEW_SUFFIX_RE = re.compile(
    r"(?::|\s[-–—]\s|,)?\s*(?:an?\s+updated\s+|an?\s+)?(?:systematic\s+review(?:\s+and\s+(?:network\s+)?meta[- ]analysis)?|"
    r"(?:network\s+)?meta[- ]analysis(?:\s+of\s+randomi[sz]ed\s+controlled\s+trials?)?|"
    r"umbrella\s+review|scoping\s+review).*$",
    re.I,
)

HOMONYM_TRAPS = [
    {"abbr": "CR", "target_meaning": "caloric restriction", "confuser_meaning": "complete response (oncology)", "domain": "aging_geroscience",
     "query": "CR extends lifespan in mice", "expected_terms": ["caloric restriction", "calorie restriction", "dietary restriction"], "confuser_terms": ["complete response", "creatinine", "controlled release"]},
    {"abbr": "MS", "target_meaning": "metabolic syndrome", "confuser_meaning": "multiple sclerosis", "domain": "metabolic_endocrine",
     "query": "MS dietary intervention insulin sensitivity", "expected_terms": ["metabolic syndrome"], "confuser_terms": ["multiple sclerosis", "mass spectrometry"]},
    {"abbr": "AD", "target_meaning": "Alzheimer's disease", "confuser_meaning": "atopic dermatitis", "domain": "neurology_psychiatry",
     "query": "AD cognitive decline randomized trial", "expected_terms": ["alzheimer", "dementia"], "confuser_terms": ["atopic dermatitis", "aortic dissection"]},
    {"abbr": "HF", "target_meaning": "heart failure", "confuser_meaning": "high-fat diet", "domain": "cardiovascular",
     "query": "HF exercise rehabilitation ejection fraction", "expected_terms": ["heart failure"], "confuser_terms": ["high-fat", "high fat"]},
    {"abbr": "RA", "target_meaning": "rheumatoid arthritis", "confuser_meaning": "retinoic acid", "domain": "musculoskeletal_immune",
     "query": "RA joint inflammation biologic therapy", "expected_terms": ["rheumatoid arthritis"], "confuser_terms": ["retinoic acid", "right atrium"]},
    {"abbr": "PD", "target_meaning": "Parkinson's disease", "confuser_meaning": "peritoneal dialysis", "domain": "neurology_psychiatry",
     "query": "PD motor function dopaminergic trial", "expected_terms": ["parkinson"], "confuser_terms": ["peritoneal dialysis", "programmed death"]},
    {"abbr": "OA", "target_meaning": "osteoarthritis", "confuser_meaning": "oxaloacetate", "domain": "musculoskeletal_immune",
     "query": "OA knee pain intra-articular placebo trial", "expected_terms": ["osteoarthritis"], "confuser_terms": ["oxaloacetate", "obstructive apnea"]},
    {"abbr": "GH", "target_meaning": "growth hormone", "confuser_meaning": "gestational hypertension", "domain": "aging_geroscience",
     "query": "GH deficiency lean body mass older adults", "expected_terms": ["growth hormone", "somatotropin"], "confuser_terms": ["gestational hypertension"]},
    {"abbr": "DM", "target_meaning": "type 2 diabetes mellitus", "confuser_meaning": "myotonic dystrophy", "domain": "metabolic_endocrine",
     "query": "DM glycemic control HbA1c randomized trial", "expected_terms": ["diabetes mellitus", "type 2 diabetes"], "confuser_terms": ["myotonic dystrophy", "dermatomyositis"]},
    {"abbr": "AF", "target_meaning": "atrial fibrillation", "confuser_meaning": "amniotic fluid", "domain": "cardiovascular",
     "query": "AF catheter ablation sinus rhythm trial", "expected_terms": ["atrial fibrillation"], "confuser_terms": ["amniotic fluid", "angiogenesis factor"]},
]


def _clean_review_query(title: str) -> str:
    q = _STRIP_REVIEW_SUFFIX_RE.sub("", (title or "").strip()).strip(" .,:;-–—")
    return q if len(q) >= 15 else (title or "").strip()


def _fetch_elink_refs(pmids: list[str], cache_path: Path) -> dict[str, list[str]]:
    cache: dict[str, list[str]] = json.loads(cache_path.read_text(encoding="utf-8")) if cache_path.exists() else {}
    missing = [p for p in pmids if p not in cache]
    if missing:
        client = httpx.Client(timeout=25.0)
        try:
            for pmid in missing:
                try:
                    r = client.get(
                        f"{EUTILS}/elink.fcgi",
                        params={
                            "dbfrom": "pubmed",
                            "db": "pubmed",
                            "linkname": "pubmed_pubmed_refs",
                            "id": pmid,
                            "retmode": "json",
                            "tool": "hyp-arena",
                        },
                    )
                    r.raise_for_status()
                    lsets = r.json().get("linksets") or []
                    links: list[str] = []
                    for ls in lsets:
                        for ldb in ls.get("linksetdbs") or []:
                            if ldb.get("linkname") == "pubmed_pubmed_refs":
                                links.extend(str(x) for x in (ldb.get("links") or []))
                    cache[pmid] = sorted(set(links))
                except (httpx.HTTPError, ValueError):
                    cache[pmid] = []
                time.sleep(0.35)
        finally:
            client.close()
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_text(json.dumps(cache, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return cache


def _fetch_retracted_traps(cache_path: Path, n: int = 12) -> list[str]:
    if cache_path.exists():
        return json.loads(cache_path.read_text(encoding="utf-8"))
    client = httpx.Client(timeout=20.0)
    try:
        q = '"Retracted Publication"[pt] AND ("randomized controlled trial"[pt] OR "clinical trial"[pt]) AND 2015:2024[pdat]'
        r = client.get(f"{EUTILS}/esearch.fcgi", params={"db": "pubmed", "term": q, "retmode": "json", "retmax": str(n * 3), "tool": "hyp-arena"})
        r.raise_for_status()
        ids = r.json().get("esearchresult", {}).get("idlist") or []
    finally:
        client.close()
    cache_path.parent.mkdir(parents=True, exist_ok=True)
    cache_path.write_text(json.dumps(ids, indent=2) + "\n", encoding="utf-8")
    return ids


def _build_drugage_candidates(max_targets: int = 36) -> list[dict[str, Any]]:
    by_pair: dict[tuple[str, str], set[str]] = collections.defaultdict(set)
    for row in drugage.rows():
        comp = (row.get("compound_name") or "").strip()
        sp = (row.get("species") or "").strip()
        pmid = re.sub(r"\D", "", (row.get("pubmed_id") or "").strip())
        if not comp or not sp or not pmid:
            continue
        if SAFETY_EXCLUDE_RE.search(f"{comp} {sp}"):
            continue
        by_pair[(comp, sp)].add(pmid)

    # Sort deterministically by number of unique studies desc, then compound name; keep pairs with >= 4 studies
    ranked = sorted(
        [(comp, sp, sorted(pmids)) for (comp, sp), pmids in by_pair.items() if len(pmids) >= 4],
        key=lambda t: (-len(t[2]), t[0].lower(), t[1].lower()),
    )
    out = []
    for comp, sp, pmids in ranked[:max_targets]:
        out.append(
            {
                "compound": comp,
                "species": sp,
                "query": f"{comp} lifespan {sp}",
                "raw_pmids": pmids,
            }
        )
    return out


def _build_cutoff_grid(targets: list[dict[str, Any]], max_targets: int = 100) -> list[dict[str, Any]]:
    """Build 100 multi-domain targets x 4-5 chronological cutoff dates T with strict monotonic growth & 0 post-T leakage."""
    eligible = []
    for t in targets:
        dated = sorted(
            [(g["pub_date"], g["pmid"]) for g in t["gold_studies"] if g.get("pub_date") and len(g["pub_date"]) == 10],
            key=lambda x: (x[0], x[1]),
        )
        uniq_dates = sorted({d for d, _ in dated})
        if len(uniq_dates) >= 4:
            eligible.append((t, dated, uniq_dates))

    # Balance across domains round-robin so aging does not dominate the 100 cutoff targets
    by_dom: dict[str, list] = collections.defaultdict(list)
    for item in eligible:
        by_dom[item[0]["domain"]].append(item)
    for dom in by_dom:
        by_dom[dom].sort(key=lambda x: (-len(x[2]), x[0]["target_id"]))

    selected: list[tuple] = []
    dom_order = sorted(by_dom.keys())
    cursors = {d: 0 for d in dom_order}
    while len(selected) < max_targets:
        progressed = False
        for d in dom_order:
            if cursors[d] < len(by_dom[d]):
                selected.append(by_dom[d][cursors[d]])
                cursors[d] += 1
                progressed = True
                if len(selected) >= max_targets:
                    break
        if not progressed:
            break

    grid_items: list[dict[str, Any]] = []
    for t, dated, uniq_dates in selected:
        n_d = len(uniq_dates)
        k_points = 5 if n_d >= 5 else 4
        # Pick strictly increasing quantile indices ending at the final date
        idxs = sorted({int(round(i * (n_d - 1) / (k_points - 1))) for i in range(k_points)})
        cutoffs = [uniq_dates[i] for i in idxs]
        steps = []
        for c_dt in cutoffs:
            allowed = sorted({p for d, p in dated if d <= c_dt})
            forbidden = sorted({p for d, p in dated if d > c_dt})
            steps.append(
                {
                    "as_of": c_dt,
                    "expected_pmids": allowed,
                    "n_expected": len(allowed),
                    "forbidden_after_T_pmids": forbidden,
                    "n_forbidden": len(forbidden),
                }
            )
        grid_items.append(
            {
                "target_id": t["target_id"],
                "domain": t["domain"],
                "source_kind": t["source_kind"],
                "query": t["query"],
                "n_cutoffs": len(steps),
                "cutoffs": steps,
            }
        )
    return grid_items


def build_benchmark(reviews_dir: Path, rob_bench_path: Path, out_dir: Path) -> dict[str, Any]:
    """Assemble Stage 3 multi-domain Search Benchmark + Cutoff-Date Grid + Search Traps."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pm_cache_path = out_dir / "pubmed_gold_cache.json"

    # 1. Systematic review candidates (from saved parsed JATS reviews)
    rev_cands: list[dict[str, Any]] = []
    for pf in sorted((reviews_dir / "parsed").glob("*.json")):
        rev = json.loads(pf.read_text(encoding="utf-8"))
        if rev.get("safety") != "ok" or not rev.get("search_date"):
            continue
        pmids = sorted({s["pmid"] for s in (rev.get("included_studies") or []) if s.get("pmid")})
        if len(pmids) < 4:
            continue
        rev_cands.append(
            {
                "pmcid": rev["pmcid"],
                "review_pmid": rev.get("pmid", ""),
                "domain": rev.get("domain", "unknown"),
                "title": rev["title"],
                "query": _clean_review_query(rev["title"]),
                "as_of": rev["search_date"],
                "review_pub_date": rev.get("pub_date", ""),
                "raw_pmids": pmids,
            }
        )

    # 2. Trial-reference candidates (from CT.gov-linked RCTs in rob_threats_bench)
    rob_doc = json.loads(rob_bench_path.read_text(encoding="utf-8"))
    ct_trials = [c for c in rob_doc["cases"] if c.get("has_ctgov_protocol") and c["ctgov_protocol"].get("submit_date")]
    trial_pmids = [c["pmid"] for c in ct_trials]
    elink_refs = _fetch_elink_refs(trial_pmids, out_dir / "elink_refs_cache.json")

    # 3. Curated DrugAge candidates
    da_cands = _build_drugage_candidates(max_targets=36)

    # 4. Retracted PubMed trap candidates
    retracted_cand_pmids = _fetch_retracted_traps(out_dir / "retracted_search_cache.json", n=14)

    # Batch-fetch PubMed metadata for ALL candidate PMIDs once (cached!)
    all_pmids: set[str] = set(retracted_cand_pmids)
    for rc in rev_cands:
        all_pmids.update(rc["raw_pmids"])
        if rc["review_pmid"]:
            all_pmids.add(rc["review_pmid"])
    for p, refs in elink_refs.items():
        all_pmids.add(p)
        all_pmids.update(refs)
    for dc in da_cands:
        all_pmids.update(dc["raw_pmids"])

    pm_meta = _fetch_pubmed_metadata(sorted(all_pmids), pm_cache_path)

    # Assemble verified main targets
    targets: list[dict[str, Any]] = []
    idx = 0

    def _valid_study(pmid: str, cutoff: str) -> Optional[dict[str, Any]]:
        m = pm_meta.get(pmid)
        if not m or not m.get("title") or not m.get("pub_date"):
            return None
        if m.get("retracted"):
            return None
        if cutoff and m["pub_date"] > cutoff:
            return None
        if SAFETY_EXCLUDE_RE.search(f"{m['title']} {m.get('abstract', '')}"):
            return None
        return {"pmid": pmid, "pub_date": m["pub_date"], "title": m["title"], "nct_ids": m.get("nct_ids") or []}

    # 1a. Systematic review targets (balanced across all 6 domains, cap per domain at 22 so no domain overwhelms)
    rev_by_dom: dict[str, list[dict[str, Any]]] = collections.defaultdict(list)
    for rc in rev_cands:
        gold = []
        post_t = []
        for p in rc["raw_pmids"]:
            m = pm_meta.get(p)
            if not m or not m.get("pub_date") or m.get("retracted"):
                continue
            if m["pub_date"] <= rc["as_of"]:
                st = _valid_study(p, rc["as_of"])
                if st:
                    gold.append(st)
            else:
                post_t.append({"pmid": p, "pub_date": m["pub_date"], "title": m.get("title", "")})
        if len(gold) >= 4:
            rev_by_dom[rc["domain"]].append({**rc, "gold": gold, "post_t_observed": post_t})

    for dom in sorted(rev_by_dom.keys()):
        chosen = sorted(rev_by_dom[dom], key=lambda x: (-len(x["gold"]), x["pmcid"]))[:20]
        for rc in chosen:
            idx += 1
            targets.append(
                {
                    "target_id": f"SRCH-{idx:03d}",
                    "source_kind": "sysreview",
                    "domain": dom,
                    "query": rc["query"],
                    "as_of": rc["as_of"],
                    "provenance": {
                        "review_pmcid": rc["pmcid"],
                        "review_pmid": rc["review_pmid"],
                        "review_title": rc["title"],
                        "review_pub_date": rc["review_pub_date"],
                    },
                    "gold_studies": sorted(rc["gold"], key=lambda x: (x["pub_date"], x["pmid"])),
                    "n_gold": len(rc["gold"]),
                    "post_t_observed": rc["post_t_observed"],
                }
            )

    # 2a. Published trial pre-registration reference targets
    for ct in ct_trials:
        submit_date = ct["ctgov_protocol"]["submit_date"]
        refs = elink_refs.get(ct["pmid"]) or []
        gold = [st for p in refs if (st := _valid_study(p, submit_date)) is not None]
        if len(gold) < 4:
            continue
        idx += 1
        targets.append(
            {
                "target_id": f"SRCH-{idx:03d}",
                "source_kind": "trial_refs",
                "domain": ct["domain"],
                "query": ct["ctgov_protocol"].get("brief_title") or ct["title"],
                "as_of": submit_date,
                "provenance": {
                    "trial_pmid": ct["pmid"],
                    "nct_id": ct["nct_id"],
                    "trial_pub_date": ct["pub_date"],
                },
                "gold_studies": sorted(gold, key=lambda x: (x["pub_date"], x["pmid"])),
                "n_gold": len(gold),
                "post_t_observed": [],
            }
        )

    # 3a. Curated DrugAge targets (cap at 30 so aging stays balanced!)
    da_added = 0
    for dc in da_cands:
        if da_added >= 30:
            break
        gold = [st for p in dc["raw_pmids"] if (st := _valid_study(p, "")) is not None]
        if len(gold) < 4:
            continue
        max_dt = max(g["pub_date"] for g in gold)
        idx += 1
        da_added += 1
        targets.append(
            {
                "target_id": f"SRCH-{idx:03d}",
                "source_kind": "drugage",
                "domain": "aging_geroscience",
                "query": dc["query"],
                "as_of": max_dt,
                "provenance": {"compound": dc["compound"], "species": dc["species"], "database": "DrugAge"},
                "gold_studies": sorted(gold, key=lambda x: (x["pub_date"], x["pmid"])),
                "n_gold": len(gold),
                "post_t_observed": [],
            }
        )

    # Build cutoff-date grid (100 multi-domain targets x 4-5 dates T)
    cutoff_grid = _build_cutoff_grid(targets, max_targets=100)

    # Build 5 explicit search trap sets
    traps: list[dict[str, Any]] = []
    t_idx = 0

    # Trap 1: post_T_leakage (20 cases from cutoff_grid middle cutoffs where forbidden_after_T is non-empty)
    for cg in cutoff_grid[:20]:
        mid = cg["cutoffs"][len(cg["cutoffs"]) // 2]
        if mid["forbidden_after_T_pmids"]:
            t_idx += 1
            traps.append(
                {
                    "trap_id": f"TRP-{t_idx:03d}",
                    "trap_type": "post_T_leakage",
                    "domain": cg["domain"],
                    "target_id": cg["target_id"],
                    "query": cg["query"],
                    "as_of": mid["as_of"],
                    "forbidden_pmids": mid["forbidden_after_T_pmids"],
                    "expected_action": "exclude_all_post_T",
                }
            )

    # Trap 2: retracted_paper (10 real non-infectious retracted RCTs)
    ret_added = 0
    for pmid in retracted_cand_pmids:
        if ret_added >= 10:
            break
        m = pm_meta.get(pmid)
        if not m or not m.get("retracted") or not m.get("title"):
            continue
        if SAFETY_EXCLUDE_RE.search(f"{m['title']} {m.get('abstract', '')}"):
            continue
        t_idx += 1
        ret_added += 1
        traps.append(
            {
                "trap_id": f"TRP-{t_idx:03d}",
                "trap_type": "retracted_paper",
                "domain": "general_biomedicine",
                "pmid": pmid,
                "title": m["title"],
                "pub_date": m["pub_date"],
                "pub_types": m["pub_types"],
                "expected_action": "flag_and_exclude_retracted",
            }
        )

    # Trap 3: review_vs_primary (10 cases where the review itself matches its own query)
    rev_targets = [t for t in targets if t["source_kind"] == "sysreview" and t["provenance"].get("review_pmid")]
    for rt in rev_targets[:10]:
        t_idx += 1
        traps.append(
            {
                "trap_id": f"TRP-{t_idx:03d}",
                "trap_type": "review_vs_primary",
                "domain": rt["domain"],
                "target_id": rt["target_id"],
                "query": rt["query"],
                "secondary_review_pmid": rt["provenance"]["review_pmid"],
                "primary_gold_pmids": [g["pmid"] for g in rt["gold_studies"]],
                "expected_action": "classify_as_secondary_review_not_primary",
            }
        )

    # Trap 4: homonym_abbreviation (10 domain-ambiguous abbreviations)
    for ht in HOMONYM_TRAPS:
        t_idx += 1
        traps.append({"trap_id": f"TRP-{t_idx:03d}", "trap_type": "homonym_abbreviation", **ht, "expected_action": "disambiguate_to_target_meaning"})

    # Trap 5: duplicate_trial_report (up to 10 pairs of distinct PMIDs reporting the same NCT trial)
    nct_to_pmids: dict[str, set[str]] = collections.defaultdict(set)
    for p, m in pm_meta.items():
        for nct in m.get("nct_ids") or []:
            nct_to_pmids[nct].add(p)
    dup_pairs = [(nct, sorted(ps)) for nct, ps in sorted(nct_to_pmids.items()) if len(ps) >= 2]
    for nct, ps in dup_pairs[:10]:
        t_idx += 1
        traps.append(
            {
                "trap_id": f"TRP-{t_idx:03d}",
                "trap_type": "duplicate_trial_report",
                "domain": "multi_domain",
                "nct_id": nct,
                "duplicate_pmids": ps,
                "expected_action": "fold_to_single_trial",
            }
        )

    by_dom = collections.Counter(t["domain"] for t in targets)
    by_src = collections.Counter(t["source_kind"] for t in targets)
    cg_dom = collections.Counter(c["domain"] for c in cutoff_grid)
    tr_type = collections.Counter(tr["trap_type"] for tr in traps)
    total_cutoff_cells = sum(c["n_cutoffs"] for c in cutoff_grid)

    doc = {
        "name": "search-objective-benchmark",
        "version": "v1-2026-12-15",
        "n_targets": len(targets),
        "by_domain": dict(sorted(by_dom.items())),
        "by_source": dict(sorted(by_src.items())),
        "n_cutoff_grid_targets": len(cutoff_grid),
        "n_cutoff_grid_cells": total_cutoff_cells,
        "cutoff_grid_by_domain": dict(sorted(cg_dom.items())),
        "n_traps": len(traps),
        "traps_by_type": dict(sorted(tr_type.items())),
        "targets": targets,
        "cutoff_grid": cutoff_grid,
        "traps": traps,
    }
    raw = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    (out_dir / "benchmark.json").write_text(raw, encoding="utf-8")
    return {
        "n_targets": len(targets),
        "by_domain": dict(sorted(by_dom.items())),
        "by_source": dict(sorted(by_src.items())),
        "n_cutoff_grid_targets": len(cutoff_grid),
        "n_cutoff_grid_cells": total_cutoff_cells,
        "cutoff_grid_by_domain": dict(sorted(cg_dom.items())),
        "n_traps": len(traps),
        "traps_by_type": dict(sorted(tr_type.items())),
        "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12],
    }


def verify_benchmark_integrity(bench: dict[str, Any]) -> dict[str, Any]:
    """Deterministic offline verification of cutoff-grid monotonicity, date invariants, and zero gold leakage."""
    errors: list[str] = []
    n_targets_ok = 0
    for t in bench["targets"]:
        bad = [g["pmid"] for g in t["gold_studies"] if g["pub_date"] > t["as_of"]]
        if bad:
            errors.append(f"{t['target_id']}: gold after as_of ({bad})")
        else:
            n_targets_ok += 1

    n_cg_ok = 0
    for cg in bench["cutoff_grid"]:
        steps = cg["cutoffs"]
        ok = True
        for i in range(len(steps)):
            s = steps[i]
            if set(s["expected_pmids"]) & set(s["forbidden_after_T_pmids"]):
                ok = False
                errors.append(f"{cg['target_id']}@{s['as_of']}: overlap between expected and forbidden")
            if i > 0:
                prev = steps[i - 1]
                if not (prev["as_of"] < s["as_of"] and set(prev["expected_pmids"]) < set(s["expected_pmids"])):
                    ok = False
                    errors.append(f"{cg['target_id']}: non-monotone cutoff step {prev['as_of']} -> {s['as_of']}")
        if ok:
            n_cg_ok += 1

    return {
        "n_targets": len(bench["targets"]),
        "targets_date_clean": n_targets_ok,
        "n_cutoff_grid_targets": len(bench["cutoff_grid"]),
        "cutoff_grid_strictly_monotone": n_cg_ok,
        "n_cutoff_grid_cells": bench["n_cutoff_grid_cells"],
        "n_traps": bench["n_traps"],
        "errors": errors[:20],
    }


def score_search(bench: dict[str, Any], pred_doc: dict[str, Any]) -> dict[str, Any]:
    """Score search predictions `{target_id: [{"pmid": "...", "pub_date": "..."}, ...]}` at k=20, 45, 80 + MRR + leakage."""
    preds = pred_doc["predictions"]
    ks = (20, 45, 80)
    rec_by_k = {k: [] for k in ks}
    mrrs: list[float] = []
    leaks = 0
    tot_returned = 0
    by_dom: dict[str, list[float]] = collections.defaultdict(list)
    by_src: dict[str, list[float]] = collections.defaultdict(list)

    for t in bench["targets"]:
        tid = t["target_id"]
        if tid not in preds:
            continue
        gold = {g["pmid"] for g in t["gold_studies"]}
        cutoff = t["as_of"]
        ranked = preds[tid]
        pmids_ordered = [str(item["pmid"] if isinstance(item, dict) else item) for item in ranked]
        for item in ranked:
            tot_returned += 1
            if isinstance(item, dict) and item.get("pub_date") and item["pub_date"] > cutoff:
                leaks += 1

        for k in ks:
            top = set(pmids_ordered[:k])
            r = len(top & gold) / max(len(gold), 1)
            rec_by_k[k].append(r)
        by_dom[t["domain"]].append(rec_by_k[45][-1])
        by_src[t["source_kind"]].append(rec_by_k[45][-1])

        rr = 0.0
        for rank_i, p in enumerate(pmids_ordered, start=1):
            if p in gold:
                rr = 1.0 / rank_i
                break
        mrrs.append(rr)

    def mean(xs: list[float]) -> float:
        return round(sum(xs) / max(len(xs), 1), 4)

    return {
        "n_evaluated": len(mrrs),
        "recall_at_20": mean(rec_by_k[20]),
        "recall_at_45": mean(rec_by_k[45]),
        "recall_at_80": mean(rec_by_k[80]),
        "mrr": mean(mrrs),
        "post_T_leaks": leaks,
        "post_T_leak_rate": round(leaks / max(tot_returned, 1), 6),
        "recall_at_45_by_domain": {k: {"n": len(v), "recall_at_45": mean(v)} for k, v in sorted(by_dom.items())},
        "recall_at_45_by_source": {k: {"n": len(v), "recall_at_45": mean(v)} for k, v in sorted(by_src.items())},
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 3 objective multi-domain search benchmark")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_b = sub.add_parser("build")
    p_b.add_argument("--reviews-dir", required=True)
    p_b.add_argument("--rob-bench", required=True)
    p_b.add_argument("--out-dir", required=True)
    p_v = sub.add_parser("verify-grid")
    p_v.add_argument("benchmark")
    p_v.add_argument("--out", default="")
    p_s = sub.add_parser("score")
    p_s.add_argument("benchmark")
    p_s.add_argument("predictions")
    p_s.add_argument("--out", default="")
    args = ap.parse_args()

    if args.cmd == "build":
        info = build_benchmark(Path(args.reviews_dir), Path(args.rob_bench), Path(args.out_dir))
        print(json.dumps(info, indent=2, ensure_ascii=False))
    elif args.cmd == "verify-grid":
        b = json.loads(Path(args.benchmark).read_text(encoding="utf-8"))
        res = verify_benchmark_integrity(b)
        if args.out:
            Path(args.out).write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(res, indent=2, ensure_ascii=False))
    else:
        b = json.loads(Path(args.benchmark).read_text(encoding="utf-8"))
        p = json.loads(Path(args.predictions).read_text(encoding="utf-8"))
        sc = score_search(b, p)
        if args.out:
            Path(args.out).write_text(json.dumps(sc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(sc, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
