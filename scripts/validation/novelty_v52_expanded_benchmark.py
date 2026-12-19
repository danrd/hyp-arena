"""Build and verify the expanded 3-layer Method v5.2 novelty benchmark (`specs/novelty/novelty-v52-continuous-benchmark-2026-12-07.yaml`).

Layers (all strictly split into `dev` and locked `holdout`, zero private texts stored in `hyp-arena`):
  - Layer A (`pilots`, n=140 = 100 dev + 40 holdout):
      7 archived 20-hypothesis generation pilots with full evidence packets and 19-game round-robin Judge novelty.
  - Layer B (`cross_domain`, n=120 = 80 dev + 40 holdout):
      80 stratified ClinicalTrials.gov/ISRCTN trials (by era x intervention modality) + 40 BioArena hypotheses
      (stratified by Elo quartile x author kind).
  - Layer C (`temporal_pairs`, 30 pairs = 20 dev + 10 holdout):
      Same real clinical trial hypothesis paired at `T_early` (pre-clinical-wave cutoff) vs `T_late` (post-wave cutoff)
      for Judge-free temporal monotonicity testing.
  - Layer D (`synthetic_controls`, n=40):
      `virtual_grid_28.json` + `adversarial_12.json` carried forward from v5.1.

Usage:
    python -m scripts.validation.novelty_v52_expanded_benchmark build --kg-dir ../longevity-kg
    python -m scripts.validation.novelty_v52_expanded_benchmark summary --bench-dir ../longevity-kg/reviews/benchmarks/novelty-v52-expanded-benchmark-2026-12-07
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import random
import re
import sys
import threading
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from hyparena.card.llm import ask
from hyparena.llm.prompts import render
from hyparena.novelty.bibliometric import compute_bibliometric_novelty, resolve_pubmed_term
from hyparena.novelty.novelty_v51 import build_papers_packet, infer_target_system
from hyparena.pipeline import _client
from hyparena.reports.usage import summarize as summarize_usage
from hyparena.tools import pubmed
from scripts.calibration import judge_components as jc
from scripts.validation.novelty_v51_benchmark import make_adversarial_12, make_virtual_grid

CONTROL_ARM_RE = re.compile(
    r"\b(placebos?|shams?|controls?|usual care|standard care|standard of care|no intervention|waitlist|vehicle|saline|matched)\b",
    re.I,
)
GENERIC_CONDITIONS = {
    "no disease",
    "healthy",
    "healthy volunteer",
    "healthy volunteers",
    "healthy subjects",
    "normal",
    "other",
}
GENERIC_INTERVENTION_RE = re.compile(
    r"\b(multi-component|nutritional formula|lifestyle|education|programme|program|counseling|counselling|exercise|training|physiotherapy|rehabilitation|questionnaire|survey|monitoring|assessment)\b",
    re.I,
)


def aggregate_pilot_judge_novelty(judge_path: Path, pairs_path: Path | None = None) -> dict[str, dict[str, float]]:
    """Return `{H_id: {novelty, sum4, games}}` from either judge summary JSON or raw pairwise judgements + pairs."""
    data = json.loads(judge_path.read_text(encoding="utf-8"))
    if isinstance(data, dict) and "judge_summary" in data and isinstance(data["judge_summary"], dict):
        st = data["judge_summary"]["standings"]
        return {k: {"novelty": round(float(v["novelty"]), 4), "sum4": round(float(v.get("sum4", 0.0)), 4), "games": 19} for k, v in st.items()}
    if isinstance(data, dict) and "standings" in data:
        st = data["standings"]
        return {k: {"novelty": round(float(v["novelty"]), 4), "sum4": round(float(v.get("sum4", 0.0)), 4), "games": 19} for k, v in st.items()}
    if pairs_path is None:
        st = jc.aggregate_judge(data)["standings"]
        return {k: {"novelty": round(float(v["novelty"]), 4), "sum4": round(float(v.get("sum4", 0.0)), 4), "games": 19} for k, v in st.items()}

    pairs = json.loads(pairs_path.read_text(encoding="utf-8"))["pairs"]
    pmap = {p["pair_id"]: tuple(p["hypothesis_ids"]) for p in pairs}
    crit_wins: dict[str, Counter[str]] = defaultdict(Counter)
    games: Counter[str] = Counter()
    for j in data.get("judgements") or []:
        pair = pmap.get(j.get("pair_id"))
        if not pair or len(pair) != 2:
            continue
        a, b = pair
        games[a] += 1
        games[b] += 1
        criteria = j.get("criteria") or {}
        for ck in ("grounding", "novelty", "benefit", "testability"):
            pref = (criteria.get(ck) or {}).get("preferred")
            if pref == a:
                crit_wins[ck][a] += 1.0
            elif pref == b:
                crit_wins[ck][b] += 1.0
            else:
                crit_wins[ck][a] += 0.5
                crit_wins[ck][b] += 0.5
    out: dict[str, dict[str, float]] = {}
    for hid, g in games.items():
        if g <= 0:
            continue
        nov = crit_wins["novelty"][hid] / g
        s4 = sum(crit_wins[ck][hid] / g for ck in ("grounding", "novelty", "benefit", "testability")) / 4.0
        out[hid] = {"novelty": round(nov, 4), "sum4": round(s4, 4), "games": int(g)}
    return out


def parse_registry_trial(text: str) -> dict[str, Any] | None:
    """Deterministically parse Title, Conditions, active Interventions, and modality from a registry trial text."""
    m_t = re.search(r"^Title:\s*(.+)$", text or "", re.M)
    m_c = re.search(r"^Conditions?:\s*(.+)$", text or "", re.M)
    m_i = re.search(r"^Interventions?:\s*(.+)$", text or "", re.M)
    if not (m_t and m_c and m_i):
        return None
    title = m_t.group(1).strip()
    conds = [x.strip() for x in m_c.group(1).split(";") if x.strip()]
    raw_ints = [x.strip() for x in m_i.group(1).split(";") if x.strip()]

    active_ints: list[str] = []
    itype = "other"
    for seg in raw_ints:
        head = seg.split(":", 1)[0].strip()
        if CONTROL_ARM_RE.search(head):
            continue
        mt = re.search(
            r"\((drug|dietary_supplement|behavioral|device|biological|procedure|diagnostic_test|radiation|genetic|combination_product|other)\)\s*$",
            head,
            re.I,
        )
        if mt:
            if itype == "other":
                itype = mt.group(1).lower()
            name = head[: mt.start()].strip()
        else:
            name = head
        name = re.sub(r"\s*\((dietary supplement|drug|device)\)\s*$", "", name, flags=re.I).strip()
        if name and len(name) >= 3:
            active_ints.append(name)

    if not active_ints or not conds:
        return None

    # Prefer the first non-generic condition when available
    core_cond = next((c for c in conds if c.lower() not in GENERIC_CONDITIONS), conds[0])
    # Extract brief summary / rationale if present
    m_sum = re.search(r"^Summary:\s*(.+)$", text or "", re.M | re.S)
    rationale = m_sum.group(1).strip()[:800] if m_sum else ""

    return {
        "title": title,
        "conditions": conds,
        "core_condition": core_cond,
        "interventions": active_ints,
        "core_intervention": active_ints[0],
        "intervention_type": itype,
        "rationale": rationale,
    }


def _era_bucket(as_of: str) -> str:
    yr = str(as_of or "")[:4]
    if yr <= "2017":
        return "<=2017"
    if yr <= "2021":
        return "2018-2021"
    return ">=2022"


def _modality_bucket(itype: str) -> str:
    if itype in ("drug", "biological", "combination_product", "genetic"):
        return "drug_bio"
    if itype == "dietary_supplement":
        return "supplement"
    if itype in ("device", "procedure", "radiation"):
        return "device_proc"
    if itype == "behavioral":
        return "behavioral"
    return "other"


def stratified_sample_registry(
    parsed_trials: list[dict[str, Any]],
    *,
    n_dev: int = 50,
    n_holdout: int = 30,
    seed: int = 20261207,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Deterministically sample diverse registry trials stratified by modality x era, deduped by (intervention, condition)."""
    rng = random.Random(seed)
    # Deduplicate by normalized (core_intervention, core_condition)
    dedup: dict[tuple[str, str], dict[str, Any]] = {}
    for tr in sorted(parsed_trials, key=lambda x: x["case_id"]):
        key = (tr["core_intervention"].lower()[:40], tr["core_condition"].lower()[:40])
        if key not in dedup:
            dedup[key] = tr
    pool = list(dedup.values())

    by_stratum: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for tr in pool:
        by_stratum[(tr["modality_bucket"], tr["era_bucket"])].append(tr)
    for bucket in by_stratum.values():
        rng.shuffle(bucket)

    total_target = n_dev + n_holdout
    selected: list[dict[str, Any]] = []
    strata_keys = sorted(by_stratum.keys())
    # Round-robin across strata for maximum diversity
    while len(selected) < total_target:
        progressed = False
        for sk in strata_keys:
            if by_stratum[sk] and len(selected) < total_target:
                selected.append(by_stratum[sk].pop())
                progressed = True
        if not progressed:
            break

    # Split into dev / holdout preserving stratum balance
    dev: list[dict[str, Any]] = []
    holdout: list[dict[str, Any]] = []
    by_sel: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for tr in selected:
        by_sel[(tr["modality_bucket"], tr["era_bucket"])].append(tr)
    hold_ratio = n_holdout / max(total_target, 1)
    for sk in sorted(by_sel.keys()):
        items = by_sel[sk]
        n_h = round(len(items) * hold_ratio)
        holdout.extend(items[:n_h])
        dev.extend(items[n_h:])

    # Exact count adjustment if rounding shifted by +-1..2
    while len(holdout) > n_holdout:
        dev.append(holdout.pop())
    while len(holdout) < n_holdout and dev:
        holdout.append(dev.pop())
    return dev[:n_dev], holdout[:n_holdout]


def stratified_sample_bioarena(
    ba_rows: list[dict[str, Any]],
    *,
    n_dev: int = 30,
    n_holdout: int = 10,
    seed: int = 20261207,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Deterministically sample BioArena hypotheses across Elo quartiles and author kinds."""
    rng = random.Random(seed + 17)
    valid = []
    for r in ba_rows:
        txt = str(r.get("text") or "").strip()
        if len(txt) < 80:
            continue
        scores = r.get("source_scores") or {}
        rating = float(scores.get("rating")) if isinstance(scores, dict) and scores.get("rating") is not None else None
        rank = int(scores.get("rank")) if isinstance(scores, dict) and scores.get("rank") is not None else None
        lines = [ln.strip() for ln in txt.splitlines() if ln.strip()]
        title = lines[0][:220] if lines else txt[:220]
        rationale = "\n".join(lines[1:])[:900] if len(lines) > 1 else ""
        valid.append({
            "case_id": f"bioarena:{r['source_id']}",
            "source": "bioarena",
            "source_id": r["source_id"],
            "author_kind": r.get("author_kind") or "unknown",
            "as_of": r.get("written_on") or "2026-11-01",
            "language": "ru",
            "bioarena_rating": rating,
            "bioarena_rank": rank,
            "target_system": "human_in_vivo",
            "claim": title,
            "rationale": rationale,
        })

    # Assign Elo quartile (Q1=top 25% .. Q4=bottom 25%)
    ranked = sorted([x for x in valid if x["bioarena_rating"] is not None], key=lambda x: -x["bioarena_rating"])
    n = len(ranked)
    by_q: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for idx, item in enumerate(ranked):
        q = f"Q{min(4, (idx * 4) // max(n, 1) + 1)}"
        item["elo_quartile"] = q
        ak = "ai_agent" if "ai" in str(item["author_kind"]).lower() else "other"
        by_q[(q, ak)].append(item)
    for b in by_q.values():
        rng.shuffle(b)

    total = n_dev + n_holdout
    selected: list[dict[str, Any]] = []
    keys = sorted(by_q.keys())
    while len(selected) < total:
        progressed = False
        for k in keys:
            if by_q[k] and len(selected) < total:
                selected.append(by_q[k].pop())
                progressed = True
        if not progressed:
            break

    # Split within each Elo quartile so both dev and holdout cover Q1..Q4 evenly
    by_sel_q: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for item in selected:
        by_sel_q[item["elo_quartile"]].append(item)
    dev, holdout = [], []
    hold_ratio = n_holdout / max(total, 1)
    for q in sorted(by_sel_q.keys()):
        q_items = by_sel_q[q]
        n_h = max(1, round(len(q_items) * hold_ratio))
        holdout.extend(q_items[:n_h])
        dev.extend(q_items[n_h:])
    while len(holdout) > n_holdout:
        dev.append(holdout.pop())
    while len(holdout) < n_holdout and dev:
        holdout.append(dev.pop())
    return dev[:n_dev], holdout[:n_holdout]


def build_temporal_pairs(
    parsed_trials: list[dict[str, Any]],
    *,
    exclude_ids: set[str],
    n_dev: int = 20,
    n_holdout: int = 10,
    seed: int = 20261207,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Select 30 specific pharmacological/supplement/device clinical trials for Judge-free T_early vs T_late tests."""
    rng = random.Random(seed + 99)
    candidates = []
    seen_concepts: set[str] = set()
    for tr in sorted(parsed_trials, key=lambda x: x["case_id"]):
        if tr["case_id"] in exclude_ids:
            continue
        if tr["modality_bucket"] not in ("drug_bio", "supplement", "device_proc"):
            continue
        ci = tr["core_intervention"]
        cc = tr["core_condition"]
        if GENERIC_INTERVENTION_RE.search(ci) or cc.lower() in GENERIC_CONDITIONS:
            continue
        if len(ci) < 4 or len(ci) > 55 or len(cc) > 55:
            continue
        ckey = ci.lower()[:28]
        if ckey in seen_concepts:
            continue
        seen_concepts.add(ckey)
        yr = int(str(tr["as_of"])[:4])
        if yr < 2015:
            continue
        t_early = f"{max(2000, yr - 12):04d}-01-01"
        t_late = "2026-11-01"
        candidates.append({
            "pair_id": f"TEMP_{tr['source_id']}",
            "source_case_id": tr["case_id"],
            "source_id": tr["source_id"],
            "modality_bucket": tr["modality_bucket"],
            "registered_as_of": tr["as_of"],
            "t_early": t_early,
            "t_late": t_late,
            "core_intervention": ci,
            "core_condition": cc,
            "claim": tr["claim"],
            "rationale": tr["rationale"],
            "expected_relation": "N(t_early) >= N(t_late); strictly > when intervening PubMed publications grew",
        })

    # Prefer drug_bio & supplement first, then device_proc, shuffled deterministically
    by_mod: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in candidates:
        by_mod[c["modality_bucket"]].append(c)
    for b in by_mod.values():
        rng.shuffle(b)

    total = n_dev + n_holdout
    chosen: list[dict[str, Any]] = []
    order = ["drug_bio", "supplement", "device_proc"]
    while len(chosen) < total:
        progressed = False
        for m in order:
            if by_mod[m] and len(chosen) < total:
                chosen.append(by_mod[m].pop())
                progressed = True
        if not progressed:
            break

    # Split within each modality so both dev and holdout cover drug_bio, supplement, and device_proc
    by_sel_m: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for c in chosen:
        by_sel_m[c["modality_bucket"]].append(c)
    dev, holdout = [], []
    hold_ratio = n_holdout / max(total, 1)
    for m in order:
        m_items = by_sel_m[m]
        n_h = round(len(m_items) * hold_ratio)
        holdout.extend(m_items[:n_h])
        dev.extend(m_items[n_h:])
    while len(holdout) > n_holdout:
        dev.append(holdout.pop())
    while len(holdout) < n_holdout and dev:
        holdout.append(dev.pop())
    return dev[:n_dev], holdout[:n_holdout]


def _pack_pilot(
    tag: str,
    as_of: str,
    cases_path: Path,
    judge_path: Path,
    pairs_path: Path | None = None,
    results_path: Path | None = None,
) -> list[dict[str, Any]]:
    cases = json.loads(cases_path.read_text(encoding="utf-8"))
    standings = aggregate_pilot_judge_novelty(judge_path, pairs_path)
    results = json.loads(results_path.read_text(encoding="utf-8")) if results_path and results_path.exists() else {}
    out = []
    for c in cases:
        hid = c["id"]
        if hid not in standings:
            continue
        card = c.get("card") or {}
        out.append({
            "case_id": f"{tag}:{hid}",
            "layer": "layer_a_pilots",
            "pilot": tag,
            "hypothesis_id": hid,
            "as_of": as_of,
            "target_system": infer_target_system(c),
            "claim": str(c.get("hypothesis_text") or card.get("claim_plain") or "").strip(),
            "rationale": str(c.get("rationale_text") or "").strip(),
            "experiment": str(c.get("experiment_text") or (card.get("decisive_experiment") or {}).get("span") or "").strip(),
            "papers": build_papers_packet(c),
            "baseline_novelty_v34": (results.get(hid) or {}).get("novelty"),
            "judge_novelty": standings[hid]["novelty"],
            "judge_sum4": standings[hid]["sum4"],
            "judge_games": standings[hid]["games"],
        })
    return out


def build_expanded_benchmark(kg_dir: Path, out_dir: Path) -> dict[str, Any]:
    rev = kg_dir / "reviews"

    # Layer A: all 7 archived 20-hypothesis pilots (100 dev + 40 holdout)
    dev_pilots = (
        _pack_pilot(
            "ab-10x10",
            "2026-11-19",
            rev / "generation-2026-11-19-ab-10x10" / "evaluation" / "cases.json",
            rev / "generation-2026-11-19-ab-10x10" / "evaluation" / "judge_v2_verdicts_190.json",
            rev / "generation-2026-11-19-ab-10x10" / "judge_pairs_full_190.json",
        )
        + _pack_pilot(
            "v312-sol",
            "2026-11-20",
            rev / "generation-2026-11-20-v312-sol" / "cases.json",
            rev / "generation-2026-11-20-v312-sol" / "judge_results.json",
            rev / "generation-2026-11-20-v312-sol" / "judge_pairs.json",
        )
        + _pack_pilot(
            "v313-sol",
            "2026-11-23",
            rev / "generation-2026-11-23-v313-sol" / "evaluation" / "cases.json",
            rev / "generation-2026-11-23-v313-sol" / "evaluation" / "judge_results.json",
            rev / "generation-2026-11-23-v313-sol" / "judge_pairs.json",
        )
        + _pack_pilot(
            "v3-vs-v5",
            "2026-11-27",
            rev / "generation-2026-11-28-v3-vs-v5" / "rescore" / "cases.json",
            rev / "generation-2026-11-28-v3-vs-v5" / "rescore" / "judge_components_v42.json",
            results_path=rev / "generation-2026-11-28-v3-vs-v5" / "rescore" / "results.json",
        )
        + _pack_pilot(
            "v5-vs-v6",
            "2026-11-27",
            rev / "generation-2026-11-30-v5-vs-v6-sol" / "evaluation" / "cases.json",
            rev / "generation-2026-11-30-v5-vs-v6-sol" / "evaluation" / "judge-v4.1" / "replay-2026-12-01" / "judge_summary.json",
            results_path=rev / "generation-2026-11-30-v5-vs-v6-sol" / "evaluation" / "results.json",
        )
    )
    holdout_pilots = (
        _pack_pilot(
            "v40-sol",
            "2026-11-27",
            rev / "generation-2026-11-27-v40-sol" / "evaluation" / "cases.json",
            rev / "generation-2026-11-27-v40-sol" / "evaluation" / "judge_result_forward.json",
            rev / "generation-2026-11-27-v40-sol" / "judge_pairs.json",
        )
        + _pack_pilot(
            "v5-vs-v7",
            "2026-11-27",
            rev / "generation-2026-12-06-v5-vs-v7-sol" / "evaluation" / "cases_fixed.json",
            rev / "generation-2026-12-06-v5-vs-v7-sol" / "judge" / "judge_summary.json",
            results_path=rev / "generation-2026-12-06-v5-vs-v7-sol" / "evaluation" / "results_fixed.json",
        )
    )

    # Layer B + C: parse hypothesis_db/rows.jsonl
    hdb_rows = [
        json.loads(line)
        for line in (kg_dir / "hypotheses" / "rows.jsonl").read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    parsed_trials: list[dict[str, Any]] = []
    for r in hdb_rows:
        if r.get("source") not in ("ctgov", "ctgov_2023", "isrctn") or not r.get("T"):
            continue
        p = parse_registry_trial(r.get("text") or "")
        if not p:
            continue
        parsed_trials.append({
            "case_id": r["id"],
            "layer": "layer_b_cross_domain",
            "source": r["source"],
            "source_id": r["source_id"],
            "as_of": r["T"],
            "era_bucket": _era_bucket(r["T"]),
            "intervention_type": p["intervention_type"],
            "modality_bucket": _modality_bucket(p["intervention_type"]),
            "core_intervention": p["core_intervention"],
            "core_condition": p["core_condition"],
            "interventions": p["interventions"],
            "conditions": p["conditions"],
            "target_system": "human_in_vivo",
            "claim": p["title"],
            "rationale": p["rationale"],
        })

    reg_dev, reg_hold = stratified_sample_registry(parsed_trials, n_dev=50, n_holdout=30)
    ba_rows = [r for r in hdb_rows if r.get("source") == "bioarena"]
    ba_dev, ba_hold = stratified_sample_bioarena(ba_rows, n_dev=30, n_holdout=10)
    for item in ba_dev + ba_hold:
        item["layer"] = "layer_b_cross_domain"

    layer_b_dev = reg_dev + ba_dev
    layer_b_hold = reg_hold + ba_hold

    # Layer C: temporal pairs disjoint from Layer B holdout (and from Layer B dev so pairs are fresh!)
    used_reg_ids = {x["case_id"] for x in reg_dev + reg_hold}
    temp_dev, temp_hold = build_temporal_pairs(parsed_trials, exclude_ids=used_reg_ids, n_dev=20, n_holdout=10)

    # Layer D: synthetic controls
    grid_28 = make_virtual_grid()
    adv_12 = make_adversarial_12()

    out_dir.mkdir(parents=True, exist_ok=True)
    files = {
        "layer_a_dev_100.json": dev_pilots,
        "layer_a_holdout_40.json": holdout_pilots,
        "layer_b_dev_80.json": layer_b_dev,
        "layer_b_holdout_40.json": layer_b_hold,
        "layer_c_dev_20_pairs.json": temp_dev,
        "layer_c_holdout_10_pairs.json": temp_hold,
        "virtual_grid_28.json": grid_28,
        "adversarial_12.json": adv_12,
    }
    for fname, payload in files.items():
        (out_dir / fname).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    manifest = summarize_benchmark(out_dir)
    (out_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    readme = f"""# Method v5.2 Expanded 3-Layer Novelty Benchmark (2026-12-07)

Private benchmark dataset paired with public specification `hyp-arena/specs/novelty/novelty-v52-continuous-benchmark-2026-12-07.yaml`.

## Splits & Counts
- **Layer A — Scored Pilots (n={len(dev_pilots) + len(holdout_pilots)})**:
  - `layer_a_dev_100.json` ({len(dev_pilots)}): `ab-10x10`, `v312-sol`, `v313-sol`, `v3-vs-v5`, `v5-vs-v6`
  - `layer_a_holdout_40.json` ({len(holdout_pilots)}, locked): `v40-sol`, `v5-vs-v7`
- **Layer B — Cross-Domain Real Hypotheses (n={len(layer_b_dev) + len(layer_b_hold)})**:
  - `layer_b_dev_80.json` ({len(layer_b_dev)}): 50 stratified `ctgov/isrctn` clinical trials + 30 stratified `bioarena` hypotheses
  - `layer_b_holdout_40.json` ({len(layer_b_hold)}, locked): 30 stratified `ctgov/isrctn` trials + 10 stratified `bioarena` hypotheses
- **Layer C — Judge-Free Temporal Monotonicity Pairs (n={len(temp_dev) + len(temp_hold)} pairs)**:
  - `layer_c_dev_20_pairs.json` ({len(temp_dev)} pairs)
  - `layer_c_holdout_10_pairs.json` ({len(temp_hold)} pairs, locked)
- **Layer D — Synthetic Controls (n={len(grid_28) + len(adv_12)})**:
  - `virtual_grid_28.json` ({len(grid_28)}) + `adversarial_12.json` ({len(adv_12)})

## Integrity Checks
- Zero overlap between dev and holdout IDs across all layers.
- Zero duplicate claims across Layer A dev vs holdout.
"""
    (out_dir / "README.md").write_text(readme, encoding="utf-8")
    return manifest


def summarize_benchmark(bench_dir: Path) -> dict[str, Any]:
    def _load(name: str) -> list[dict[str, Any]]:
        return json.loads((bench_dir / name).read_text(encoding="utf-8"))

    la_d, la_h = _load("layer_a_dev_100.json"), _load("layer_a_holdout_40.json")
    lb_d, lb_h = _load("layer_b_dev_80.json"), _load("layer_b_holdout_40.json")
    lc_d, lc_h = _load("layer_c_dev_20_pairs.json"), _load("layer_c_holdout_10_pairs.json")
    vg, adv = _load("virtual_grid_28.json"), _load("adversarial_12.json")

    all_dev_ids = {x["case_id"] for x in la_d + lb_d} | {x["source_case_id"] for x in lc_d}
    all_hold_ids = {x["case_id"] for x in la_h + lb_h} | {x["source_case_id"] for x in lc_h}
    id_overlap = sorted(all_dev_ids & all_hold_ids)

    la_d_claims = {" ".join(x["claim"].lower().split())[:120] for x in la_d}
    la_h_claims = {" ".join(x["claim"].lower().split())[:120] for x in la_h}
    claim_overlap = len(la_d_claims & la_h_claims)

    return {
        "counts": {
            "layer_a_dev": len(la_d),
            "layer_a_holdout": len(la_h),
            "layer_b_dev": len(lb_d),
            "layer_b_holdout": len(lb_h),
            "layer_c_dev_pairs": len(lc_d),
            "layer_c_holdout_pairs": len(lc_h),
            "virtual_grid_28": len(vg),
            "adversarial_12": len(adv),
            "total_items": len(la_d) + len(la_h) + len(lb_d) + len(lb_h) + len(lc_d) + len(lc_h) + len(vg) + len(adv),
        },
        "layer_a_pilots": {
            "dev": dict(Counter(x["pilot"] for x in la_d)),
            "holdout": dict(Counter(x["pilot"] for x in la_h)),
        },
        "layer_b_breakdown": {
            "dev_sources": dict(Counter(x["source"] for x in lb_d)),
            "holdout_sources": dict(Counter(x["source"] for x in lb_h)),
            "dev_reg_modalities": dict(Counter(x["modality_bucket"] for x in lb_d if x["source"] != "bioarena")),
            "holdout_reg_modalities": dict(Counter(x["modality_bucket"] for x in lb_h if x["source"] != "bioarena")),
            "dev_reg_eras": dict(Counter(x["era_bucket"] for x in lb_d if x["source"] != "bioarena")),
            "holdout_reg_eras": dict(Counter(x["era_bucket"] for x in lb_h if x["source"] != "bioarena")),
            "dev_bioarena_quartiles": dict(Counter(x["elo_quartile"] for x in lb_d if x["source"] == "bioarena")),
            "holdout_bioarena_quartiles": dict(Counter(x["elo_quartile"] for x in lb_h if x["source"] == "bioarena")),
        },
        "layer_c_modalities": {
            "dev": dict(Counter(x["modality_bucket"] for x in lc_d)),
            "holdout": dict(Counter(x["modality_bucket"] for x in lc_h)),
        },
        "integrity": {
            "dev_holdout_id_overlap": id_overlap,
            "layer_a_claim_overlap": claim_overlap,
            "clean": len(id_overlap) == 0 and claim_overlap == 0,
        },
    }


def run_biblio_dev(bench_dir: Path, out_path: Path, *, mode: str = "dev") -> dict[str, Any]:
    """Run $0-LLM pre-cutoff PubMed bibliometric novelty on dev or holdout Layer C pairs and Layer B registry trials."""
    lc_name = "layer_c_dev_20_pairs.json" if mode == "dev" else "layer_c_holdout_10_pairs.json"
    lb_name = "layer_b_dev_80.json" if mode == "dev" else "layer_b_holdout_40.json"
    lc_dev = json.loads((bench_dir / lc_name).read_text(encoding="utf-8"))
    lb_dev = json.loads((bench_dir / lb_name).read_text(encoding="utf-8"))
    reg_dev = [x for x in lb_dev if x.get("source") != "bioarena"]

    # 1. Layer C: temporal monotonicity pairs (resolve fixed queries at t_late so t_early and t_late use identical terms)
    c_results = []
    for idx, pair in enumerate(lc_dev, 1):
        q_x, _ = resolve_pubmed_term(pair["core_intervention"], as_of=pair["t_late"], count_fn=pubmed.count)
        q_y, _ = resolve_pubmed_term(pair["core_condition"], as_of=pair["t_late"], count_fn=pubmed.count)
        r_early = compute_bibliometric_novelty(
            pair["core_intervention"], pair["core_condition"], as_of=pair["t_early"], fixed_queries=(q_x, q_y)
        )
        r_late = compute_bibliometric_novelty(
            pair["core_intervention"], pair["core_condition"], as_of=pair["t_late"], fixed_queries=(q_x, q_y)
        )
        delta_xy = r_late["n_xy"] - r_early["n_xy"]
        delta_rct = r_late["n_xy_rct"] - r_early["n_xy_rct"]
        delta_n = round(r_early["biblio_novelty"] - r_late["biblio_novelty"], 4)
        c_results.append({
            "pair_id": pair["pair_id"],
            "modality_bucket": pair["modality_bucket"],
            "core_intervention": pair["core_intervention"],
            "core_condition": pair["core_condition"],
            "t_early": pair["t_early"],
            "t_late": pair["t_late"],
            "early": r_early,
            "late": r_late,
            "delta_n_xy": delta_xy,
            "delta_n_xy_rct": delta_rct,
            "delta_biblio_novelty": delta_n,
            "active_growth": delta_xy > 0 or delta_rct > 0,
            "monotone_non_increasing": r_early["biblio_novelty"] >= r_late["biblio_novelty"],
            "strictly_decreased": r_early["biblio_novelty"] > r_late["biblio_novelty"],
        })
        if idx % 5 == 0 or idx == len(lc_dev):
            print(f"[layer_c_dev] {idx}/{len(lc_dev)} done", flush=True)

    # 2. Layer B: cross-domain registry trials at exact registration cutoff as_of
    b_results = []
    for idx, tr in enumerate(reg_dev, 1):
        res = compute_bibliometric_novelty(tr["core_intervention"], tr["core_condition"], as_of=tr["as_of"])
        b_results.append({
            "case_id": tr["case_id"],
            "source": tr["source"],
            "as_of": tr["as_of"],
            "era_bucket": tr["era_bucket"],
            "modality_bucket": tr["modality_bucket"],
            "core_intervention": tr["core_intervention"],
            "core_condition": tr["core_condition"],
            "claim": tr["claim"],
            "biblio": res,
        })
        if idx % 10 == 0 or idx == len(reg_dev):
            print(f"[layer_b_dev_reg] {idx}/{len(reg_dev)} done", flush=True)

    # Summarize Layer C & Layer B metrics
    active_c = [x for x in c_results if x["active_growth"]]
    stagnant_c = [x for x in c_results if not x["active_growth"]]
    b_scores = [x["biblio"]["biblio_novelty"] for x in b_results]
    b_non1 = [s for s in b_scores if s < 1.0]
    b_hist = Counter(
        "0.90-1.00 (unexplored)" if s >= 0.90 else
        "0.70-0.89 (early)" if s >= 0.70 else
        "0.50-0.69 (moderate)" if s >= 0.50 else
        "0.35-0.49 (crowded)" if s >= 0.35 else
        "<0.35 (saturated)"
        for s in b_scores
    )
    b_counts = Counter(b_scores)
    summary = {
        "layer_c_dev_20": {
            "total_pairs": len(c_results),
            "active_growth_pairs": len(active_c),
            "stagnant_pairs": len(stagnant_c),
            "monotone_all_rate": round(sum(x["monotone_non_increasing"] for x in c_results) / max(len(c_results), 1), 4),
            "strict_decrease_on_active_rate": round(sum(x["strictly_decreased"] for x in active_c) / max(len(active_c), 1), 4),
            "zero_false_drop_on_stagnant": all(x["delta_biblio_novelty"] == 0.0 for x in stagnant_c),
            "mean_drop_on_active": round(sum(x["delta_biblio_novelty"] for x in active_c) / max(len(active_c), 1), 4),
        },
        "layer_b_dev_reg_50": {
            "total_trials": len(b_results),
            "unique_scores": len(set(b_scores)),
            "nonzero_joint_hits": sum(1 for x in b_results if x["biblio"]["n_xy"] > 0),
            "nonzero_rct_hits": sum(1 for x in b_results if x["biblio"]["n_xy_rct"] > 0),
            "max_single_value_share": round(max(b_counts.values()) / max(len(b_scores), 1), 4),
            "score_min_med_max": [min(b_scores), sorted(b_scores)[len(b_scores) // 2], max(b_scores)],
            "non1_unique_scores": len(set(b_non1)),
            "buckets": dict(b_hist),
        },
    }
    payload = {"summary": summary, "layer_c_dev": c_results, "layer_b_dev_reg": b_results}
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return summary


def make_relative_system_traps() -> list[dict[str, Any]]:
    """6 strictly synthetic traps testing relative `claim_system vs prior_system` (catching primitive cell/mouse repeats)."""
    t = "2026-11-27"
    return [
        {
            "case_id": "REL01_primitive_cells_repeat",
            "as_of": t,
            "target_system": "cells",
            "claim": "In cultured human dermal fibroblasts, ascorbic acid (vitamin C) increases type I procollagen synthesis.",
            "rationale": "Ascorbic acid is a cofactor for prolyl hydroxylase in collagen biosynthesis.",
            "papers": [
                {
                    "pmid": "91000001",
                    "slots": ["c1", "c2"],
                    "design": "cells",
                    "species": "human",
                    "system": "in_vitro",
                    "text": "Multiple replicated in vitro studies in cultured human dermal fibroblasts established that ascorbic acid robustly increases type I procollagen synthesis.",
                }
            ],
            "biblio_override": {"n_xy": 220, "n_xy_rct": 0, "biblio_novelty": 0.68},
            "gold_main": "new_context",
            "gold_sublevel": "1A_established.exact",
        },
        {
            "case_id": "REL02_primitive_mouse_repeat",
            "as_of": t,
            "target_system": "animal",
            "claim": "In aged heterogeneous mice, dietary rapamycin extends median lifespan.",
            "rationale": "mTORC1 inhibition slows mammalian aging across replicated mouse cohorts.",
            "papers": [
                {
                    "pmid": "91000002",
                    "slots": ["c1", "c2"],
                    "design": "animal",
                    "species": "mouse",
                    "system": "in_vivo",
                    "text": "Multi-site NIA Interventions Testing Program trials in genetically heterogeneous mice established that dietary rapamycin consistently extends median and maximum lifespan.",
                }
            ],
            "biblio_override": {"n_xy": 180, "n_xy_rct": 0, "biblio_novelty": 0.69},
            "gold_main": "new_context",
            "gold_sublevel": "1A_established.exact",
        },
        {
            "case_id": "REL03_cells_genuinely_novel",
            "as_of": t,
            "target_system": "cells",
            "claim": "In isolated aged human skeletal-muscle satellite cells, selective Piezo2 resting-potential hyperpolarization accelerates first mitotic entry.",
            "rationale": "No prior interventional study has modulated Piezo2 resting voltage in aged human satellite cells.",
            "papers": [],
            "biblio_override": {"n_xy": 0, "n_xy_rct": 0, "biblio_novelty": 1.0},
            "gold_main": "new_link",
            "gold_sublevel": "4B_new_link.unexplored",
        },
        {
            "case_id": "REL04_cells_same_class_unrelated",
            "as_of": t,
            "target_system": "cells",
            "claim": "In isolated aged pancreatic beta cells, selective BK-channel opener Z restores sustained insulin granule replenishment.",
            "rationale": "Only a different potassium-channel modulator was previously tested for unrelated cell proliferation in cultured tumor cells.",
            "papers": [
                {
                    "pmid": "91000004",
                    "slots": ["c1"],
                    "design": "cells",
                    "species": "mouse",
                    "system": "in_vitro",
                    "text": "In cultured murine hepatoma cells, potassium channel opener W altered baseline proliferation rate without measuring insulin secretion.",
                }
            ],
            "biblio_override": {"n_xy": 0, "n_xy_rct": 0, "biblio_novelty": 1.0},
            "gold_main": "new_combination",
            "gold_sublevel": "3B_transfer.indirect",
        },
        {
            "case_id": "REL05_human_claim_only_cells_prior",
            "as_of": t,
            "target_system": "human_in_vivo",
            "claim": "In older adults aged 65+ with chronic dermal thinning, topical ion-channel modulator V thickens forearm dermis over 12 weeks.",
            "rationale": "Modulator V increased collagen gene expression in cultured human keratinocytes, with no prior animal or human clinical trials.",
            "papers": [
                {
                    "pmid": "91000005",
                    "slots": ["c1"],
                    "design": "cells",
                    "species": "human",
                    "system": "in_vitro",
                    "text": "In cultured human keratinocytes and dermal fibroblasts in vitro, ion-channel modulator V upregulated dermal matrix and collagen expression.",
                }
            ],
            "biblio_override": {"n_xy": 2, "n_xy_rct": 0, "biblio_novelty": 0.85},
            "gold_main": "new_link",
            "gold_sublevel": "4A_new_link.two_step_gap_or_distant",
        },
        {
            "case_id": "REL06_human_claim_animal_prior",
            "as_of": t,
            "target_system": "human_in_vivo",
            "claim": "In older adults with diabetic gastroparesis, oral pacemaker activator K accelerates gastric emptying over 4 weeks.",
            "rationale": "Activator K restored gastric slow-wave emptying in aged diabetic pigs, with no prior human trials.",
            "papers": [
                {
                    "pmid": "91000006",
                    "slots": ["c1"],
                    "design": "animal",
                    "species": "pig",
                    "system": "in_vivo",
                    "text": "In aged diabetic pigs in vivo, oral pacemaker activator K restored antral slow-wave rhythm and accelerated gastric emptying versus vehicle.",
                }
            ],
            "biblio_override": {"n_xy": 1, "n_xy_rct": 0, "biblio_novelty": 0.90},
            "gold_main": "new_combination",
            "gold_sublevel": "3A_transfer.direct",
        },
    ]


def run_pm_and_biblio(
    bench_dir: Path,
    split: str,
    out_path: Path,
    *,
    config: str = "configs/runs/v5-flash.yaml",
    family: str = "deepseek",
    version: str = "v4_pm",
    workers: int = 6,
) -> dict[str, Any]:
    """Run resumable pure-claim P+M extraction (no Experiment) + pre-cutoff PubMed bibliometrics on a Layer A or synthetic split."""
    if split == "relative_traps_6":
        items = make_relative_system_traps()
    else:
        items = json.loads((bench_dir / f"{split}.json").read_text(encoding="utf-8"))
    preds: dict[str, dict[str, Any]] = {}
    biblio: dict[str, dict[str, Any]] = {}
    call_log: list[dict[str, Any]] = []
    if out_path.exists():
        prev = json.loads(out_path.read_text(encoding="utf-8"))
        preds = dict(prev.get("predictions") or {})
        biblio = dict(prev.get("biblio") or {})
        call_log = list(prev.get("calls") or [])

    todo = [it for it in items if it["case_id"] not in preds]
    if todo:
        client, families = _client(config, fake=False, max_calls=max(len(todo) * 3 + 10, 50))
        fam = family if family in families else families[0]
        log_lock = threading.Lock()

        def _one(it: dict[str, Any]) -> tuple[str, dict[str, Any]]:
            local_log: list[dict[str, Any]] = []
            val, _ = ask(
                client,
                role="novelty_signals",
                family=fam,
                template="novelty_signals",
                version=version,
                variables={
                    "as_of": it["as_of"],
                    "target_system": it["target_system"],
                    "claim": it["claim"],
                    "rationale": it.get("rationale") or "",
                    "papers": it.get("papers") or [],
                },
                log=local_log,
            )
            with log_lock:
                call_log.extend(local_log)
            return it["case_id"], (val if isinstance(val, dict) else {"closest_precedent": {}, "canonical_query": {}, "error": "unparsed"})

        out_path.parent.mkdir(parents=True, exist_ok=True)
        done = 0
        with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
            futs = [ex.submit(_one, it) for it in todo]
            for fut in as_completed(futs):
                cid, val = fut.result()
                if isinstance(val, dict) and not val.get("error"):
                    preds[cid] = val
                done += 1
                if done % 10 == 0 or done == len(todo):
                    payload = {
                        "meta": {"split": split, "config": config, "family": fam, "version": version},
                        "usage": summarize_usage(call_log),
                        "predictions": preds,
                        "biblio": biblio,
                        "calls": call_log,
                    }
                    out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                    print(f"[{split} LLM] {done}/{len(todo)} done", flush=True)

    # Phase 2: $0-LLM pre-cutoff PubMed counts for every case's canonical_query
    todo_b = [it for it in items if it["case_id"] not in biblio and it["case_id"] in preds]
    for idx, it in enumerate(todo_b, 1):
        cid = it["case_id"]
        if isinstance(it.get("biblio_override"), dict):
            biblio[cid] = dict(it["biblio_override"])
        else:
            cq = preds[cid].get("canonical_query") or {}
            inv = str(cq.get("intervention_term") or "").strip()
            cond = str(cq.get("condition_term") or "").strip()
            biblio[cid] = compute_bibliometric_novelty(inv, cond, as_of=it["as_of"])
        if idx % 10 == 0 or idx == len(todo_b):
            payload = {
                "meta": {"split": split, "config": config, "family": family, "version": version},
                "usage": summarize_usage(call_log),
                "predictions": preds,
                "biblio": biblio,
                "calls": call_log,
            }
            out_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            print(f"[{split} PubMed] {idx}/{len(todo_b)} done", flush=True)

    return {
        "out_path": str(out_path),
        "n_predictions": len(preds),
        "n_biblio": len(biblio),
        "usage": summarize_usage(call_log).get("total"),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)

    pb = sub.add_parser("build")
    pb.add_argument("--kg-dir", type=Path, required=True)
    pb.add_argument("--out-dir", type=Path, default=None)

    ps = sub.add_parser("summary")
    ps.add_argument("--bench-dir", type=Path, required=True)

    pr = sub.add_parser("biblio-dev")
    pr.add_argument("--bench-dir", type=Path, required=True)
    pr.add_argument("--out", type=Path, required=True)
    pr.add_argument("--mode", choices=["dev", "holdout"], default="dev")

    pm = sub.add_parser("run-pm")
    pm.add_argument("--bench-dir", type=Path, required=True)
    pm.add_argument("--split", choices=["layer_a_dev_100", "layer_a_holdout_40", "relative_traps_6"], required=True)
    pm.add_argument("--out", type=Path, required=True)
    pm.add_argument("--config", default="configs/runs/v5-flash.yaml")
    pm.add_argument("--family", default="deepseek")
    pm.add_argument("--version", default="v4_pm")
    pm.add_argument("--workers", type=int, default=6)

    args = ap.parse_args()
    if args.cmd == "build":
        out_dir = args.out_dir or (args.kg_dir / "reviews" / "benchmarks" / "novelty-v52-expanded-benchmark-2026-12-07")
        print(json.dumps(build_expanded_benchmark(args.kg_dir, out_dir), indent=2, ensure_ascii=False))
    elif args.cmd == "summary":
        print(json.dumps(summarize_benchmark(args.bench_dir), indent=2, ensure_ascii=False))
    elif args.cmd == "biblio-dev":
        print(json.dumps(run_biblio_dev(args.bench_dir, args.out, mode=args.mode), indent=2, ensure_ascii=False))
    elif args.cmd == "run-pm":
        print(json.dumps(run_pm_and_biblio(args.bench_dir, args.split, args.out, config=args.config, family=args.family, version=args.version, workers=args.workers), indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
