"""Build the public reference tables used by code-decided novelty axes (hyparena/novelty/data).

    python scripts/validation/build_novelty_vocab.py conditions --icd-map icd_map.json --mesh-cache mesh_cache.json
    python scripts/validation/build_novelty_vocab.py substances --cache agent_cache.json

conditions -> condition_vocab.json: MeSH tree numbers (NLM MeSH) and ICD-10-CM codes (CDC FY2025 tabular, through
MONDO cross-references) for each disease descriptor, plus the ICD-10-CM block list.
substances -> substance_ids.json: name -> ChEMBL molecule ids (all salt/hydrate forms sharing the InChIKey skeleton)
and the 14-character InChIKey connectivity block, from the PubChem / ChEMBL resolver
(scripts/validation/agent_classes.py). Only public reference data, no benchmark truth.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

OUT = Path(__file__).resolve().parents[2] / "hyparena" / "novelty" / "data"


def conditions(icd_map: Path, mesh_cache: Path) -> dict:
    m = json.loads(icd_map.read_text(encoding="utf-8"))
    c = json.loads(mesh_cache.read_text(encoding="utf-8"))
    terms: dict[str, dict] = {}
    for t, u in c["term_uid"].items():
        if isinstance(u, str) and u in c["uid"] and c["uid"][u].get("tree"):
            terms[t] = {"ui": c["uid"][u].get("ui") or "", "tree": sorted(c["uid"][u]["tree"])}
    for t, v in m["descriptor"].items():
        terms.setdefault(t, {"ui": v.get("ui") or "", "tree": []})["icd"] = sorted(v.get("icd") or [])
    return {"sources": {"mondo": m.get("mondo_version"), "icd10cm": m.get("tabular"), "mesh": "NLM MeSH (RDF lookup)"},
            "blocks": m["blocks"], "terms": dict(sorted(terms.items()))}


def substances(cache: Path) -> dict:
    c = json.loads(cache.read_text(encoding="utf-8"))
    names = {}
    for n, r in sorted(c.items()):
        ids = sorted(set(r.get("chembl_ids") or []) | ({r["parent"]} if r.get("parent") else set()))
        ik = (r.get("inchikey") or "")[:14]
        if ids or ik:
            names[n] = {"chembl": ids, "ik14": ik, "parent": r.get("parent") or ""}
    return {"sources": "PubChem name -> InChIKey; ChEMBL molecules by InChIKey skeleton, parent molecule", "names": names}


def main() -> None:
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("conditions")
    a.add_argument("--icd-map", type=Path, required=True)
    a.add_argument("--mesh-cache", type=Path, required=True)
    b = sub.add_parser("substances")
    b.add_argument("--cache", type=Path, required=True)
    args = ap.parse_args()
    if args.cmd == "conditions":
        out, data = OUT / "condition_vocab.json", conditions(args.icd_map, args.mesh_cache)
    else:
        out, data = OUT / "substance_ids.json", substances(args.cache)
    out.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":"), sort_keys=False) + "\n", encoding="utf-8")
    print(out, out.stat().st_size)


if __name__ == "__main__":
    main()
