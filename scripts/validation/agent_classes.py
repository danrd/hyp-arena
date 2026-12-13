"""Agent identity and class from curated sources instead of the reader's knowledge (prototype, 2026-12-13).

name -> PubChem (synonyms -> InChIKey) -> ChEMBL (parent molecule, mechanism targets, ATC) -> ChEBI ancestors (OLS).
Biologics without a PubChem structure are looked up by name in ChEMBL. Everything is cached in a JSON file.

Rule (`relation`): exact = same ChEMBL parent (or same InChIKey skeleton); same_class = a shared mechanism target, a
shared ATC level 4, or a shared NARROW ChEBI structural ancestor (carried by at most `narrow` agents of the reference
set); otherwise none. Combinations ("dasatinib + quercetin") relate through their components.
"""
from __future__ import annotations

import argparse
import json
import re
import time
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Optional

UA = {"User-Agent": "novelty-benchmark-prototype/0.1"}


def _get(url: str, tries: int = 3) -> Any:
    for k in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=60) as f:
                return json.load(f)
        except urllib.error.HTTPError as e:
            if e.code in (404, 400):
                return None
            time.sleep(2 * (k + 1))
        except Exception:  # noqa: BLE001
            time.sleep(2 * (k + 1))
    return None


def components(name: str) -> list[str]:
    parts = re.split(r"\s*(?:\+|/|&|,|\band\b|\bwith\b|\bplus\b)\s*", str(name or "").strip().lower())
    return [p for p in (x.strip() for x in parts) if p]


def _chebi_ancestors(chebi: str) -> dict[str, str]:
    iri = urllib.parse.quote(urllib.parse.quote(f"http://purl.obolibrary.org/obo/CHEBI_{chebi}", safe=""), safe="")
    d = _get(f"https://www.ebi.ac.uk/ols4/api/ontologies/chebi/terms/{iri}/hierarchicalAncestors?size=500")
    return {t["obo_id"]: t["label"] for t in ((d or {}).get("_embedded") or {}).get("terms", [])}


MECH_ROLE = re.compile(r"(\bEC \d|receptor|channel|transporter|symporter)", re.I)
ROLE_VERB = re.compile(r"(inhibitor|antagonist|agonist|blocker|activator|modulator)", re.I)


def _chebi_roles(chebi: str) -> dict[str, str]:
    """ChEBI `has role` targets (OLS v2), kept only when mechanistic: an EC number, receptor, channel or transporter."""
    iri = urllib.parse.quote(urllib.parse.quote(f"http://purl.obolibrary.org/obo/CHEBI_{chebi}", safe=""), safe="")
    d = _get(f"https://www.ebi.ac.uk/ols4/api/v2/ontologies/chebi/entities/{iri}") or {}
    le = d.get("linkedEntities") or {}
    out = {}
    for x in d.get("relatedTo") or []:
        if x.get("property") == "http://purl.obolibrary.org/obo/RO_0000087":
            lab = (le.get(x.get("value")) or {}).get("label")
            lab = lab[0] if isinstance(lab, list) else lab
            if lab and MECH_ROLE.search(lab) and ROLE_VERB.search(lab):
                out[x["value"].rsplit("_", 1)[-1]] = lab
    return out


def resolve(name: str) -> dict[str, Any]:
    """Union over every ChEMBL form (salt, hydrate) that shares the InChIKey skeleton: ATC codes, mechanism targets."""
    out: dict[str, Any] = {"name": name}
    q = urllib.parse.quote(name)
    pc = _get(f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/name/{q}/property/InChIKey,Title/JSON")
    time.sleep(0.25)
    ids: list[str] = []
    if pc:
        prop = pc["PropertyTable"]["Properties"][0]
        out["cid"], out["inchikey"] = prop["CID"], prop["InChIKey"]
        syn = _get(f"https://pubchem.ncbi.nlm.nih.gov/rest/pug/compound/cid/{prop['CID']}/synonyms/JSON")
        time.sleep(0.25)
        chebis = [x for x in (((syn or {}).get("InformationList") or {}).get("Information") or [{}])[0].get("Synonym", [])
                  if re.fullmatch(r"CHEBI:\d+", x)]
        if chebis:
            out["chebi"] = chebis[0].split(":")[1]
        d = _get("https://www.ebi.ac.uk/chembl/api/data/molecule.json?limit=50&"
                 f"molecule_structures__standard_inchi_key__startswith={prop['InChIKey'][:14]}")
        mols = (d or {}).get("molecules") or []
    else:
        d = _get(f"https://www.ebi.ac.uk/chembl/api/data/molecule/search.json?q={q}&limit=5")
        mols = []
        for m in (d or {}).get("molecules", []):
            syns = {x["molecule_synonym"].lower() for x in m.get("molecule_synonyms") or []}
            if (m.get("pref_name") or "").lower() == name.lower() or name.lower() in syns:
                mols = [m]
                break
    for m in mols:
        ids.append(m["molecule_chembl_id"])
        par = (m.get("molecule_hierarchy") or {}).get("parent_chembl_id")
        if par and par not in ids:
            ids.append(par)
    if not ids:
        return out
    out["chembl_ids"] = sorted(set(ids))
    out["parent"] = sorted({(m.get("molecule_hierarchy") or {}).get("parent_chembl_id") or m["molecule_chembl_id"]
                            for m in mols})[0]
    out["pref_name"] = next((m.get("pref_name") for m in mols if m.get("pref_name")), None)
    out["atc"] = sorted({a for m in mols for a in (m.get("atc_classifications") or [])})
    tg, moa = set(), set()
    for k in ("molecule_chembl_id__in", "parent_molecule_chembl_id__in"):
        mech = _get(f"https://www.ebi.ac.uk/chembl/api/data/mechanism.json?limit=100&{k}={','.join(sorted(set(ids)))}") or {}
        for x in mech.get("mechanisms", []):
            if x.get("target_chembl_id"):
                tg.add(x["target_chembl_id"])
            if x.get("mechanism_of_action"):
                moa.add(x["mechanism_of_action"])
    out["targets"], out["moa"] = sorted(tg), sorted(moa)
    if out.get("chebi"):
        out["chebi_anc"] = _chebi_ancestors(out["chebi"])
        out["chebi_roles"] = _chebi_roles(out["chebi"])
    return out


class Classes:
    def __init__(self, cache: dict[str, dict], narrow: int = 6, structure: bool = False, role_max: int = 4,
                 atc_other: Optional[set[str]] = None):
        """`structure`: also count a shared narrow ChEBI structural ancestor (off by default: "organic salt",
        "alkaloid", "azole" are chemistry, not pharmacology). `role_max`: a ChEBI role counts only when carried by
        at most this many agents of the cache. `atc_other`: ATC level-4 codes of "other ..." groups, ignored."""
        self.c = cache
        self.structure = structure
        self.atc_other = atc_other or set()
        counts: dict[str, int] = {}
        roles: dict[str, int] = {}
        for r in cache.values():
            for k in (r.get("chebi_anc") or {}):
                counts[k] = counts.get(k, 0) + 1
            for k in (r.get("chebi_roles") or {}):
                roles[k] = roles.get(k, 0) + 1
        self.narrow_anc = {k for k, n in counts.items() if n <= narrow}
        self.narrow_roles = {k for k, n in roles.items() if n <= role_max}

    def rec(self, name: str) -> dict:
        return self.c.get(name.strip().lower()) or {}

    def _rel1(self, a: str, b: str) -> str:
        ra, rb = self.rec(a), self.rec(b)
        if a.strip().lower() == b.strip().lower():
            return "exact_or_partial"
        if set(ra.get("chembl_ids") or []) & set(rb.get("chembl_ids") or []):
            return "exact_or_partial"
        if ra.get("inchikey") and rb.get("inchikey") and ra["inchikey"][:14] == rb["inchikey"][:14]:
            return "exact_or_partial"
        if set(ra.get("targets") or []) & set(rb.get("targets") or []):
            return "same_class"
        if set(ra.get("chebi_roles") or {}) & set(rb.get("chebi_roles") or {}) & self.narrow_roles:
            return "same_class"
        if ({x[:5] for x in ra.get("atc") or []} & {x[:5] for x in rb.get("atc") or []}) - self.atc_other:
            return "same_class"
        if self.structure and set(ra.get("chebi_anc") or {}) & set(rb.get("chebi_anc") or {}) & self.narrow_anc:
            return "same_class"
        return "none"

    def relation(self, claim: str, source: str) -> str:
        ca, cb = components(claim), components(source)
        if not ca or not cb:
            return "none"
        rels = [self._rel1(x, y) for x in ca for y in cb]
        if "exact_or_partial" in rels:
            return "exact_or_partial"
        return "same_class" if "same_class" in rels else "none"


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--names", type=Path, required=True, help="JSON list of agent names")
    ap.add_argument("--cache", type=Path, required=True)
    a = ap.parse_args()
    cache = json.loads(a.cache.read_text()) if a.cache.exists() else {}
    names = sorted({c for n in json.loads(a.names.read_text()) for c in components(n)})
    todo = [n for n in names if n not in cache]
    for i, n in enumerate(todo, 1):
        cache[n] = resolve(n)
        if i % 20 == 0 or i == len(todo):
            a.cache.write_text(json.dumps(cache, ensure_ascii=False, indent=1, sort_keys=True))
            print(f"{i}/{len(todo)}", flush=True)
    print(json.dumps({"names": len(names), "resolved_chembl": sum(1 for n in names if cache[n].get("chembl")),
                      "with_targets": sum(1 for n in names if cache[n].get("targets"))}))


if __name__ == "__main__":
    main()
