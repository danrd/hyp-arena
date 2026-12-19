"""Resumable runner for evaluating production `verifier.verify_claim` (e.g., v23 on Flash)
against the longevity-kg stratified reading benchmark (`dev_200.json` / `holdout_200.json`).

Tests `verify_claim` in pure isolation:
  - `pubmed.fetch` returns only the exact benchmark `(title, abstract)` for each case (zero PubMed network)
  - `verifier.curated` is disabled (zero DrugAge shortcut)
  - Supports `--dry` (prints call count & cost estimate), `--limit N`, `--workers W`, and incremental
    checkpointing to `--out` so partial runs resume seamlessly without re-paying completed cases.
"""
from __future__ import annotations

import argparse
import json
import sys
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from hyparena.card.models import Claim, HypothesisCard
from hyparena.pipeline import _client
from hyparena.reading import verifier
from hyparena.reports.usage import summarize as summarize_usage
from scripts.validation.kg_reading_eval import score_predictions


def _override_card_and_claim(case: dict) -> tuple[HypothesisCard, Claim]:
    """A case may fix its whole claim (rewritten benchmark cases): {"subject", "relation", "object", "qualifiers"}."""
    o = case["claim_override"]
    quals = {k: str(v) for k, v in (o.get("qualifiers") or {}).items()}
    sp, sex = quals.get("species", ""), quals.get("sex", "unknown")
    meas = quals.get("measure", "")
    card = HypothesisCard(
        id=case["case_id"],
        hypothesis_type="interventional",
        claim_plain=case["claim_text"],
        pico={
            "population": {"species": sp, "sex": sex, "label": quals.get("population") or sp,
                           **({"age_at_start": quals["age_at_start"]} if quals.get("age_at_start") else {})},
            "intervention": [{"type": "other", "label": o["subject"]}],
            "outcome": {"metric": meas, "label": meas},
        },
        claims=[Claim(id="c1", subject=o["subject"], relation=o["relation"], object=o["object"],
                      qualifiers=quals, link="outcome")],
    )
    return card, card.claims[0]


def _case_to_card_and_claim(case: dict) -> tuple[HypothesisCard, Claim]:
    if case.get("claim_override"):
        return _override_card_and_claim(case)
    g = case["gold_observation"]
    claim_text = case["claim_text"]
    iv = g["intervention"]
    mtype = case.get("mutation_type") or "none"

    # Derive the claim's stated species, sex, direction, and outcome directly from case metadata
    sp = g["species"]
    sex = g.get("sex") or "unknown"
    ep = g.get("endpoint") or "lifespan"
    meas = g.get("measure") or ep
    d = g.get("direction") or "increase"
    if d == "no_effect":
        # Claims are always stated positively (claim_text says "increases ..."), for originals and mutations alike;
        # before 2026-12-13 a mutated null case kept "no_effect" and got shortens_lifespan_in / suppresses here.
        d = "increase"

    if mtype == "species_flip":
        sp = "mice" if g.get("species_bucket") == "human" else "humans"
    elif mtype == "sex_flip":
        sex = "female" if sex == "male" else "male"
    elif mtype == "direction_flip":
        d = "decrease" if d == "increase" else "increase"
    elif mtype == "endpoint_flip":
        meas = "cognitive memory decline" if ep == "lifespan" else "maximum lifespan"
        ep = "healthspan" if ep == "lifespan" else "lifespan"

    if ep == "lifespan":
        rel = "extends_lifespan_in" if d == "increase" else "shortens_lifespan_in"
    elif ep == "healthspan":
        rel = "improves_healthspan_in" if d == "increase" else "suppresses"
    else:
        rel = "promotes" if d == "increase" else "suppresses"

    quals = {"species": sp, "measure": meas}
    if sex in ("male", "female"):
        quals["sex"] = sex
    if d == "decrease" and rel == "suppresses":
        quals["direction"] = "decrease"

    card = HypothesisCard(
        id=case["case_id"],
        hypothesis_type="interventional",
        claim_plain=claim_text,
        pico={
            "population": {"species": sp, "sex": sex, "label": sp},
            "intervention": [{"type": "other", "label": iv}],
            "outcome": {"metric": meas, "label": meas},
        },
        claims=[
            Claim(
                id="c1",
                subject=iv,
                relation=rel,
                object=sp if rel in ("extends_lifespan_in", "shortens_lifespan_in", "improves_healthspan_in") else meas,
                qualifiers=quals,
                link="outcome",
            )
        ],
    )
    return card, card.claims[0]


def _extract_prediction(case_id: str, cv) -> dict:
    """Map production `ClaimVerification` into a single prediction row for `kg_reading_eval`."""
    # Priority: direct evidence/counterevidence first, then no_stance, else irrelevant
    chosen = None
    bucket = "none"
    if cv.evidence:
        chosen, bucket = cv.evidence[0], "evidence"
    elif cv.counterevidence:
        chosen, bucket = cv.counterevidence[0], "counterevidence"
    elif cv.no_stance:
        chosen, bucket = cv.no_stance[0], "no_stance"

    if chosen is None:
        return {
            "case_id": case_id,
            "relation_to_claim": "irrelevant",
            "bucket": bucket,
            "quote": "",
            "worst_domain_risk": None,
            "n_risk_domains": 0,
            "qualifiers_match": {},
            "notes": cv.notes,
        }

    rel = getattr(chosen, "relation_to_claim", None)
    if not rel:
        rel = "direct_support" if bucket == "evidence" else ("direct_contradiction" if bucket == "counterevidence" else "related")
    return {
        "case_id": case_id,
        "relation_to_claim": str(rel),
        "bucket": bucket,
        "quote": str(getattr(chosen, "quote", "") or ""),
        "worst_domain_risk": getattr(chosen, "worst_domain_risk", None),
        "n_risk_domains": len(getattr(chosen, "risk_domains", None) or []),
        "risk_domains": getattr(chosen, "risk_domains", None) or [],
        "qualifiers_match": dict(getattr(chosen, "qualifiers_match", None) or {}),
        "design": getattr(chosen, "design", None),
        "species": getattr(chosen, "species", None),
        "sex": getattr(chosen, "sex", None),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Run production verify_claim on longevity-kg reading benchmark.")
    ap.add_argument("benchmark", type=Path, help="Path to dev_200.json or holdout_200.json")
    ap.add_argument("--config", default="configs/runs/v5-flash.yaml")
    ap.add_argument("--family", default="google")
    ap.add_argument("--version", default="v23")
    ap.add_argument("--workers", type=int, default=4)
    ap.add_argument("--limit", type=int, default=0, help="0 = all cases")
    ap.add_argument("--out", type=Path, required=True, help="Output JSON (resumes if exists)")
    ap.add_argument("--dry", action="store_true", help="Print plan & cost estimate without calling LLM")
    args = ap.parse_args()

    bench = json.loads(args.benchmark.read_text(encoding="utf-8"))
    cases = bench["cases"][: args.limit] if args.limit > 0 else bench["cases"]

    existing: dict[str, dict] = {}
    saved_log: list[dict] = []
    if args.out.exists():
        prev = json.loads(args.out.read_text(encoding="utf-8"))
        for p in prev.get("predictions") or []:
            existing[str(p["case_id"])] = p
        saved_log = list(prev.get("calls") or [])

    todo = [c for c in cases if str(c["case_id"]) not in existing]
    if args.dry:
        est_usd = len(todo) * 0.002  # ~1.5k in + 0.5k out tokens per Flash call
        print(f"[DRY RUN] benchmark={args.benchmark.name} total={len(cases)} already_done={len(existing)} todo={len(todo)}")
        print(f"  config={args.config} family={args.family} template=verify_claim/{args.version} workers={args.workers}")
        print(f"  estimated_calls={len(todo)}..{len(todo)*2} | estimated_cost=~${est_usd:.2f} USD")
        return

    client, families = _client(args.config, fake=False, max_calls=max(len(todo) * 3 + 10, 50))
    fam = args.family if args.family in families else families[0]
    fallback = next((f for f in families if f != fam), None)

    # Thread-safe lookup map for isolated abstract fetch (zero PubMed HTTP, zero DrugAge shortcut)
    paper_map = {
        str(c["pmid"]): {"title": c.get("title", ""), "abstract": c.get("abstract", ""), "year": "", "pubtypes": []}
        for c in cases
    }
    verifier.curated = lambda *a, **k: ([], [])
    verifier.pubmed.fetch = lambda pmids: {str(p): paper_map[str(p)] for p in pmids if str(p) in paper_map}

    log_lock = threading.Lock()
    call_log: list[dict] = list(saved_log)
    preds = dict(existing)

    def _run_one(case: dict) -> tuple[str, dict]:
        card, claim = _case_to_card_and_claim(case)
        local_log: list[dict] = []
        cv = verifier.verify_claim(
            client,
            fam,
            frozenset(),
            claim,
            card,
            as_of=None,
            log=local_log,
            search="fixed",
            expert_pmids=[(str(case["pmid"]), "kg_benchmark")],
            template_version=args.version,
            fallback=fallback,
            check_subgroups=False,
            relevance_check=False,
        )
        with log_lock:
            call_log.extend(local_log)
        return str(case["case_id"]), _extract_prediction(str(case["case_id"]), cv)

    args.out.parent.mkdir(parents=True, exist_ok=True)
    completed = 0
    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        futs = [ex.submit(_run_one, c) for c in todo]
        for fut in as_completed(futs):
            cid, pred = fut.result()
            preds[cid] = pred
            completed += 1
            if completed % 10 == 0 or completed == len(todo):
                usage = summarize_usage(call_log)
                payload = {
                    "meta": {"benchmark": str(args.benchmark), "config": args.config, "family": fam, "version": args.version},
                    "usage": usage,
                    "predictions": [preds[str(c["case_id"])] for c in cases if str(c["case_id"]) in preds],
                    "calls": call_log,
                }
                args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
                print(f"  progress: {len(preds)}/{len(cases)} (calls={client.calls}, usd={(usage.get('total') or {}).get('usd', 0):.4f})", flush=True)

    ordered_preds = [preds[str(c["case_id"])] for c in cases if str(c["case_id"]) in preds]
    scores = score_predictions({"cases": cases}, ordered_preds)
    usage = summarize_usage(call_log)
    payload = {
        "meta": {"benchmark": str(args.benchmark), "config": args.config, "family": fam, "version": args.version},
        "usage": usage,
        "scores": scores,
        "predictions": ordered_preds,
        "calls": call_log,
    }
    args.out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== KG READING BENCHMARK SCORES ===")
    print(json.dumps(scores, ensure_ascii=False, indent=2))
    print("Usage:", json.dumps(usage.get("total") or usage, ensure_ascii=False))


if __name__ == "__main__":
    main()
