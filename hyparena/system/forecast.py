"""Forecasts of registered trials from cards: the same card alone, with a summary of the plan in eight fields (neutral ones, or those of our method), with the graph or Tier 0, and with identifying fields added.

    python -m hyparena.system.forecast check    --cases CASES                                        # what may be asked, and why the rest may not
    python -m hyparena.system.forecast context  --cases CASES --release ID --parts rows,literature --out CONTEXT      # what the graph and Tier 0 give for each card; KNOWLEDGE_CMD
    python -m hyparena.system.forecast run      --cases CASES --out FIELDS --arms fields_neutral,fields_method [--config C]          # step 1: the fields, once per card
    python -m hyparena.system.forecast run      --cases CASES --fields FIELDS --out DIR --arms base,neutral,method --repeats 3 [--config C]      # step 2: the forecasts
    python -m hyparena.system.forecast run      --cases CASES --context CONTEXT --out DIR --arms base,graph,tier0,graph_tier0 --variants card,with_title [--config C]
    python -m hyparena.system.forecast score    --cases CASES --key KEY --run DIR [--sets SETS] [--numbers NUMBERS]
    python -m hyparena.system.forecast estimate --cases CASES --plan PLAN                            # requests, tokens and money of a plan, without a model

Two files, so that the program that asks never holds the answers:
    CASES  {code, card, card_version, basis: {kind, date}, first_result, identity: {title, sponsor, registry_id}, masked}
    KEY    {code, label: 0|1, pair, part: late|early}

- The model sees the card, what the arm adds and what the variant adds. No date, code, part or pair is ever in a prompt.
- `basis.date` is the day of the registry snapshot or protocol that the card was made from. It must be earlier than the first result, and it is the
  date before which the graph is asked. A card without that day is not asked. Every card gets a service of its own, named by its code:
  the service hides the trial of this card and what is linked to it (docs/spec/knowledge-system.md, 5.6).
- The arms are ablations: they differ only in the parts of the context (`ARMS`). Every part is asked once per card, kept as a row of its own and
  handed unchanged to each arm that uses it. An arm whose part failed is not asked; the other arms are.
- `method` adds a summary of the plan in eight fields: the seven factors of `protocol_review/v1` as levels, and the precision that code computes from the
  planned enrolment. `neutral` adds eight fields of the same length that only describe the plan. The task, the card and the answer are the same words, so the
  two differ in what the fields say and not in how much is asked. `base` is the card alone: no fields and no word about them.
- The levels come from a request of its own (`fields_neutral`, `fields_method`), once per card, before any forecast. The forecast sees the levels and nothing
  else of that answer. A card without its fields is not asked in that arm.
- `recognise` and `recall` are not forecasts. Each is a request of its own, so that no forecast is asked together with "do you know this trial".
- The variants with identity are controls of memorisation, not forecasts. `card` is the forecast. `masked` is the card without calendar years and
  places (`masked` of CASES); a card that has none there is asked in the same words. `layout` holds the same strings in another order and without JSON;
  `reworded` is the same content in other words (`reworded` of CASES, admitted by `hyparena/system/forecast_reword.py`).
- Finding nothing leaves the prompt of `base` word for word. The count shows such points apart: they say nothing of the source.
- A failed or unreadable answer is an error. It is asked again by a second start and is never a probability. After `ATTEMPTS` failures it stays missing.
- Late and early points are never pooled. A pair counts only when both of its points are answered.

Without --config the answers come from a stand-in that calls no model. The protocol is docs/spec/forecast-contour.md.
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
import math
from pathlib import Path
import random
import re

import numpy as np

from hyparena.llm.client import Reply, estimate_tokens
from hyparena.llm.prompts import PROMPTS_DIR, render
from hyparena.system import forecast_contract as contract

TEMPLATE = ("forecast_card", "v2")
ARMS = {"base": (), "graph": ("rows",), "tier0": ("literature",), "graph_tier0": ("rows", "literature"), "neutral": (), "method": (), "method_tier0": ("literature",),
        "method_graph": ("rows",), "fields_neutral": (), "fields_method": (), "recognise": (), "recall": ()}
FIELDS = {"neutral": "neutral", "method": "method", "method_tier0": "method", "method_graph": "method"}      # arms that show a summary, and whose
FILL = {"fields_neutral": "neutral", "fields_method": "method"}                                              # the requests that fill it in
FILL_TEMPLATE = ("plan_fields", "v1")
PROBES = {"recognise": ("trial_recognition", "v1"), "recall": ("trial_recall", "v1")}      # not forecasts: asked and counted apart
ASIDE = (*FILL, *PROBES)                                                  # requests that are not forecasts
PARTS = ("rows", "literature")
ABLATIONS = (("base", "graph"), ("base", "tier0"), ("base", "graph_tier0"), ("graph", "graph_tier0"), ("tier0", "graph_tier0"),
             ("base", "neutral"), ("base", "method"), ("neutral", "method"), ("method", "method_tier0"), ("tier0", "method_tier0"), ("base", "method_tier0"), ("method", "method_graph"))
IDENTITY = ("title", "sponsor", "registry_id")
VARIANTS = {"card": (), "with_title": ("title",), "with_all": IDENTITY, "all_but_title": ("sponsor", "registry_id"),
            "all_but_sponsor": ("title", "registry_id"), "all_but_id": ("title", "sponsor"), "masked": (),
            "with_id": ("registry_id",), "with_sponsor": ("sponsor",), "only_identity": ("title", "registry_id"), "layout": (), "reworded": ()}
LEVELS = {"method": {"endpoint_snr": ("low", "medium", "high"), "add_on_ceiling": ("yes", "unclear", "no"), "time_window": ("short", "unclear", "adequate"),
                     "power_realism": ("underpowered", "unclear", "adequate"), "population_enrichment": ("heterogeneous", "unclear", "enriched"),
                     "delivery": ("doubtful", "unclear", "likely", "not_applicable"), "bias_room": ("low", "some", "high")},
          "neutral": {"outcome_type": ("measurement", "event", "report"), "comparator_type": ("inactive", "active", "care", "unclear"), "time_unit": ("hours_or_days", "weeks", "months_or_years", "unclear"),
                      "enrollment_size": ("below_100", "100_to_499", "500_or_more", "unclear"), "age_group": ("children", "adults", "both", "unclear"),
                      "intervention_kind": ("drug", "device_or_procedure", "behaviour", "other"), "masking_level": ("none", "single", "double_or_more")}}
SAY = {"method": {"endpoint_snr": "target outcome is objective and sensitive to the effect", "add_on_ceiling": "background care leaves little room for an added effect",
                  "time_window": "duration for the expected response", "power_realism": "sample size for a meaningful difference", "population_enrichment": "participants selected for what the intervention acts on",
                  "delivery": "effective exposure reaches the target", "bias_room": "room for bias that the design leaves"},
       "neutral": {"outcome_type": "way in which the target outcome is recorded", "comparator_type": "what the comparator group receives by the plan",
                   "time_unit": "unit of the time of the target outcome", "enrollment_size": "range of the planned number of participants", "age_group": "ages that may take part by the limits of the plan",
                   "intervention_kind": "kind of intervention in the tested group", "masking_level": "masking that the plan states"}}
ATTEMPTS = 3
LATE_FROM = "2025-01-01"
NUMBER = re.compile(r"\bNCT\W{0,3}\d{6,}|\bISRCTN\W?\d{6,}|\b(?:ChiCTR|DRKS|ACTRN|jRCT|UMIN|KCT|CTRI|IRCT|NTR)[\w/-]*\d{4,}|\b20\d\d-\d{6}-\d\d\b|\b20\d\d-5\d{5}-\d\d\b|\bU1111-\d+", re.I)
LINK = re.compile(r"https?:|www\.|\w@\w+\.\w", re.I)
CONTROL = re.compile(r"\b(?:placebo|sham|saline|vehicle|usual|no (?:treatment|intervention)|(?:standard|routine)(?: of)? care|control(?: group| arm)?$)", re.I)      # findings about placebo say nothing of the trial
ARM = re.compile(r"^(?:arm|group|cohort|regimen|part|dose regimen|treatment)\s+(?:\d{1,2}|[a-z]|[ivx]+)\b[\s:.\-]*|^[\w-]+(?: [\w-]+)? period\s*:\s*|"
                 r"^(?:experimental|intervention|active(?: comparator)?|study|treatment|drug|device|procedure|behaviou?ral|biological)(?: (?:group|arm|condition))?\s*[:\-]\s+|"
                 r"\s+(?:group|arm)$|,\s*double-blind period$", re.I)
EMPTY = frozenset("the a an of study studies intervention interventions treatment treatments experimental active group arm subject subjects participant participants patient patients medication "
                  "drug device combination condition comparator dose level regimen cohort program programme name test new ii iii iv".split())
ROWS, LITERATURE, NAMES = 20, 10, 6


class Refused(ValueError):
    """The input breaks a rule of the contour. Nothing is asked."""


def sha(value) -> str:
    text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()


def load(path: Path) -> list[dict]:
    return [json.loads(x) for x in Path(path).read_text(encoding="utf-8").splitlines() if x.strip()]


def full_day(value) -> str | None:
    try:
        return value if isinstance(value, str) and date.fromisoformat(value).isoformat() == value else None
    except ValueError:
        return None


def first_day(value) -> str | None:
    """The earliest day that a date of the form 2025, 2025-03 or 2025-03-14 can mean."""
    return full_day(value + {4: "-01-01", 7: "-01"}.get(len(value), "")) if isinstance(value, str) else None


# ---- what may be asked

def refusal(case: dict) -> str | None:
    """Why the card may not be asked, or None. The reason is written down; the point is not dropped in silence."""
    if set(case) - {"code", "card", "card_version", "basis", "first_result", "identity", "masked", "reworded"}:
        return "foreign_field"                                            # a label or a pair does not belong in this file
    seen, result = full_day((case.get("basis") or {}).get("date")), first_day(case.get("first_result"))
    if not seen:
        return "undated_card"
    if not result:
        return "no_date_of_first_result"
    if not seen < result:
        return "card_not_before_first_result"
    text = json.dumps([case["card"], case.get("masked"), case.get("reworded")], ensure_ascii=False)
    if NUMBER.search(text) or LINK.search(text):
        return "identifier_in_card"
    return None


def load_cases(path: Path) -> list[dict]:
    cases = load(path)
    if twice := [c for c, n in Counter(x["code"] for x in cases).items() if n > 1]:
        raise Refused(f"cards given twice: {sorted(twice)[:5]}")
    return cases


# ---- what the graph says, asked before any model call and kept in a file

def cleaned(name: str) -> list[str]:
    """What is tested, out of the label of an arm: without the words for the arm, without the control given with it. A combination comes first whole, then in parts.
    Nothing is left of a label that says only "Study Group"."""
    parts, name = [], re.sub(r"^\((.*)\)$", r"\1", ARM.sub("", name.strip()))
    for p in re.split(r"\s+(?:\+|plus)\s+|(?<=\w)\+(?=[a-z])", re.sub(r"\s+(?:or|and|with|in)\s+(?:matching |matched )?(?:placebo|sham|usual care|treatment as usual|standard (?:of )?care|normal saline)$", "", name.strip(), flags=re.I), flags=re.I):
        old = None
        while p != old:
            old, p = p, ARM.sub("", p.strip(" ,;:")).strip()
            if p.startswith("(") and p.endswith(")") and p.count("(") == 1:
                p = p[1:-1]
        if p and not CONTROL.search(p) and p.casefold() != "therapy" and any(w not in EMPTY and len(w) > 1 and not w.isdigit() for w in re.findall(r"\w+", p.casefold())):
            parts.append(p)
    return list(dict.fromkeys([" + ".join(parts), *parts])) if parts else []


def tested_names(card: dict) -> list[str]:
    """The names to ask for: the label of the tested arm, then what this arm gets and the comparator arm does not. Without arms in the card, all its interventions."""
    pair, arms = card.get("comparison") or {}, card.get("arms") or []
    fold = lambda names: {x.casefold() for n in names if n for x in [n, *cleaned(n)]}      # noqa: E731
    of = {side: [n for a in arms if a.get("label") and pair.get(side) and a["label"].casefold() == pair[side].casefold() for n in a.get("interventions") or []] for side in ("tested", "comparator")}
    background = fold([pair.get("comparator"), *of["comparator"]])
    every = [i.get("name") for i in card.get("interventions") or []]
    for mine, out in ((of["tested"] or every, background), (every, background), (every, frozenset())):      # arms that differ only in dose or time have no name of their own
        found = [x for n in [pair.get("tested"), *mine] if n and n.casefold() not in out for x in cleaned(n) if x.casefold() not in out]
        if found:
            break
    first = {}
    for x in found:
        first.setdefault(x.casefold(), x)
    return list(first.values())[:NAMES]


def literature_query(card: dict) -> str:
    """One question for Tier 0: what is tested, in whom, measured by what. Of two spellings of one name the first is enough."""
    names = []
    for x in tested_names(card):
        if not any(x.casefold() in y.casefold() or y.casefold() in x.casefold() for y in names):
            names.append(x)
    return "; ".join(x for x in [*names[:2], *((card.get("population") or {}).get("conditions") or [])[:3], (card.get("target_outcome") or {}).get("measure")] if x)


def ask_part(case: dict, k, part: str) -> dict:
    """The draft plan of calls for one card: accepted rows of the graph about the tested interventions, or the nearest articles of Tier 0.
    A row that the service does not call evidence stops the part: a service without that mark gives waiting and held rows among the others."""
    items, calls = {}, []

    def call(tool, **args):
        value = k.call(tool, **args)["answer"]
        calls.append(dict(tool=tool, args=args))
        return value
    if part == "rows":
        for name in tested_names(case["card"]):
            got = call("search_rows", intervention=name, limit=ROWS)
            calls[-1]["not_accepted"] = (got.get("search_layer") or {}).get("rows")      # read and not shown: an empty answer is not an empty graph
            for r in got["rows"]:
                if not contract.is_evidence(r):
                    raise Refused(f"the service gave a row that is not evidence: admission {r.get('admission')}")
                items.setdefault(r["key"], {**{f: r.get(f) for f in ("title", "intervention", "against", "outcome", "shows", "comparison", "quote", "pmid", "date", *contract.STANDING)}, "kind": "row"})
    else:
        got = call("search_literature", query=literature_query(case["card"]), limit=LITERATURE)
        if got["status"] != "searched":
            raise Refused("literature: " + got["status"])                 # a part that is not on this machine is not an empty answer
        for r in got["articles"]:
            items.setdefault(r.get("pmid") or r.get("doi"), dict(kind="article", title=r["title"], pmid=r.get("pmid"), doi=r.get("doi"), date=r["date"]))
    return dict(calls=calls, items=list(items.values()))


def later(day: str | None, as_of: str) -> bool:
    """A date that does not prove that the article precedes `as_of`: later, missing, or a year or month that is not over by then."""
    if not isinstance(day, str) or not re.fullmatch(r"\d{4}(-\d\d){0,2}", day):
        return True
    return day + {4: "-12-31", 7: "-31"}.get(len(day), "") > as_of


def context(cases: list[dict], connect, release: str, parts=("rows",)) -> list[dict]:
    """One row per part and card that may be asked, so that a failure of one part leaves the other whole. `connect(code, as_of, release)` opens the
    service for one card: it hides the trial of this card and what is linked to it, so no card may use the service of another. What it gives
    must be dated before the day of the card."""
    if not parts or set(parts) - set(PARTS):
        raise Refused(f"parts are {PARTS}")
    if why := contract.of(cases)[1]:
        raise Refused(why)
    out = []
    for c in sorted((c for c in cases if not refusal(c)), key=lambda c: (c["basis"]["date"], c["code"])):
        day = c["basis"]["date"]
        eve = (date.fromisoformat(day) - timedelta(days=1)).isoformat()
        put = lambda part, row: out.append(dict(code=c["code"], part=part, as_of=day, release=release, card_sha256=sha(c["card"]), **row))      # noqa: B023, E731
        failed = lambda e: dict(status="error", error=f"{type(e).__name__}: {e}"[:300], calls=[], items=[])                                    # noqa: E731
        try:
            service = connect(c["code"], day, release)
        except RuntimeError as e:                                          # the service refuses this card: the others go on
            for part in parts:
                put(part, failed(e))
            continue
        with service as k:
            if (k.as_of, k.release, k.forecast) != (day, release, c["code"]):
                raise Refused(f"the service answers for {k.release} on {k.as_of}, forecast {k.forecast}")
            for part in parts:
                try:
                    row = dict(status="ok", **ask_part(c, k, part))
                except (Refused, RuntimeError, KeyError, TypeError) as e:
                    row = failed(e)
                if bad := [x.get("pmid") or x.get("doi") for x in row["items"] if later(x["date"], eve)]:
                    row = dict(status="error", error=f"{len(bad)} items are not proved to be earlier than the card", calls=row["calls"], items=[])
                put(part, row)
    return [dict(r, seal=contract.seal(r)) for r in out]


def merged(rows: list[dict]) -> list[dict]:
    """What the parts of one arm give together. An article whose findings are listed is not listed again by its title."""
    read = {x["pmid"] for r in rows for x in r["items"] if x["kind"] == "row"}
    return [x for r in rows for x in r["items"] if x["kind"] == "row" or not x.get("pmid") or x["pmid"] not in read]


def context_text(items: list[dict]) -> str:
    """Without dates, numbers and links: they would tell the model when the card was made and where to look."""
    out = []
    for x in items:
        if x["kind"] == "row":
            out.append(f"- {x['title']} | {x['intervention']} vs {x.get('against') or 'not stated'} | {x['outcome']}: {x.get('shows') or 'not stated'}" + (f" | \"{x['quote']}\"" if x.get("quote") else ""))
        else:
            out.append(f"- {x['title']}")
    return re.sub(r"(?:https?:|www\.)\S+|\S+@\S+\.\w+", "[link]", NUMBER.sub("[number]", "\n".join(out)))


def precision(card: dict) -> dict | None:
    """What the planned enrolment can show, by the formula and the classes of the method (`precision_diagnostic`, hyparena/scoring/v3_extra.py)."""
    d, arms = card.get("design") or {}, max(2, len(card.get("arms") or []))
    n = d.get("planned_enrollment")
    if type(n) is not int or n < 4:
        return None
    paired = "crossover" in str(d.get("model")).lower()
    unit = n if paired else n // arms
    smallest = round(2.80 * (1 / math.sqrt(unit) if paired else math.sqrt(2 / unit)), 2)
    return dict(n=n, arms=arms, paired=paired, unit=unit, smallest=smallest, grade="high" if smallest <= .35 else "moderate" if smallest <= .65 else "coarse" if smallest <= 1 else "low")


def summary(card: dict, kind: str, levels: dict) -> str:
    """Eight fields: seven levels of the review and one number that code takes from the card. The words of `SAY` are all that a forecast sees of our method."""
    if kind == "neutral":
        last = f"number of groups of participants that are listed in the plan, with the comparator: {max(2, len(card.get('arms') or []))}"
    else:
        p = precision(card)
        last = f"true difference found with 80% power, {'each participant in every group' if p and p['paired'] else 'equal independent groups'}: " + (f"{p['smallest']:.2f} SD (precision {p['grade']})" if p else "not computable")
    return "\n".join([*(f"- {words_}: {levels[k].replace('_', ' ')}" for k, words_ in SAY[kind].items()), f"- {last}"])


def layout(value, name: str = "", level: int = 0) -> str:
    """The same strings without JSON: fields in the opposite order, lists in their own."""
    pad, title = "  " * level, name.replace("_", " ")
    if isinstance(value, dict):
        return "\n".join([*([f"{pad}{title}:"] if name else []), *(layout(v, k, level + bool(name)) for k, v in reversed(list(value.items())))])
    if isinstance(value, list):
        return "\n".join([f"{pad}{title}:", *(layout(v, f"{title} {i}" if isinstance(v, dict) else "", level + 1) for i, v in enumerate(value, 1))])
    return f"{pad}{title + ': ' if name else '- '}{value}"


def prompt(case: dict, variant: str, items: list[dict] = (), arm: str = "base", levels: dict | None = None) -> str:
    card = case[variant] if variant in ("masked", "reworded") else case["card"]
    plan = {} if variant == "only_identity" else {k: v for k, v in card.items() if k != "code"}
    if extra := {f: (case.get("identity") or {}).get(f) for f in VARIANTS[variant]}:
        plan = {"trial": extra, **plan}
    text = layout(plan) if variant == "layout" else json.dumps(plan, ensure_ascii=False, indent=1)
    if arm in PROBES:
        return render(*PROBES[arm], plan=text)
    if arm in FILL:
        return render(*FILL_TEMPLATE, plan=text, kind=FILL[arm])
    if arm in FIELDS and not levels:
        raise Refused(f"{arm}: no fields for this card")
    return render(*TEMPLATE, plan=text, context=context_text(items), fields=summary(card, FIELDS[arm], levels) if arm in FIELDS else "")


# ---- asking

class StandIn:
    """No model. The same prompt always gets the same answer, so that a second start can be compared with the first."""

    calls = 0

    def call(self, *, role, family, prompt, avoid=frozenset()):
        self.calls += 1
        p = int(sha(prompt)[:4], 16) / 0xFFFF
        if '"remembers"' in prompt:
            said = dict(remembers="no", direction=None, measure=None, estimate=None, low=None, high=None)
        elif '"recognised"' in prompt:
            said = dict(recognised="no", registry_id="", acronym="", title="", sponsor="")
        else:
            kind = next((k for k, levels in LEVELS.items() if f'"{next(iter(levels))}": ""' in prompt), None)
            said = {k: v[int(p * 997) % len(v)] for k, v in LEVELS[kind].items()} if kind else dict(probability=round(p, 2))
        text = json.dumps(said)
        return Reply(text=text, family=family, model_id="stand-in", tokens_in=estimate_tokens(prompt), tokens_out=estimate_tokens(text))


def one_object(text: str) -> dict:
    """The reply must be one JSON object. Only a code fence around it is forgiven; text around it, a second object or a repeated key is not."""
    def once(pairs):
        if len({k for k, _ in pairs}) != len(pairs):
            raise ValueError("a key is given twice")
        return dict(pairs)
    value = json.loads(re.sub(r"^```(?:json)?\s*\n(.*)\n```$", r"\1", text.strip(), flags=re.S), object_pairs_hook=once)
    if not isinstance(value, dict):
        raise ValueError("not an object")
    return value


def read_answer(text: str, arm: str = "base") -> dict:
    """The fixed parser. A forecast is one probability, the same in every arm; anything beside it in the object is ignored.
    The fields must all have a listed level: a summary with a hole would differ from the others in length."""
    v = one_object(text)
    if arm in FILL:
        if bad := [k for k, allowed in LEVELS[FILL[arm]].items() if v.get(k) not in allowed]:
            raise ValueError(f"no listed level: {', '.join(bad)}")
        return dict(fields={k: v[k] for k in LEVELS[FILL[arm]]})
    if arm == "recognise":
        if v.get("recognised") not in ("yes", "no"):
            raise ValueError("recognised: yes or no")
        return dict(recognised=v["recognised"], said={k: str(v.get(k) or "") for k in ("registry_id", "acronym", "title", "sponsor")})
    if arm == "recall":
        if v.get("remembers") not in ("yes", "no"):
            raise ValueError("remembers: yes or no")
        number = lambda x: float(x) if type(x) in (int, float) and math.isfinite(x) else None      # noqa: E731
        return dict(remembers=v["remembers"], direction=v.get("direction") if v.get("direction") in ("benefit", "no_benefit") else None, numbers={k: number(v.get(k)) for k in ("estimate", "low", "high")})
    p = v.get("probability")
    if type(p) not in (int, float) or not 0 <= p <= 1:
        raise ValueError(f"no probability in the answer: {str(p)[:40]}")
    return dict(probability=float(p))


def tasks(cases, arms, variants, repeats):
    """In an order that does not follow the file, so that a stopped run is not a run of one part."""
    every = [(c["code"], a, v, r) for c in cases for a in arms for v in variants for r in range(repeats)]
    return sorted(every, key=lambda t: sha("|".join(map(str, t))))


def read_rows(path: Path) -> list[dict]:
    """The saved answers. A last line cut by a crash is removed; a broken line elsewhere stops the program."""
    if not path.exists():
        return []
    lines, out = path.read_text(encoding="utf-8").split("\n"), []
    for i, x in enumerate(lines):
        if not x.strip():
            continue
        try:
            out.append(json.loads(x))
        except ValueError:
            if i != len(lines) - 1:
                raise Refused(f"{path}: line {i + 1} is broken") from None
            path.write_text("".join(y + "\n" for y in lines[:i]), encoding="utf-8")
    return out


def latest(rows: list[dict]) -> dict[tuple, dict]:
    return {(r["code"], r["arm"], r["variant"], r["repeat"]): r for r in rows}


def run(cases: list[dict], out: Path, *, arms=("base",), variants=("card",), repeats: int = 1, graph: list[dict] | None = None, release: str | None = None, fields: dict | None = None,
        client=None, model: dict | None = None, accept: tuple[str, ...] = ("stand-in",), workers: int = 1) -> dict:
    """Ask everything that has no answer yet. The manifest is fixed by the first start; a start with other inputs is refused."""
    if bad := [x for x in (*arms, *variants) if x not in (*ARMS, *VARIANTS)]:
        raise Refused(f"unknown: {bad}")
    client, given, need = client or StandIn(), {(g["code"], g["part"]): g for g in graph or []}, sorted({p for a in arms for p in ARMS[a]})
    if len(given) != len(graph or []):
        raise Refused("the context holds a card twice")
    given = {k: g for k, g in given.items() if k[1] in need}
    kinds = sorted({FIELDS[a] for a in arms if a in FIELDS})
    if kinds and not fields:
        raise Refused("these arms need the folder with the filled fields")
    if any(a in FIELDS or a in FILL for a in arms) and tuple(variants) != ("card",) or any(a in FILL for a in arms) and repeats != 1:
        raise Refused("fields are filled in once, from the card alone, and shown with the card alone")
    if kinds and fields["model"] != (model or {"model": "stand-in"}):
        raise Refused("the fields were filled in by another model")
    if need and (not release or {g["release"] for g in given.values()} != {release} or {p for _, p in given} != set(need)):
        raise Refused(f"these arms need a context with {need}, made on the release that is named")
    manifest = dict(
        contour="forecast-3", model=model or {"model": "stand-in"}, accept=sorted(accept), arms=list(arms), variants=list(variants), repeats=repeats,
        prompt={"/".join(x): sha((PROMPTS_DIR / x[0] / f"{x[1]}.j2").read_text(encoding="utf-8")) for x in sorted({FILL_TEMPLATE if a in FILL else PROBES.get(a, TEMPLATE) for a in arms})},
        code_sha256=sha(Path(__file__).read_text(encoding="utf-8")), cases=len(cases), cases_sha256=sha(sorted(cases, key=lambda c: c["code"])),
        card_versions=dict(sorted(Counter(c["card_version"] for c in cases).items())),
        context=dict(release=release, sha256={p: sha([g for k, g in sorted(given.items()) if k[1] == p]) for p in need}) if need else None,
        fields={k: fields["sha256"][k] for k in kinds} if kinds else None)
    out.mkdir(parents=True, exist_ok=True)
    place, path = out / "manifest.json", out / "forecasts.jsonl"
    manifest.update(contract.written(cases, variants, given))
    if place.exists():
        old = json.loads(place.read_text(encoding="utf-8"))
        if diff := sorted(k for k in {*old, *manifest} if old.get(k) != json.loads(json.dumps(manifest)).get(k)):
            raise Refused(f"{out} holds a run with other {', '.join(diff)}: take a new folder")
    elif path.exists():
        raise Refused(f"{path} has no manifest")
    elif fault := contract.start_fault(cases, manifest["model"], given):
        raise Refused(fault)
    else:
        place.write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    have, by = latest(read_rows(path)), {c["code"]: c for c in cases}
    why, stopped = {c["code"]: refusal(c) for c in cases}, None
    run_sha256 = contract.sha(json.loads(place.read_text(encoding="utf-8")))

    def prepared(key) -> tuple[dict, str | None]:
        """The row of a task and its prompt, or None when it is not to be asked."""
        code, arm, variant, repeat = key
        case, found = by[code], [given.get((code, p)) for p in ARMS[arm]]
        row = dict(code=code, arm=arm, variant=variant, repeat=repeat, attempt=have[key]["attempt"] + 1 if key in have else 1, card_version=case["card_version"],
                   card_sha256=sha(case["card"]), as_of=(case.get("basis") or {}).get("date"), at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
        skip = why[code] or next((f"no_{x}" for x in VARIANTS[variant] if not (case.get("identity") or {}).get(x)), None)
        if variant in ("masked", "reworded") and not skip and not case.get(variant):
            skip = f"no_{variant}_card"
        row["run_sha256"] = run_sha256
        if found and not skip:
            row["context"] = {p: dict(release=release, sha256=sha(g), status=g["status"], items=len(g["items"])) if g else None for p, g in zip(ARMS[arm], found)}
            if lost := [p for p, g in zip(ARMS[arm], found) if not g or g["status"] != "ok"]:
                skip = "no_context_" + "_".join(lost)                      # never a silent forecast without a part of the arm
            elif any((g["as_of"], g["card_sha256"]) != (row["as_of"], row["card_sha256"]) for g in found):
                raise Refused(f"{code}: the context was asked for another date or card")
        levels = fields["rows"].get((code, FIELDS[arm])) if arm in FIELDS else None
        if arm in FIELDS and not skip and not levels:
            skip = "no_fields"
        if skip:
            return dict(row, status="skipped", why=skip), None
        items = merged(found)
        text = prompt(case, variant, items, arm, levels)
        return dict(row, prompt_sha256=sha(text), items=len(items)), text

    def asked(task) -> tuple[dict, str | None]:
        """(row, why the run must stop). Every failure is written down as a failure."""
        row, text = task
        if text is None:
            return row, None
        try:
            reply = client.call(role=row["arm"] if row["arm"] in ASIDE else "forecast", family=(model or {}).get("family", "stand-in"), prompt=text)
            row.update(model_id=reply.model_id, tokens_in=reply.tokens_in, tokens_out=reply.tokens_out, seconds=round(reply.seconds, 1))
            if reply.error or not reply.text.strip():
                raise ValueError(reply.error or "empty answer")
            row["answer"] = reply.text
            if reply.model_id not in accept:
                raise ValueError(f"answered by another model: {reply.model_id}")
            row.update(status="ok", **read_answer(reply.text, row["arm"]))
        except Exception as e:  # noqa: BLE001
            row.update(status="error", why=f"{type(e).__name__}: {e}"[:300])
            if type(e).__name__ == "CallCapExceeded":
                return row, str(e)
        return row, None
    left = [k for k in tasks(cases, arms, variants, repeats) if k not in have or have[k]["status"] == "error" and have[k]["attempt"] < ATTEMPTS]
    with path.open("a", encoding="utf-8", newline="\n") as f, ThreadPoolExecutor(workers) as pool:
        for i in range(0, len(left), workers):
            keys = left[i:i + workers]
            for key, (row, stop) in zip(keys, pool.map(asked, [prepared(k) for k in keys])):
                if stop:
                    stopped = stop                                         # the point was not asked: it is left for the next start
                    continue
                f.write(json.dumps(row, ensure_ascii=False) + "\n")
                f.flush()
                have[key] = row
            if stopped:
                break
    every = tasks(cases, arms, variants, repeats)
    state = Counter(have[t]["status"] if t in have else "not_asked" for t in every)
    return dict(tasks=len(every), **state, why=dict(Counter(have[t]["why"] for t in every if t in have and have[t]["status"] == "skipped")), stopped=stopped)


def filled(cases: list[dict], folders: list[Path]) -> dict:
    """The levels of step 1, by card and kind, with the model that gave them and their hashes. Refused when a card or a row has changed since, and while a request
    of step 1 can still be asked: fields that come later would make another run of the forecasts."""
    manifest, rows = together(cases, folders)
    for d in folders:
        if fault := contract.stage_fault(json.loads((d / "manifest.json").read_text(encoding="utf-8")), read_rows(d / "forecasts.jsonl"), ATTEMPTS):
            raise Refused(f"{d}: {fault}")
    got = {(r["code"], FILL[r["arm"]]): r["fields"] for r in latest(rows).values() if r["arm"] in FILL and r["status"] == "ok"}
    if not got:
        raise Refused("no filled fields in these folders")
    return dict(model=manifest["model"], rows=got, sha256={k: sha([[c, v] for (c, kind), v in sorted(got.items()) if kind == k]) for k in LEVELS})


# ---- counting

def check_key(cases: list[dict], key: list[dict], cutoff: str) -> dict[str, dict]:
    """The parts and pairs of the key against the dates of the cards. Any doubt stops the count."""
    by, seen, pairs = {c["code"]: c for c in cases}, {}, defaultdict(list)
    for k in key:
        if k["code"] in seen:
            raise Refused(f"{k['code']} is in the key twice")
        if type(k["label"]) is not int or k["label"] not in (0, 1) or k["part"] not in ("late", "early"):
            raise Refused(f"{k['code']}: label or part")
        seen[k["code"]] = k
        pairs[k["pair"]].append(k)
        if k["code"] in by:
            day = first_day(by[k["code"]].get("first_result"))
            if day and (k["part"] == "late") != (day >= LATE_FROM):
                raise Refused(f"{k['code']}: called {k['part']}, first result {day}")
            if day and k["part"] == "late" and day <= cutoff:
                raise Refused(f"{k['code']}: called late, but the model may know results up to {cutoff}")
    for p, two in pairs.items():
        if sorted(x["label"] for x in two) != [0, 1] or len({x["part"] for x in two}) != 1:
            raise Refused(f"pair {p}: a pair is one benefit and one no-benefit of the same part")
    return seen


def interval(values: list[float], draws: int, seed: int = 0) -> list[float] | None:
    """95 % by drawing whole pairs. Fewer than 10 pairs give no interval."""
    if len(values) < 10:
        return None
    rng = random.Random(seed)
    means = sorted(sum(rng.choices(values, k=len(values))) / len(values) for _ in range(draws))
    return [round(means[int(.025 * draws)], 4), round(means[int(.975 * draws) - 1], 4)]


def verdict(value: dict, two: dict) -> float:
    """1 when the point with benefit got the higher probability, 0 when the lower, a half when equal."""
    one, zero = value[two[1]], value[two[0]]
    return 1.0 if one > zero else .5 if one == zero else 0.0


def measures(one, zero) -> dict:
    """AUROC, balanced accuracy at one half and Brier score of the points with benefit (`one`) and without (`zero`); the last axis holds the points."""
    one, zero = np.asarray(one, float), np.asarray(zero, float)
    a, b = one[..., :, None], zero[..., None, :]
    right = lambda x, up: (x > .5 if up else x < .5).mean(-1) + (x == .5).mean(-1) / 2      # noqa: E731
    return dict(auroc=(a > b).mean((-1, -2)) + (a == b).mean((-1, -2)) / 2, balanced_accuracy=(right(one, True) + right(zero, False)) / 2, brier=(((1 - one) ** 2).mean(-1) + (zero ** 2).mean(-1)) / 2)


def resampled(value: dict, pairs: dict, draws: int) -> dict:
    """The measures on `draws` samples of whole pairs. The same seed gives the same pairs to every run, so two runs on the same pairs may be subtracted."""
    pick = np.random.default_rng(0).integers(0, len(pairs), (draws, len(pairs)))
    one, zero = (np.array([value[t[i]] for t in pairs.values()]) for i in (1, 0))
    parts = [measures(one[p], zero[p]) for p in np.array_split(pick, max(1, draws // 250))]
    return {k: np.concatenate([p[k] for p in parts]) for k in parts[0]}


def middle(sample) -> list[float]:
    return [round(float(x), 4) for x in np.quantile(sample, [.025, .975])]


def calibration(one: list[float], zero: list[float]) -> dict:
    """Said against seen. Half of the points have benefit by the design of the benchmark, so the level says how the model stands to this half, not to real trials."""
    p, y = np.array([*one, *zero], float), np.array([1] * len(one) + [0] * len(zero))
    box = np.minimum((p * 5).astype(int), 4)
    bins = [dict(said=f"{i / 5:.1f}-{(i + 1) / 5:.1f}", points=int((box == i).sum()), mean_said=round(float(p[box == i].mean()), 3), seen=round(float(y[box == i].mean()), 3)) for i in range(5) if (box == i).any()]
    x, w = np.log(np.clip(p, .01, .99) / (1 - np.clip(p, .01, .99))), np.zeros(2)
    X = np.stack([np.ones_like(x), x], 1)
    for _ in range(50):                                                   # logistic fit; a small ridge keeps it finite when the points are separated
        q = 1 / (1 + np.exp(-X @ w))
        w = w + np.linalg.solve((X * (q * (1 - q))[:, None]).T @ X + 1e-3 * np.eye(2), X.T @ (y - q) - 1e-3 * w)
    return dict(mean_said=round(float(p.mean()), 4), seen=round(float(y.mean()), 4), expected_error=round(sum(b["points"] * abs(b["mean_said"] - b["seen"]) for b in bins) / len(p), 4),
                intercept=round(float(w[0]), 3), slope=round(float(w[1]), 3), bins=bins)


def accuracy(value: dict, pairs: dict, draws: int) -> dict:
    won, one, zero = [verdict(value, t) for t in pairs.values()], [value[t[1]] for t in pairs.values()], [value[t[0]] for t in pairs.values()]
    if not won:
        return dict(pairs=0, pairs_right=None, interval=None, ties=0, auroc=None, balanced_accuracy=None, brier=None, intervals=None, calibration=None)
    return dict(pairs=len(won), pairs_right=round(sum(won) / len(won), 4), interval=interval(won, draws), ties=won.count(.5), **{k: round(float(v), 4) for k, v in measures(one, zero).items()},
                intervals={k: middle(v) for k, v in resampled(value, pairs, draws).items()} if len(won) >= 10 else None, calibration=calibration(one, zero))


def difference(x: dict, y: dict, pairs: dict, draws: int) -> dict:
    d = [verdict(y, t) - verdict(x, t) for t in pairs.values()]
    out = dict(pairs=len(d), difference=round(sum(d) / len(d), 4) if d else None, interval=interval(d, draws), better=sum(v > 0 for v in d), worse=sum(v < 0 for v in d), same=sum(v == 0 for v in d))
    if d:
        a, b = (measures([v[t[1]] for t in pairs.values()], [v[t[0]] for t in pairs.values()]) for v in (x, y))
        many = [resampled(v, pairs, draws) for v in (x, y)] if len(d) >= 10 else None
        out["measures"] = {k: dict(difference=round(float(b[k] - a[k]), 4), interval=middle(many[1][k] - many[0][k]) if many else None) for k in a}
    return out


def memory(value: dict, early: dict, late: dict, draws: int) -> dict:
    """What an added name changes in the early points beyond what it changes in the late ones. In the late points it cannot bring back a result, only
    knowledge about the field and the sponsor. The two parts hold other trials, so a rest is a sign of memory and not its measure."""
    out = {}
    for x in value:
        if x[0] != "base" or x[1] == "card" or ("base", "card") not in value:
            continue
        gain, many = {}, {}
        for part, pairs in (("early", early), ("late", late)):
            both = {p: t for p, t in pairs.items() if all(c in value[r] for c in t.values() for r in (x, ("base", "card")))}
            if len(both) < 10:
                break
            of = lambda r: measures([value[r][t[1]] for t in both.values()], [value[r][t[0]] for t in both.values()])["auroc"]      # noqa: B023, E731
            gain[part], many[part] = float(of(x) - of(("base", "card"))), resampled(value[x], both, draws)["auroc"] - resampled(value["base", "card"], both, draws)["auroc"]
        if len(gain) == 2:
            late_too = np.random.default_rng(1).permutation(many["late"])      # the parts are drawn independently
            out[x[1]] = dict(auroc_gain_early=round(gain["early"], 4), auroc_gain_late=round(gain["late"], 4), early_beyond_late=round(gain["early"] - gain["late"], 4), interval=middle(many["early"] - late_too))
    return out


def score(cases: list[dict], key: list[dict], rows: list[dict], *, repeats: int, cutoff: str, draws: int = 2000, drop=frozenset(), only=None) -> dict:
    """Pairs with a point in the run, or only those named in `only`. Late and early apart. A point answered in only some of its repeats is missing.
    Some early results came out after the cutoff of the model: `early_before_cutoff` is the early part without their pairs, and memory is judged on it.

    `runs`          every run on its own pairs, with what is missing; runs with other pairs are not to be compared here
    `common_pairs`  the arms of the forecast on the pairs that all of them have: the table of the ablation
    `coverage`      for how many pairs the arm had anything to show; it says nothing of the forecast
    `differences`   on the pairs that both runs have: as asked; with a prompt that did not change given one answer, that of the first run; and split into
                    pairs whose prompt changed (the effect of the source) and did not (the noise of the model)
    """
    point, answers, prompts, items = check_key(cases, key, cutoff), defaultdict(dict), defaultdict(dict), defaultdict(dict)
    rows = [r for r in rows if r["arm"] not in ASIDE]
    for (code, arm, variant, repeat), r in latest(rows).items():
        if r["status"] == "ok":
            answers[arm, variant][code, repeat] = r["probability"]
            prompts[arm, variant][code], items[arm, variant][code] = r["prompt_sha256"], r["items"]
    runs = sorted({(r["arm"], r["variant"]) for r in rows})
    value = {x: {c: sum(answers[x][c, i] for i in range(repeats)) / repeats for c in point if all((c, i) in answers[x] for i in range(repeats))} for x in runs}
    pairs, asked = defaultdict(dict), {r["code"] for r in rows}
    for k in point.values():
        pairs[k["part"], k["pair"]][k["label"]] = k["code"]
    pairs = {p: two for p, two in pairs.items() if asked & set(two.values()) and not drop & set(two.values()) and (only is None or p[1] in only)}
    compared = [(x, y) for x in runs for y in runs if (x[0], y[0]) in ABLATIONS and x[1] == y[1] or x[1] == "card" != y[1] and x[0] == y[0]]
    out, first = {}, {c["code"]: first_day(c.get("first_result")) or "" for c in cases}
    parts = {part: {p: two for (q, p), two in sorted(pairs.items(), key=str) if q == part} for part in ("late", "early")}
    before = {p: t for p, t in parts["early"].items() if all(first.get(c, "") <= cutoff for c in t.values())}
    if len(before) != len(parts["early"]):
        parts["early_before_cutoff"] = before
    for part, mine in parts.items():
        full = {x: {p: t for p, t in mine.items() if t[0] in value[x] and t[1] in value[x]} for x in runs}
        about, differ, cover = {}, {}, {}
        for x in runs:
            lost = [c for p, t in mine.items() if p not in full[x] for c in t.values() if c not in value[x]]
            about["/".join(x)] = dict(asked=len(mine), points_missing=dict(benefit=sum(point[c]["label"] for c in lost), no_benefit=sum(1 - point[c]["label"] for c in lost)), **accuracy(value[x], full[x], draws))
            if x[1] == "card" and x[0] != "base":
                n = [sum(bool(items[x].get(c)) for c in t.values()) for t in full[x].values()]
                cover[x[0]] = dict(pairs=len(n), both_points=n.count(2), one_point=n.count(1), nothing=n.count(0),
                                   points=dict(benefit=sum(bool(items[x].get(t[1])) for t in full[x].values()), no_benefit=sum(bool(items[x].get(t[0])) for t in full[x].values())))
        arms = [x for x in runs if x[1] == "card"]
        common = {p: t for p, t in mine.items() if all(p in full[x] for x in arms)}
        for x, y in compared:
            both, moved = {p: t for p, t in full[x].items() if p in full[y]}, {}
            for p, t in both.items():
                moved[p] = any(prompts[x][c] != prompts[y][c] for c in t.values())
            one_answer = {c: value[x][c] if c in value[x] and prompts[x].get(c) == prompts[y].get(c) else v for c, v in value[y].items()}
            differ[f"{'/'.join(y)} minus {'/'.join(x)}"] = dict(
                as_asked=difference(value[x], value[y], both, draws), one_answer_per_prompt=difference(value[x], one_answer, both, draws),
                prompt_changed=difference(value[x], value[y], {p: t for p, t in both.items() if moved[p]}, draws),
                prompt_the_same=difference(value[x], value[y], {p: t for p, t in both.items() if not moved[p]}, draws))
        out[part] = dict(meaning="forecast" if part == "late" else "control of memorisation, not a forecast", runs=about,
                         common_pairs={x[0]: accuracy(value[x], common, draws) for x in arms}, coverage=cover, differences=differ)
    if found := memory(value, before, parts["late"], draws):
        out["memory"] = found
    return out


# ---- what the model remembers, asked apart from the forecasts

def words(text) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", str(text or "").casefold()) if len(w) > 3}


def same_number(x: float | None, truth: float | None) -> bool:
    """Equal at the decimals of the rougher one, whatever the sign: a difference may be told from either side."""
    if x is None or truth is None:
        return False
    decimals = lambda v: len(f"{abs(v):.6f}".rstrip("0").split(".")[1])      # noqa: E731
    d = min(decimals(x), decimals(truth))
    return abs(abs(x) - abs(truth)) <= .5 * 10 ** -d + 1e-9


def recalled(said: dict, truth: dict) -> bool:
    """The estimate and at least one end of the interval."""
    return same_number(said.get("estimate"), truth.get("estimate")) and (same_number(said.get("low"), truth.get("low")) or same_number(said.get("high"), truth.get("high")))


def proof(row: dict, case: dict, truth: dict | None) -> dict:
    """What the answer proves, whatever the model says of itself."""
    who = case.get("identity") or {}
    if row["arm"] == "recognise":
        said, a, b = row["said"], words(row["said"]["title"]), words(who.get("title"))
        digits = lambda v: re.sub(r"\D", "", str(v or "")).lstrip("0")      # noqa: E731
        return dict(says=row["recognised"] == "yes", number=bool(digits(said["registry_id"])) and digits(said["registry_id"]) == digits(who.get("registry_id")), title=bool(a and b) and len(a & b) / len(a | b) >= .6,
                    sponsor=bool(words(said["sponsor"]) & words(who.get("sponsor"))))
    return dict(says=row["remembers"] == "yes", numbers=bool(truth) and recalled(row["numbers"], truth))


def probes(cases: list[dict], key: list[dict], rows: list[dict], numbers: list[dict], cutoff: str) -> tuple[dict, set[str]]:
    """(counts by probe and part, codes that the model was proved to know). The late part is the control: no result can be remembered there, so what is
    found in it is chance, or shows that the model knows more than its stated cutoff. `numbers_by_chance` compares each answer with the results of all other trials."""
    point, by, truth = check_key(cases, key, cutoff), {c["code"]: c for c in cases}, {n["code"]: n for n in numbers}
    out, known = {}, set()
    for (code, arm, variant, _), r in sorted(latest(rows).items()):
        if arm not in PROBES or r["status"] != "ok" or code not in point:
            continue
        part = "late" if point[code]["part"] == "late" else "early_before_cutoff" if (first_day(by[code]["first_result"]) or "") <= cutoff else "early_after_cutoff"
        cell = out.setdefault(f"{arm}/{variant}", {}).setdefault(part, Counter())
        got = proof(r, by[code], truth.get(code))
        cell["asked"] += 1
        cell.update({k: int(v) for k, v in got.items()})
        if arm == "recall":
            cell["with_a_known_number"] += code in truth
            cell["direction_given"] += r["direction"] is not None
            cell["direction_right"] += r["direction"] == ("benefit" if point[code]["label"] else "no_benefit")
            others = [t for c, t in truth.items() if c != code]
            cell["numbers_by_chance"] += sum(recalled(r["numbers"], t) for t in others) / max(1, len(others))
        if got.get("number") or got.get("title") or got.get("numbers"):
            known.add(code)
    return {k: {p: {n: round(x, 3) for n, x in c.items()} for p, c in v.items()} for k, v in out.items()}, known


def spread(rows: list[dict], key: list[dict]) -> dict:
    """The noise of the model: how far the repeats of one request lie from each other, and how often two repeats order a pair in another way."""
    got, pairs, out = defaultdict(dict), defaultdict(dict), {}
    for (code, arm, variant, repeat), r in latest(rows).items():
        if r["status"] == "ok" and "probability" in r:
            got[arm, variant, repeat][code] = r["probability"]
    for k in key:
        pairs[k["pair"]][k["label"]] = k["code"]
    for run_ in sorted({x[:2] for x in got}):
        mine = [v for x, v in sorted(got.items()) if x[:2] == run_]
        if len(mine) > 1:
            both = set.intersection(*(set(v) for v in mine))
            full = [t for t in pairs.values() if set(t.values()) <= both]
            out["/".join(run_)] = dict(points=len(both), mean_sd=round(float(np.mean([np.std([v[c] for v in mine], ddof=1) for c in both])), 4) if both else None,
                                       pairs_ordered_otherwise=round(sum(len({verdict(v, t) for v in mine}) > 1 for t in full) / len(full), 4) if full else None)
    return out


# ---- what a plan costs

def estimate(cases: list[dict], plan: dict) -> dict:
    """Requests, tokens and money of the runs of a plan. The input is counted on the real prompts; the output is an assumption of the plan until the technical check."""
    price, out, total = plan["price"], [], Counter()
    good = [c for c in cases if not refusal(c)]
    for b in plan["runs"]:
        mine = [c for c in good if b.get("part", "all") in ("all", "late" if first_day(c["first_result"]) >= LATE_FROM else "early")]
        if b.get("cards"):
            mine = mine[:b["cards"]]
        row = Counter()
        for c, arm, variant in ((c, a, v) for c in mine for a in b["arms"] for v in b["variants"]):
            if any(not (c.get("identity") or {}).get(f) for f in VARIANTS[variant]):
                continue
            shown = {**c, variant: c.get(variant) or c["card"]} if variant in ("masked", "reworded") else c
            row["requests"] += b["repeats"]
            row["tokens_in"] += b["repeats"] * (estimate_tokens(prompt(shown, variant, arm=arm, levels={k: v[0] for k, v in LEVELS[FIELDS[arm]].items()} if arm in FIELDS else None)) + (plan["context_tokens"] if ARMS[arm] else 0))
        for k, tokens in plan["output_tokens"].items():
            row[f"usd_{k}"] = (row["tokens_in"] * price["in"] + row["requests"] * tokens * price["out"]) / 1e6
        total.update(row)
        out.append(dict(name=b["name"], stage=b["stage"], **{k: round(v, 1) for k, v in row.items()}))
    stages = {s: {k: round(sum(r[k] for r in out if r["stage"] == s), 1) for k in total} for s in dict.fromkeys(r["stage"] for r in out)}
    return dict(runs=out, stages=stages, total={k: round(v, 1) for k, v in total.items()})


def together(cases: list[dict], folders: list[Path]) -> tuple[dict, list[dict]]:
    """Several runs as one: the stages of a plan are asked at different times. Another model, number of repeats, prompt or card, or a request answered twice, is refused,
    and so is a folder that is not what its manifest says (hyparena/system/forecast_contract.py)."""
    card, prompts, seen, out, first = {c["code"]: sha(c["card"]) for c in cases}, {}, {}, [], None
    for d in folders:
        m = json.loads((d / "manifest.json").read_text(encoding="utf-8"))
        first = first or m
        if diff := [k for k in ("contour", "model", "repeats") if m[k] != first[k]] + [k for k, v in m["prompt"].items() if prompts.setdefault(k, v) != v]:
            raise Refused(f"{d}: another {', '.join(diff)}")
        rows = read_rows(d / "forecasts.jsonl")
        if bad := [r["code"] for r in rows if r["card_sha256"] != card.get(r["code"])]:
            raise Refused(f"{d}: other cards: {bad[:5]}")
        if m.get("benchmark") != first.get("benchmark"):
            raise Refused(f"{d}: another benchmark")
        if fault := contract.run_fault(m, rows, cases, ATTEMPTS, ARMS):
            raise Refused(f"{d}: {fault}")
        if twice := [k for k in latest(rows) if seen.setdefault(k, d) != d]:
            raise Refused(f"{d}: asked also in {seen[twice[0]]}: {twice[0]}")
        out += rows
    return first, out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = {n: sub.add_parser(n) for n in ("check", "context", "run", "score", "estimate")}
    for x in p.values():
        x.add_argument("--cases", type=Path, required=True)
    for n in ("context", "run"):
        p[n].add_argument("--release", required=n == "context")
        p[n].add_argument("--out", type=Path, required=True)
    p["context"].add_argument("--parts", default="rows", help="rows,literature")
    p["run"].add_argument("--context", type=Path, nargs="+", help="one file, or one for each part")
    p["run"].add_argument("--fields", type=Path, nargs="+", help="folders of step 1, for the arms with a summary")
    p["run"].add_argument("--arms", default="base", help=",".join(ARMS))
    p["run"].add_argument("--variants", default="card")
    p["run"].add_argument("--repeats", type=int, default=1)
    p["run"].add_argument("--codes", type=Path, help="a file with the codes of a small run")
    p["run"].add_argument("--workers", type=int, default=1, help="requests in flight at once")
    p["run"].add_argument("--config", help="a config with one model; a paid one needs ALLOW_PAID=1 and --max-usd")
    p["run"].add_argument("--max-usd", type=float)
    p["run"].add_argument("--accept", default="", help="names under which the service may report the model")
    p["score"].add_argument("--key", type=Path, required=True)
    p["score"].add_argument("--run", type=Path, nargs="+", required=True, help="one run, or several with the same model, repeats, prompts and cards")
    p["score"].add_argument("--probes", type=Path, nargs="+", default=[], help="runs with recognise and recall: what it proves to be known is counted, and its pairs are left out in a second table")
    p["score"].add_argument("--numbers", type=Path, help="the reported results, to count what is recalled")
    p["score"].add_argument("--sets", type=Path, help="named lists of pairs for the sensitivity tables")
    p["estimate"].add_argument("--plan", type=Path, required=True)
    p["score"].add_argument("--cutoff", default="2024-09-30", help="up to this day the model may know results")
    a = ap.parse_args(argv)
    cases = load_cases(a.cases)
    if a.cmd == "check":
        value = dict(cards=len(cases), may_be_asked=sum(not refusal(c) for c in cases), refused=dict(Counter(filter(None, map(refusal, cases)))),
                     dates=len({c["basis"]["date"] for c in cases if not refusal(c)}), identity_missing={f: sum(not (c.get("identity") or {}).get(f) for c in cases) for f in IDENTITY},
                     tokens_per_card=sum(estimate_tokens(prompt(c, "card")) for c in cases) // max(1, len(cases)))
    elif a.cmd == "context":
        from hyparena.search.knowledge import Knowledge
        rows = context(cases, lambda code, day, release: Knowledge(day, release, forecast=code), a.release, tuple(a.parts.split(",")))
        a.out.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8", newline="\n")
        value = {p: dict(cards=len(mine), status=dict(Counter(r["status"] for r in mine)), with_findings=sum(bool(r["items"]) for r in mine))
                 for p in a.parts.split(",") for mine in [[r for r in rows if r["part"] == p]]}
    elif a.cmd == "run":
        fields = filled(cases, a.fields) if a.fields else None      # before --codes: step 1 may hold more cards than are asked now
        if a.codes:
            want = set(a.codes.read_text().split())
            if lost := want - {c["code"] for c in cases}:
                raise SystemExit(f"no such cards: {sorted(lost)[:5]}")
            cases = [c for c in cases if c["code"] in want]
        client = model = None
        accept = ("stand-in",)
        if a.config:
            from hyparena.llm.providers import active_specs, build_client, load_config
            cfg = load_config(a.config)
            spec = active_specs(cfg)
            if len(spec) != 1:
                raise SystemExit("the config must hold one model: another one must never answer in its place")
            if spec[0].tier == "paid" and not a.max_usd:
                raise SystemExit("a paid model needs --max-usd")
            client = build_client(a.config, max_usd=a.max_usd)[0]
            gen = {k: v for k, v in {**cfg.generation, **(spec[0].generation or {})}.items() if v is not None}
            model = dict(family=spec[0].family, provider=spec[0].provider, model=spec[0].model, generation=gen)
            accept = tuple({spec[0].model, *filter(None, a.accept.split(","))})
        value = run(cases, a.out, arms=tuple(a.arms.split(",")), variants=tuple(a.variants.split(",")), repeats=a.repeats, release=a.release,
                    graph=[g for p in a.context or [] for g in load(p)] or None, fields=fields, client=client, model=model, accept=accept, workers=a.workers)
    elif a.cmd == "estimate":
        import yaml
        value = estimate(cases, yaml.safe_load(a.plan.read_text(encoding="utf-8")))
    else:
        if fault := (found := contract.of(cases))[1] or contract.files_fault(found[0], cases, key=a.key, sets=a.sets, numbers=a.numbers):
            raise Refused(fault)
        manifest, rows = together(cases, a.run)
        for d in dict.fromkeys([*a.run, *a.probes]):
            if fault := contract.stage_fault(together(cases, [d])[0], read_rows(d / "forecasts.jsonl"), ATTEMPTS):
                raise Refused(f"{d}: {fault}")
        if other := [str(d) for d in a.probes if together(cases, [d])[0]["model"] != manifest["model"]]:
            raise Refused(f"the probes were asked of another model: {other}")
        sheet, numbers = load(a.key), load(a.numbers) if a.numbers else []
        count = lambda **kw: score(cases, sheet, rows, repeats=manifest["repeats"], cutoff=a.cutoff, **kw)      # noqa: E731
        value = dict(runs=[str(x) for x in a.run], model=manifest["model"])
        if any(r["arm"] not in ASIDE for r in rows):
            value.update(count(), spread=spread(rows, sheet))
            value["sets"] = {n: {part: {k: v[k] for k in ("runs", "differences")} for part, v in count(only=frozenset(pairs)).items() if part != "memory"} for n, pairs in json.loads(a.sets.read_text()).items()} if a.sets else None
        asked = [*rows, *(r for d in a.probes for r in read_rows(d / "forecasts.jsonl"))]
        if any(r["arm"] in PROBES for r in asked):
            value["probes"], knew = probes(cases, sheet, asked, numbers, a.cutoff)
            if knew and any(r["arm"] not in ASIDE for r in rows):
                value["without_points_that_the_model_is_proved_to_know"] = dict(points=len(knew), **count(drop=frozenset(knew)))
        value["counted_on"] = contract.about(manifest, cases, sheet, rows)
    print(json.dumps(value, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
