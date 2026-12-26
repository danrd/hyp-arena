"""The reworded card: the same clinical content in other words, a control of memory of the wording.

    python -m hyparena.system.forecast_reword texts --cases CASES --out TEXTS                    # {code, texts}: what is to be reworded
    python -m hyparena.system.forecast_reword admit --cases CASES --reworded TEXTS --out CASES2  # adds `reworded` to the cards that pass

Rewording needs a model of another family or a person; prompt `card_paraphrase/v1`. Only free text is given out: names of groups, interventions,
conditions and time frames stay. Code admits a text when every number, sign, unit, abbreviation and negation is there as often as before, the lines are
as many, and the wording did change. The check does not see a changed meaning in the same words, so a sample is also read by a person.
"""
from __future__ import annotations

import argparse
from collections import Counter
import json
from pathlib import Path
import re

from hyparena.system import forecast

FREE = ("eligibility", "description", "masking_description", "model_description", "measure")
LONG = 8
EXACT = re.compile(r"\d+(?:[.,]\d+)*|[<>≤≥=%±]|\b(?=\w*[A-Z]\w*[A-Z0-9]|\w*\d\w*[A-Z])[\w-]+\b")
NEGATION = re.compile(r"\b(?:no|not|non|none|never|neither|nor|without|unable|except|excluding|cannot)\b|n't\b", re.I)


def texts(card: dict) -> dict[str, str]:
    """The free texts of more than eight words, by their place in the card."""
    out = {}

    def walk(v, path):
        if isinstance(v, dict):
            for k, x in v.items():
                walk(x, (*path, k))
        elif isinstance(v, list):
            for i, x in enumerate(v):
                walk(x, (*path, str(i)))
        elif isinstance(v, str) and path[-1] in FREE and len(v.split()) > LONG:
            out["/".join(path)] = v
    walk(card, ())
    return out


def put(card: dict, new: dict[str, str]) -> dict:
    card = json.loads(json.dumps(card))
    for path, text in new.items():
        *way, last = path.split("/")
        at = card
        for k in way:
            at = at[int(k)] if isinstance(at, list) else at[k]
        at[last] = text
    return card


def faults(old: str, new: str) -> list[str]:
    out, runs = [], lambda s: {tuple(w[i:i + 5]) for w in [re.findall(r"\w+", s.casefold())] for i in range(len(w) - 4)}      # noqa: E731
    if Counter(EXACT.findall(old)) != Counter(EXACT.findall(new)):
        out.append("numbers, signs or abbreviations differ")
    if len(NEGATION.findall(old)) != len(NEGATION.findall(new)):
        out.append("negations differ")
    if len(old.splitlines()) != len(new.splitlines()):
        out.append("lines differ")
    if not .7 <= len(new) / len(old) <= 1.4:
        out.append("length differs")
    if a := runs(old):
        if len(a & runs(new)) / len(a) > .5:
            out.append("the wording is the same")
    if forecast.NUMBER.search(new) or forecast.LINK.search(new):
        out.append("identifier")
    return out


def admit(cases: list[dict], given: dict[str, dict[str, str]]) -> tuple[list[dict], dict[str, dict]]:
    """(cases with `reworded` where every text passes, faults by code)."""
    out, bad = [], {}
    for c in cases:
        want, new = texts(c["card"]), given.get(c["code"])
        why = {"": ["not given"]} if new is None else {"": ["other texts"]} if set(new) != set(want) else {k: f for k in want if (f := faults(want[k], new[k]))}
        if why:
            bad[c["code"]] = why
        out.append({**{k: v for k, v in c.items() if k != "reworded"}, **({} if why else {"reworded": put(c["card"], new)})})
    return out, bad


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=("texts", "admit"))
    ap.add_argument("--cases", type=Path, required=True)
    ap.add_argument("--reworded", type=Path)
    ap.add_argument("--out", type=Path, required=True)
    a = ap.parse_args(argv)
    cases = forecast.load_cases(a.cases)
    if a.cmd == "texts":
        rows, bad = [dict(code=c["code"], texts=texts(c["card"])) for c in cases], {}
    else:
        rows, bad = admit(cases, {r["code"]: r["texts"] for r in forecast.load(a.reworded)})
    a.out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
    print(json.dumps(dict(cards=len(rows), refused=len(bad), faults=bad), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
