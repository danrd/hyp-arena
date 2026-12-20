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

from hyparena.novelty.novelty_candidates import (  # noqa: E402
    DEFAULT_MATURITY, DEFAULT_TIE_BREAK, MATURITY_MODES, TIE_BREAKS, agent_key, expected_from_axes, reduce_candidates)
from hyparena.novelty import substance_identity as SI  # noqa: E402
from hyparena.novelty.novelty_v10 import apply_code_axes  # noqa: E402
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


def score_case(case: dict[str, Any], raw: dict[str, Any], tie_break: str = DEFAULT_TIE_BREAK,
               maturity: str = DEFAULT_MATURITY, code_conditions: bool = False,
               code_substances: bool = False) -> dict[str, Any]:
    """Reduce a raw reader answer (v5.2 single choice, or per-source `candidates`) and compare with the truth.

    `code_conditions` / `code_substances` (v10): decide the condition axis / substance identity by code before the
    reduction (hyparena.novelty.novelty_v10); the per-source link scores then see the code-decided labels."""
    raw = raw if isinstance(raw, dict) else {}
    audit = None
    if isinstance(raw.get("candidates"), list):
        if code_conditions or code_substances:
            raw, audit = apply_code_axes(raw, public_papers(case), claim_text=case.get("claim") or "",
                                         conditions=code_conditions, substances=code_substances)
        key_fn = SI.identity_key if code_substances else agent_key
        red = reduce_candidates(raw, papers=public_papers(case), tie_break=tie_break, maturity=maturity, key_fn=key_fn)
    else:
        red = verify_and_reduce_novelty_v52(raw, papers=public_papers(case), biblio=None)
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
    pmids = set((exp.get("by_rule") or {}).get(tie_break) or exp.get("precedent_pmids") or [])
    cited = prec.get("source_id") or None
    ok["precedent"] = (cited is None) if not pmids else (cited in pmids)
    gap = red["total_gap"]
    ok["total_gap"] = gap in exp["total_gap"]
    dist = min(abs(gap - g) for g in exp["total_gap"])
    return {"case_id": case["case_id"], "kind": case.get("kind"), "split": case.get("split"),
            "expected_first": {"claim_system": exp["claim_system"], **{ax: exp[ax][0] for ax in AXES}}, "got": got, "cited": cited, "total_gap": gap, "score": red["novelty_score"], "gap_distance": dist,
            "ok": ok, "guards": red.get("guards_triggered") or [], "links": link_scores(case, raw, red, got, cited),
            **({"code_axes": {"claim_condition": audit["claim_condition"], "condition": dict(audit["condition"]),
                              "substance": dict(audit["substance"]), "changes": audit["changes"]}} if audit else {})}


def _accepts(allowed: list[str], value: str) -> bool:
    return "*" in allowed or value in allowed


def link_scores(case: dict[str, Any], raw: Any, red: dict[str, Any], got: dict[str, str], cited: str | None) -> dict[str, Any]:
    """Score each link separately: which source was cited, the axes judged for THAT source, the PubMed query."""
    by_id = {p.get("source_id") or p.get("pmid"): p for p in case.get("papers") or []}
    raw_id = ""
    if isinstance(raw, dict) and isinstance(raw.get("closest_precedent"), dict):
        raw_id = str(raw["closest_precedent"].get("source_id") or raw["closest_precedent"].get("pmid") or "").strip()
    if cited is None:
        role = "unverified_id" if raw_id and raw_id.lower() not in ("null", "none") else "none"
    else:
        role = str(((by_id.get(cited) or {}).get("_truth") or {}).get("role") or "unknown")
    out: dict[str, Any] = {"cited_role": role, "expected_role": case["expected"].get("precedent_role")}
    # closest-precedent rule: did the reader land on a min-gap source, and on which tie-break's choice?
    cs = case["expected"]["claim_system"]
    rules = {r: expected_from_axes(cs, case.get("papers") or [], r) for r in TIE_BREAKS}
    any_rule = next(iter(rules.values()))
    if any_rule["precedent_pmids"]:
        out["cited_min_gap"] = cited in set(any_rule["min_gap_pmids"])
        out["cited_by_rule"] = {r: cited in set(v["precedent_pmids"]) for r, v in rules.items()}
    if isinstance(raw, dict) and isinstance(raw.get("candidates"), list):
        per = []
        for cand in raw["candidates"]:
            if not isinstance(cand, dict):
                continue
            sid = str(cand.get("source_id") or cand.get("pmid") or "").strip()
            ax = (by_id.get(sid) or {}).get("_axes")
            if ax:
                per.append({a: _accepts(ax[a], str(cand.get(a) or "none").strip().lower()) for a in AXES})
        out["candidate_axes"] = per
        out["candidates_covered"] = round(len(per) / max(1, sum(1 for p in case.get("papers") or [] if p.get("_axes"))), 4)
    axes = (by_id.get(cited) or {}).get("_axes") if cited else None
    if axes:
        out["axes_given_citation"] = {ax: _accepts(axes[ax], got[ax]) for ax in AXES if ax in axes}
    lt = case.get("link_truth") or {}
    cq = raw.get("canonical_query") if isinstance(raw, dict) and isinstance(raw.get("canonical_query"), dict) else {}
    if lt:
        import re

        out["query"] = {
            "intervention": bool(re.search(lt["intervention_rx"], str(cq.get("intervention_term") or ""), re.I)),
            "condition": bool(re.search(lt["condition_rx"], str(cq.get("condition_term") or ""), re.I)),
        }
    return out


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
    out["links"] = summarize_links(rows)
    return out


def summarize_links(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Per-link view: claim system, precedent choice (by role), axes given the cited source, query, confusions."""
    res: dict[str, Any] = {"claim_system": round(sum(r["ok"]["claim_system"] for r in rows) / len(rows), 4) if rows else None}
    res["cited_role_by_expected_role"] = {
        er: dict(Counter(r["links"]["cited_role"] for r in rows if r["links"]["expected_role"] == er))
        for er in sorted({str(r["links"]["expected_role"]) for r in rows})
    }
    agc = [r["links"]["axes_given_citation"] for r in rows if r["links"].get("axes_given_citation")]
    res["axes_given_citation"] = {"n": len(agc), **{ax: round(sum(a.get(ax, False) for a in agc) / len(agc), 4)
                                                     for ax in AXES}} if agc else {"n": 0}
    mg = [r["links"] for r in rows if "cited_min_gap" in r["links"]]
    if mg:
        res["closest_rule"] = {"n": len(mg), "cited_min_gap": round(sum(x["cited_min_gap"] for x in mg) / len(mg), 4),
                               **{f"cited_{r}": round(sum(x["cited_by_rule"][r] for x in mg) / len(mg), 4) for r in TIE_BREAKS}}
    ca = [a for r in rows for a in r["links"].get("candidate_axes") or []]
    if ca:
        res["candidate_axes"] = {"n": len(ca), **{ax: round(sum(a[ax] for a in ca) / len(ca), 4) for ax in AXES},
                                 "coverage": round(sum(r["links"].get("candidates_covered", 0) for r in rows) / len(rows), 4)}
    q = [r["links"]["query"] for r in rows if r["links"].get("query")]
    res["query"] = {"n": len(q), "intervention": round(sum(x["intervention"] for x in q) / len(q), 4),
                    "condition": round(sum(x["condition"] for x in q) / len(q), 4)} if q else {"n": 0}
    res["confusion"] = {ax: dict(Counter(f"{r['expected_first'][ax]}->{r['got'][ax]}" for r in rows if not r["ok"][ax]))
                        for ax in ("claim_system", *AXES)}
    return res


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
    cc, cs = getattr(args, "code_conditions", False), getattr(args, "code_substances", False)
    rows = [score_case(c, preds[c["case_id"]], args.tie_break, args.maturity, cc, cs) for c in cases if c["case_id"] in preds]
    res: dict[str, Any] = {"n_cases": len(cases), "n_scored": len(rows), "tie_break": args.tie_break, "maturity": args.maturity,
                           "code_conditions": cc, "code_substances": cs}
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
    s.add_argument("--tie-break", choices=sorted(TIE_BREAKS), default=DEFAULT_TIE_BREAK)
    s.add_argument("--maturity", choices=MATURITY_MODES, default=DEFAULT_MATURITY,
                   help="candidates format: group = maturity by source group (code), reader = the reader's label")
    s.add_argument("--code-conditions", action="store_true", help="v10: condition axis by code (MeSH + ICD-10-CM)")
    s.add_argument("--code-substances", action="store_true", help="v10: substance identity by code (ChEMBL/InChIKey)")
    p = sub.add_parser("prompts")
    p.add_argument("--cases", type=Path, nargs="+", required=True)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--version", default="v9_candidates_class")
    r = sub.add_parser("run")
    r.add_argument("--cases", type=Path, nargs="+", required=True)
    r.add_argument("--out", type=Path, required=True)
    r.add_argument("--config", default="configs/runs/v5-flash.yaml")
    r.add_argument("--family", default="deepseek")
    r.add_argument("--version", default="v9_candidates_class")
    r.add_argument("--workers", type=int, default=6)
    r.add_argument("--limit", type=int, default=0)
    args = ap.parse_args()
    res = {"score": cmd_score, "prompts": cmd_prompts, "run": cmd_run}[args.cmd](args)
    print(json.dumps(res.get("all", res) if args.cmd == "score" else res, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
