"""Judge-free novelty benchmark with dated-fact truth (Method v5.2 axes).

Each case is a frozen paper packet + claim + cutoff, with expected v5.2 axes given as allowed sets
(computed by code from dated facts, e.g. DrugAge compound x species x year). Papers may carry a
private `_truth` field (role, compound, year): it is stripped before anything reaches a model.

Sub-commands:
  prompts  render the v6_rel_pm prompts offline (no model calls) to inspect them
  run      call the novelty reader on every case (paid; resumable)  -> predictions JSON
  score    compare predictions with the expected axes                -> metrics JSON

Predictions JSON: {"predictions": {case_id: raw_reader_dict}} (the format `run` writes).
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
from pathlib import Path
import sys
import threading
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from hyparena.novelty.novelty_v52 import verify_and_reduce_novelty_v52  # noqa: E402

AXES = ("prior_system", "prior_condition_match", "prior_factor_match", "precedent_maturity")


def load_cases(paths: list[Path]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for p in paths:
        out.extend(json.loads(p.read_text(encoding="utf-8")))
    return out


def public_papers(case: dict[str, Any]) -> list[dict[str, Any]]:
    """The packet as the reader may see it: every key starting with `_` removed."""
    return [{k: v for k, v in p.items() if not k.startswith("_")} for p in case.get("papers") or []]


def variables(case: dict[str, Any]) -> dict[str, Any]:
    return {"as_of": case["as_of"], "claim": case["claim"], "rationale": case.get("rationale") or "",
            "papers": public_papers(case)}


def score_case(case: dict[str, Any], raw: dict[str, Any]) -> dict[str, Any]:
    """Reduce a raw reader answer with the production verifier (no PubMed) and compare with the truth."""
    red = verify_and_reduce_novelty_v52(raw if isinstance(raw, dict) else {}, papers=public_papers(case), biblio=None)
    exp = case["expected"]
    prec = red["closest_precedent"]
    got = {
        "claim_system": red["claim_system"],
        "prior_system": prec["prior_system"],
        "prior_condition_match": prec["prior_condition_match"],
        "prior_factor_match": prec["prior_factor_match"],
        "precedent_maturity": prec["precedent_maturity"],
    }
    ok = {"claim_system": got["claim_system"] == exp["claim_system"]}
    for ax in AXES:
        ok[ax] = got[ax] in exp[ax]
    pmids = set(exp.get("precedent_pmids") or [])
    cited = prec.get("source_id") or None
    ok["precedent"] = (cited is None) if not pmids else (cited in pmids)
    gap = red["total_gap"]
    ok["total_gap"] = gap in exp["total_gap"]
    dist = min(abs(gap - g) for g in exp["total_gap"])
    return {"case_id": case["case_id"], "kind": case.get("kind"), "split": case.get("split"),
            "got": got, "cited": cited, "total_gap": gap, "score": red["novelty_score"], "gap_distance": dist,
            "ok": ok, "guards": red.get("guards_triggered") or []}


def summarize(rows: list[dict[str, Any]]) -> dict[str, Any]:
    def acc(sel: list[dict[str, Any]], key: str) -> float | None:
        return round(sum(r["ok"][key] for r in sel) / len(sel), 4) if sel else None

    keys = ["claim_system", *AXES, "precedent", "total_gap"]
    out: dict[str, Any] = {"n": len(rows), "accuracy": {k: acc(rows, k) for k in keys},
                           "within_1": round(sum(r["gap_distance"] <= 1 for r in rows) / len(rows), 4) if rows else None}
    by_kind: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in rows:
        by_kind[str(r["kind"])].append(r)
    out["by_kind"] = {k: {"n": len(v), "total_gap": acc(v, "total_gap"), "precedent": acc(v, "precedent")}
                      for k, v in sorted(by_kind.items())}
    out["guards"] = dict(Counter(g for r in rows for g in r["guards"]))
    return out


def score_pairs(pairs: list[dict[str, Any]], by_id: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Temporal monotonicity: the same claim must not look less novel before its first test than after."""
    n = strict = ties = wrong = 0
    for p in pairs:
        e, l = by_id.get(p["early"]), by_id.get(p["late"])
        if not e or not l:
            continue
        n += 1
        if e["total_gap"] > l["total_gap"]:
            strict += 1
        elif e["total_gap"] == l["total_gap"]:
            ties += 1
        else:
            wrong += 1
    return {"n": n, "strict_drop": strict, "tie": ties, "inverted": wrong,
            "strict_rate": round(strict / n, 4) if n else None}


def cmd_score(args: argparse.Namespace) -> dict[str, Any]:
    cases = load_cases(args.cases)
    preds = json.loads(args.pred.read_text(encoding="utf-8")).get("predictions") or {}
    rows = [score_case(c, preds[c["case_id"]]) for c in cases if c["case_id"] in preds]
    res: dict[str, Any] = {"n_cases": len(cases), "n_scored": len(rows)}
    for split in sorted({r["split"] for r in rows}):
        res[str(split)] = summarize([r for r in rows if r["split"] == split])
    res["all"] = summarize(rows)
    if args.pairs:
        res["pairs"] = score_pairs(json.loads(args.pairs.read_text(encoding="utf-8")), {r["case_id"]: r for r in rows})
    if args.out:
        args.out.write_text(json.dumps({"summary": res, "rows": rows}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return res


def cmd_prompts(args: argparse.Namespace) -> dict[str, Any]:
    from hyparena.llm.prompts import render

    cases = load_cases(args.cases)
    with args.out.open("w", encoding="utf-8") as fh:
        for c in cases:
            text = render("novelty_signals", args.version, **variables(c))
            fh.write(json.dumps({"case_id": c["case_id"], "prompt": text if isinstance(text, str) else str(text)},
                                ensure_ascii=False) + "\n")
    return {"n": len(cases), "out": str(args.out)}


def cmd_run(args: argparse.Namespace) -> dict[str, Any]:
    from hyparena.card.llm import ask
    from hyparena.pipeline import _client
    from hyparena.reports.usage import summarize as summarize_usage

    cases = load_cases(args.cases)
    if args.limit:
        cases = cases[: args.limit]
    preds: dict[str, Any] = {}
    calls: list[dict[str, Any]] = []
    if args.out.exists():
        prev = json.loads(args.out.read_text(encoding="utf-8"))
        preds, calls = dict(prev.get("predictions") or {}), list(prev.get("calls") or [])
    todo = [c for c in cases if c["case_id"] not in preds]
    if not todo:
        return {"n_predictions": len(preds)}
    client, families = _client(args.config, fake=False, max_calls=len(todo) * 3 + 10)
    fam = args.family if args.family in families else families[0]
    lock = threading.Lock()

    def one(c: dict[str, Any]) -> tuple[str, Any]:
        log: list[dict[str, Any]] = []
        val, _ = ask(client, role="novelty_signals", family=fam, template="novelty_signals",
                     version=args.version, variables=variables(c), log=log)
        with lock:
            calls.extend(log)
        return c["case_id"], val

    def save() -> None:
        args.out.write_text(json.dumps({"meta": {"config": args.config, "family": fam, "version": args.version},
                                        "usage": summarize_usage(calls), "predictions": preds, "calls": calls},
                                       ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as ex:
        for i, fut in enumerate(as_completed([ex.submit(one, c) for c in todo]), 1):
            cid, val = fut.result()
            if isinstance(val, dict):
                preds[cid] = val
            if i % 10 == 0 or i == len(todo):
                save()
                print(f"{i}/{len(todo)}", flush=True)
    return {"n_predictions": len(preds), "out": str(args.out)}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("score")
    s.add_argument("--cases", type=Path, nargs="+", required=True)
    s.add_argument("--pred", type=Path, required=True)
    s.add_argument("--pairs", type=Path)
    s.add_argument("--out", type=Path)
    p = sub.add_parser("prompts")
    p.add_argument("--cases", type=Path, nargs="+", required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--version", default="v6_rel_pm")
    r = sub.add_parser("run")
    r.add_argument("--cases", type=Path, nargs="+", required=True)
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--config", default="configs/v5-flash.yaml")
    r.add_argument("--family", default="deepseek")
    r.add_argument("--version", default="v6_rel_pm")
    r.add_argument("--workers", type=int, default=6)
    r.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    res = {"score": cmd_score, "prompts": cmd_prompts, "run": cmd_run}[args.cmd](args)
    print(json.dumps(res.get("all", res) if args.cmd == "score" else res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
