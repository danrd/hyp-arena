"""Forecasts of registered trials from cards: the same card alone, with the graph, with Tier 0, with both, and with identifying fields added.

    python -m hyparena.system.forecast check    --cases CASES                                        # what may be asked, and why the rest may not
    python -m hyparena.system.forecast context  --cases CASES --release ID --parts rows,literature --out CONTEXT      # what the graph and Tier 0 give for each card; KNOWLEDGE_CMD
    python -m hyparena.system.forecast run      --cases CASES --context CONTEXT --out DIR --arms base,graph,tier0,graph_tier0 --variants card,with_title [--config C]
    python -m hyparena.system.forecast score    --cases CASES --key KEY --run DIR

Two files, so that the program that asks never holds the answers:
    CASES  {code, card, card_version, basis: {kind, date}, first_result, identity: {title, sponsor, registry_id}, masked}
    KEY    {code, label: 0|1, pair, part: late|early}

- The model sees the card, what the arm adds and what the variant adds. No date, code, part or pair is ever in a prompt.
- `basis.date` is the day of the registry snapshot or protocol that the card was made from. It must be earlier than the first result, and it is the
  date before which the graph is asked. A card without that day is not asked. Every card gets a service of its own, named by its code:
  the service hides the trial of this card and what is linked to it (docs/spec/knowledge-system.md, 5.6).
- The arms are ablations: they differ only in the parts of the context (`ARMS`). Every part is asked once per card, kept as a row of its own and
  handed unchanged to each arm that uses it. An arm whose part failed is not asked; the other arms are.
- The variants with identity are controls of memorisation, not forecasts. `card` is the forecast. `masked` is the card without calendar years and
  places (`masked` of CASES); a card that has none there is asked in the same words.
- Finding nothing leaves the prompt of `base` word for word. The count shows such points apart: they say nothing of the source.
- A failed or unreadable answer is an error. It is asked again by a second start and is never a probability.
- Late and early points are never pooled. A pair counts only when both of its points are answered.

Without --config the answers come from a stand-in that calls no model. The prompt and the way the context enters are drafts (docs/spec/forecast-contour.md).
"""
from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import random
import re

from hyparena.llm.client import Reply, estimate_tokens
from hyparena.llm.prompts import PROMPTS_DIR, render
from hyparena.llm.structured import parse_json
from hyparena.system.backtest import auc

TEMPLATE = ("forecast_card", "v0")
ARMS = {"base": (), "graph": ("rows",), "tier0": ("literature",), "graph_tier0": ("rows", "literature")}
PARTS = ("rows", "literature")
ABLATIONS = (("base", "graph"), ("base", "tier0"), ("base", "graph_tier0"), ("graph", "graph_tier0"), ("tier0", "graph_tier0"))
IDENTITY = ("title", "sponsor", "registry_id")
VARIANTS = {"card": (), "with_title": ("title",), "with_all": IDENTITY, "all_but_title": ("sponsor", "registry_id"),
            "all_but_sponsor": ("title", "registry_id"), "all_but_id": ("title", "sponsor"), "masked": ()}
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
    if set(case) - {"code", "card", "card_version", "basis", "first_result", "identity", "masked"}:
        return "foreign_field"                                            # a label or a pair does not belong in this file
    seen, result = full_day((case.get("basis") or {}).get("date")), first_day(case.get("first_result"))
    if not seen:
        return "undated_card"
    if not result:
        return "no_date_of_first_result"
    if not seen < result:
        return "card_not_before_first_result"
    text = json.dumps([case["card"], case.get("masked")], ensure_ascii=False)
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
    """The draft plan of calls for one card: rows of the graph about the tested interventions, or the nearest articles of Tier 0."""
    items, calls = {}, []

    def call(tool, **args):
        value = k.call(tool, **args)["answer"]
        calls.append(dict(tool=tool, args=args))
        return value
    if part == "rows":
        for name in tested_names(case["card"]):
            for r in call("search_rows", intervention=name, limit=ROWS)["rows"]:
                items.setdefault(r["key"], {**{f: r.get(f) for f in ("title", "intervention", "against", "outcome", "shows", "comparison", "quote", "pmid", "date")}, "kind": "row"})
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
    return out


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


def prompt(case: dict, variant: str, items: list[dict] = ()) -> str:
    card = case["masked"] if variant == "masked" else case["card"]
    plan = {k: v for k, v in card.items() if k != "code"}
    if extra := {f: (case.get("identity") or {}).get(f) for f in VARIANTS[variant]}:
        plan = {"trial": extra, **plan}
    return render(*TEMPLATE, plan=json.dumps(plan, ensure_ascii=False, indent=1), context=context_text(items))


# ---- asking

class StandIn:
    """No model. The same prompt always gets the same answer, so that a second start can be compared with the first."""

    calls = 0

    def call(self, *, role, family, prompt, avoid=frozenset()):
        self.calls += 1
        p = int(sha(prompt)[:4], 16) / 0xFFFF
        text = json.dumps(dict(probability=round(p, 3), recognised="no", knows_result="no", reason="stand-in"))
        return Reply(text=text, family=family, model_id="stand-in", tokens_in=estimate_tokens(prompt), tokens_out=estimate_tokens(text))


def read_answer(text: str) -> dict:
    v = parse_json(text) or {}
    p = v.get("probability")
    if isinstance(p, bool) or not isinstance(p, (int, float)) or not 0 <= p <= 1:
        raise ValueError(f"no probability in the answer: {str(p)[:40]}")
    said = {k: v.get(k) if v.get(k) in ("yes", "no") else None for k in ("recognised", "knows_result")}
    return dict(probability=float(p), **said)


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


def run(cases: list[dict], out: Path, *, arms=("base",), variants=("card",), repeats: int = 1, graph: list[dict] | None = None, release: str | None = None,
        client=None, model: dict | None = None, accept: tuple[str, ...] = ("stand-in",)) -> dict:
    """Ask everything that has no answer yet. The manifest is fixed by the first start; a start with other inputs is refused."""
    if bad := [x for x in (*arms, *variants) if x not in (*ARMS, *VARIANTS)]:
        raise Refused(f"unknown: {bad}")
    client, given, need = client or StandIn(), {(g["code"], g["part"]): g for g in graph or []}, sorted({p for a in arms for p in ARMS[a]})
    if len(given) != len(graph or []):
        raise Refused("the context holds a card twice")
    given = {k: g for k, g in given.items() if k[1] in need}
    if need and (not release or {g["release"] for g in given.values()} != {release} or {p for _, p in given} != set(need)):
        raise Refused(f"these arms need a context with {need}, made on the release that is named")
    manifest = dict(
        contour="forecast-1", model=model or {"model": "stand-in"}, accept=sorted(accept), arms=list(arms), variants=list(variants), repeats=repeats,
        prompt=dict(template="/".join(TEMPLATE), sha256=sha((PROMPTS_DIR / TEMPLATE[0] / f"{TEMPLATE[1]}.j2").read_text(encoding="utf-8"))),
        code_sha256=sha(Path(__file__).read_text(encoding="utf-8")), cases=len(cases), cases_sha256=sha(sorted(cases, key=lambda c: c["code"])),
        card_versions=dict(sorted(Counter(c["card_version"] for c in cases).items())),
        context=dict(release=release, sha256={p: sha([g for k, g in sorted(given.items()) if k[1] == p]) for p in need}) if need else None)
    out.mkdir(parents=True, exist_ok=True)
    place, path = out / "manifest.json", out / "forecasts.jsonl"
    if place.exists():
        old = json.loads(place.read_text(encoding="utf-8"))
        if diff := sorted(k for k in {*old, *manifest} if old.get(k) != json.loads(json.dumps(manifest)).get(k)):
            raise Refused(f"{out} holds a run with other {', '.join(diff)}: take a new folder")
    elif path.exists():
        raise Refused(f"{path} has no manifest")
    else:
        place.write_text(json.dumps(manifest, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    have, by = latest(read_rows(path)), {c["code"]: c for c in cases}
    why, stopped = {c["code"]: refusal(c) for c in cases}, None
    with path.open("a", encoding="utf-8", newline="\n") as f:
        for key in tasks(cases, arms, variants, repeats):
            if key in have and have[key]["status"] != "error":
                continue
            code, arm, variant, repeat = key
            case, found = by[code], [given.get((code, p)) for p in ARMS[arm]]
            row = dict(code=code, arm=arm, variant=variant, repeat=repeat, attempt=have[key]["attempt"] + 1 if key in have else 1, card_version=case["card_version"],
                       card_sha256=sha(case["card"]), as_of=(case.get("basis") or {}).get("date"), at=datetime.now(timezone.utc).isoformat(timespec="seconds"))
            skip = why[code] or next((f"no_{x}" for x in VARIANTS[variant] if not (case.get("identity") or {}).get(x)), None)
            if variant == "masked" and not skip and not case.get("masked"):
                skip = "no_masked_card"
            if found and not skip:
                row["context"] = {p: dict(release=release, sha256=sha(g), status=g["status"], items=len(g["items"])) if g else None for p, g in zip(ARMS[arm], found)}
                if lost := [p for p, g in zip(ARMS[arm], found) if not g or g["status"] != "ok"]:
                    skip = "no_context_" + "_".join(lost)                  # never a silent forecast without a part of the arm
                elif any((g["as_of"], g["card_sha256"]) != (row["as_of"], row["card_sha256"]) for g in found):
                    raise Refused(f"{code}: the context was asked for another date or card")
            if skip:
                row.update(status="skipped", why=skip)
            else:
                items = merged(found)
                text = prompt(case, variant, items)
                row.update(prompt_sha256=sha(text), items=len(items))
                try:
                    reply = client.call(role="forecast", family=(model or {}).get("family", "stand-in"), prompt=text)
                    row.update(model_id=reply.model_id, tokens_in=reply.tokens_in, tokens_out=reply.tokens_out, seconds=round(reply.seconds, 1))
                    if reply.error or not reply.text.strip():
                        raise ValueError(reply.error or "empty answer")
                    row["answer"] = reply.text
                    if reply.model_id not in accept:
                        raise ValueError(f"answered by another model: {reply.model_id}")
                    row.update(status="ok", **read_answer(reply.text))
                except Exception as e:  # noqa: BLE001 - every failure is written down as a failure
                    row.update(status="error", why=f"{type(e).__name__}: {e}"[:300])
                    if type(e).__name__ == "CallCapExceeded":
                        stopped = str(e)
                        break                                              # the point was not asked: it is left for the next start
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
            f.flush()
            have[key] = row
    every = tasks(cases, arms, variants, repeats)
    state = Counter(have[t]["status"] if t in have else "not_asked" for t in every)
    return dict(tasks=len(every), **state, why=dict(Counter(have[t]["why"] for t in every if t in have and have[t]["status"] == "skipped")), stopped=stopped)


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


def accuracy(value: dict, pairs: dict, draws: int) -> dict:
    won, one, zero = [verdict(value, t) for t in pairs.values()], [value[t[1]] for t in pairs.values()], [value[t[0]] for t in pairs.values()]
    return dict(pairs=len(won), pairs_right=round(sum(won) / len(won), 4) if won else None, interval=interval(won, draws), ties=won.count(.5), auroc=round(auc(one, zero), 4) if won else None,
                brier=round(sum([(1 - a) ** 2 for a in one] + [b ** 2 for b in zero]) / (2 * len(won)), 4) if won else None)


def difference(x: dict, y: dict, pairs: dict, draws: int) -> dict:
    d = [verdict(y, t) - verdict(x, t) for t in pairs.values()]
    return dict(pairs=len(d), difference=round(sum(d) / len(d), 4) if d else None, interval=interval(d, draws), better=sum(v > 0 for v in d), worse=sum(v < 0 for v in d), same=sum(v == 0 for v in d))


def score(cases: list[dict], key: list[dict], rows: list[dict], *, repeats: int, cutoff: str, draws: int = 2000, drop=frozenset()) -> dict:
    """Pairs with a point in the run. Late and early apart. A point answered in only some of its repeats is missing.

    `runs`          every run on its own pairs, with what is missing; runs with other pairs are not to be compared here
    `common_pairs`  the arms of the forecast on the pairs that all of them have: the table of the ablation
    `coverage`      for how many pairs the arm had anything to show; it says nothing of the forecast
    `differences`   on the pairs that both runs have: as asked; with a prompt that did not change given one answer, that of the first run; and split into
                    pairs whose prompt changed (the effect of the source) and did not (the noise of the model)
    """
    point, answers, prompts, items = check_key(cases, key, cutoff), defaultdict(dict), defaultdict(dict), defaultdict(dict)
    for (code, arm, variant, repeat), r in latest(rows).items():
        if r["status"] == "ok":
            answers[arm, variant][code, repeat] = r["probability"]
            prompts[arm, variant][code], items[arm, variant][code] = r["prompt_sha256"], r["items"]
    runs = sorted({(r["arm"], r["variant"]) for r in rows})
    value = {x: {c: sum(answers[x][c, i] for i in range(repeats)) / repeats for c in point if all((c, i) in answers[x] for i in range(repeats))} for x in runs}
    pairs, asked = defaultdict(dict), {r["code"] for r in rows}
    for k in point.values():
        pairs[k["part"], k["pair"]][k["label"]] = k["code"]
    pairs = {p: two for p, two in pairs.items() if asked & set(two.values()) and not drop & set(two.values())}
    compared = [(x, y) for x in runs for y in runs if (x[0], y[0]) in ABLATIONS and x[1] == y[1] or x[1] == "card" != y[1] and x[0] == y[0]]
    out = {}
    for part in ("late", "early"):
        mine = {p: two for (q, p), two in sorted(pairs.items(), key=str) if q == part}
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
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = {n: sub.add_parser(n) for n in ("check", "context", "run", "score")}
    for x in p.values():
        x.add_argument("--cases", type=Path, required=True)
    for n in ("context", "run"):
        p[n].add_argument("--release", required=n == "context")
        p[n].add_argument("--out", type=Path, required=True)
    p["context"].add_argument("--parts", default="rows", help="rows,literature")
    p["run"].add_argument("--context", type=Path, nargs="+", help="one file, or one for each part")
    p["run"].add_argument("--arms", default="base", help=",".join(ARMS))
    p["run"].add_argument("--variants", default="card")
    p["run"].add_argument("--repeats", type=int, default=1)
    p["run"].add_argument("--codes", type=Path, help="a file with the codes of a small run")
    p["run"].add_argument("--config", help="a config with one model; a paid one needs ALLOW_PAID=1 and --max-usd")
    p["run"].add_argument("--max-usd", type=float)
    p["run"].add_argument("--accept", default="", help="names under which the service may report the model")
    p["score"].add_argument("--key", type=Path, required=True)
    p["score"].add_argument("--run", type=Path, required=True)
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
                    graph=[g for p in a.context or [] for g in load(p)] or None, client=client, model=model, accept=accept)
    else:
        manifest = json.loads((a.run / "manifest.json").read_text(encoding="utf-8"))
        rows = read_rows(a.run / "forecasts.jsonl")
        sheet = load(a.key)
        value = dict(manifest=sha(manifest), model=manifest["model"], **score(cases, sheet, rows, repeats=manifest["repeats"], cutoff=a.cutoff))
        knew = {r["code"] for r in latest(rows).values() if r.get("knows_result") == "yes" and r["variant"] == "card"}
        value["without_points_whose_result_the_model_says_it_knows"] = dict(points=len(knew), **score(cases, sheet, rows, repeats=manifest["repeats"], cutoff=a.cutoff, drop=knew)) if knew else None
    print(json.dumps(value, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
