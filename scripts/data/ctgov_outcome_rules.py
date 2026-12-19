"""Deterministic rules for outcome pairs that the graded check (ctgov_version_match) leaves as paraphrase or unclear,
and a meaning check for every accepted pair (2026-12-17).

A pair is a target outcome (title and time frame from the results of the trial) and a planned primary outcome of a
record version public before disclosure. The rules accept a pair only when both titles reduce to the same words in
the same order after documented rewrites that do not change what is measured, the time frames agree, and no check
below finds a change of meaning. Everything else is sorted into a real mismatch, missing data, or a case that still
needs a semantic check; nothing is accepted on text similarity alone.

Rewrites (each one is recorded in `rules`):
  spelling      British and American spelling (haemoglobin, tumour, randomised), hyphens and spacing
                (pre-bronchodilator = prebronchodilator), number words before a unit (six-minute = 6-minute)
  prefix        service wording before the outcome ("The primary efficacy endpoint of this study is", "Primary
                outcome:", "To evaluate the", "Efficacy:")
  acronym       an abbreviation defined in one of the two texts ("forced expiratory volume (FEV1)") and used alone in
                the other; a definition in brackets after its own long form is dropped; a number of the
                abbreviation the long form does not spell stays ("(CLDEQ-8)" vs "(CLDEQ-4)", "(PHQ-9)")
  names         glycated haemoglobin (glycosylated / glycated haemoglobin, haemoglobin A1c, HbA1c, A1c) is one name;
                patients / subjects / participants are one word; "and/or" is "or"; the verbs of the results template
                ("who achieved", "had", "experienced") are reduced to one form
  summary_word  "mean", "average", "median" or "level" named on one side only (a summary of the same measure)
  score_word    "score" named on one side only ("SPPB score" vs "SPPB")
  change_reference_baseline  "from baseline" / "(BL)" when both sides name a change of the same kind
  results_description_change  a change planned and only the measure named in the results title, when the posted
                description of that results measure says it is the change from baseline (not a percent change)
  results_form  the wording results posting adds: "Number / Percentage of Participants With" (when the other side
                names no other kind of measure), "Change From Baseline in" in the results title (only when the planned
                time frame includes the baseline; a change planned and a value reported is a one-side difference),
                "at Week 12" (only when that time point is in the other side's time frame; a duration that defines
                the measure, "12 weeks stable", "7-day point prevalence", stays part of the title)

Meaning checks (a pair failing one is never accepted):
  mismatch      both sides state it and it differs: numbers or thresholds (ACR20 / ACR50, >=50% / >=30%), a time point
                in the title (7-day / 30-day point prevalence), comparison (>= / <), direction (increase / decrease),
                kind of measure (participants with an event / change of a value / time to an event), percent versus
                absolute change
  one_side      only one side states it (a threshold, a time window in the title, percent change, a direction, a
                change from baseline without a baseline in the plan): not provably the same, not provably different

Time frames: the same text, the same time points (a range "Weeks 9-12" = "9-12 weeks" = days 63 and 84; the baseline
is a reference and is set aside when both sides have a later point), every target point planned (covered), or the
same text with a bracketed detail on one side only ("through study completion" = "through study completion (one
year)"). Time frames that count from different named events ("after surgery" / "after hospital discharge") or one
before and one after the same event differ whatever their numbers. A planned outcome without a time frame is missing
data, never a match.
"""
from __future__ import annotations

import html as htmlmod
import re

UNIT_DAYS = {"minute": 1 / 1440, "min": 1 / 1440, "hour": 1 / 24, "hr": 1 / 24, "h": 1 / 24, "day": 1, "d": 1,
             "week": 7, "wk": 7, "month": 30.44, "mo": 30.44, "year": 365.25, "yr": 365.25}
UNIT_ALT = "minute|min|hour|hr|h|day|d|week|wk|month|mo|year|yr"
UNIT = rf"(?:{UNIT_ALT})s?"
WORDNUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
           "ten": 10, "eleven": 11, "twelve": 12, "fourteen": 14, "fifteen": 15, "sixteen": 16, "eighteen": 18,
           "twenty": 20, "twenty-four": 24, "thirty": 30, "forty-eight": 48, "fifty-two": 52, "sixty": 60,
           "ninety": 90}
TOL = 0.10

SPELLING = [(r"haem", "hem"), (r"anaem", "anem"), (r"aemia\b", "emia"), (r"\bpaed", "ped"), (r"oedem", "edem"),
            (r"\boestr", "estr"), (r"oesophag", "esophag"), (r"\bfoet", "fet"), (r"ischaem", "ischem"),
            (r"glycaem", "glycem"), (r"leukaem", "leukem"), (r"\bcaesar", "cesar"), (r"diarrhoe", "diarrhe"),
            (r"tumour", "tumor"), (r"behaviour", "behavior"), (r"colour", "color"), (r"favour", "favor"),
            (r"labour", "labor"), (r"\bcentre", "center"), (r"\bfibre", "fiber"), (r"litre\b", "liter"),
            (r"litres\b", "liters"), (r"metre\b", "meter"), (r"metres\b", "meters"), (r"programme", "program"),
            (r"(?<=[a-z]{3})is(e|ed|es|ing|ation|ations)\b", r"iz\1"), (r"\bgrey\b", "gray"),
            (r"\bpost operative", "postoperative"), (r"\bpre operative", "preoperative")]
PREFIX = [r"^(?:the\s+)?(?:primary|main|principal)\s+(?:efficacy\s+|safety\s+)?(?:end\s*-?\s*points?|outcomes?"
          r"(?:\s+measures?)?|objectives?|measures?|variables?|parameters?)(?:\s+(?:of|for|in)\s+(?:this|the)\s+"
          r"(?:study|trial))?\s*(?:is|are|will\s+be|was|:)\s*(?:the\s+|to\s+)?",
          r"^(?:primary\s+)?(?:efficacy|safety|end\s*-?\s*point|outcome)\s*:\s*",
          r"^to\s+(?:evaluate|assess|compare|determine|demonstrate|measure|estimate|investigate|examine)\s+(?:the\s+)?"]
STOPWORDS = frozenset("the a an of in on at by for with from to is are be will was as".split())
PROPORTION = re.compile(r"\b(?:number|percentage|percent|proportion|count|fraction|rate)\s+of\s+(?:participants|patients|"
                        r"subjects|people|persons|individuals|women|men|children|infants|adults|eyes|responders)\b"
                        r"(?:\s+(?:(?:who|that)(?:\s+(?:achieved|achieve|had|have|experienced|experience|reported|"
                        r"developed|attained|reached|met))?|with|achieving|having|experiencing|reporting|"
                        r"in\s+whom))?|"
                        r"\bresponders?\b|\bresponse\s+rate\b|\b(?:incidence|proportion|percentage)\s+of\b")
TIME_TO = re.compile(r"\btime\s+(?:to|until)\b|\btime-to\b")
CHANGE_TAIL = (r"(?:\s+(?:from|since|relative\s+to|compared\s+(?:to|with))\s+baseline\b(?:\s+(?:to|at|through|until)\s+"
               r"(?:week|day|month|year|visit)s?\s+\d+(?:\.\d+)?)?)?(?:\s+(?:in|of|for))?")
PCT_CHANGE = re.compile(r"\bpercent(?:age)?\s+(?:change|reduction|decrease|increase)\b" + CHANGE_TAIL +
                        r"|\brelative\s+change\b" + CHANGE_TAIL)
CHANGE = re.compile(r"\b(?:mean\s+|absolute\s+|actual\s+)?changes?\b" + CHANGE_TAIL +
                    r"|\bdifference\s+from\s+baseline\b(?:\s+(?:in|of))?")
# "<event> rate" is the share of participants with the event (abstinence rate, response rate), not a measured rate
EVENT_RATE = re.compile(r"\b(abstinence|response|remission|cure|survival|mortality|death|relapse|success|eradication|"
                        r"healing|recurrence|infection|complication|pregnancy|live\s+birth|conversion|failure|adherence|"
                        r"retention|quit|completion|readmission|event|seroconversion|seroprotection|closure|resolution|"
                        r"union|fusion|patency|responder)\s+rates?\b")
UP = re.compile(r"\b(?:increase[sd]?|increasing|rise|elevation|improvement|improved|improve|gain|higher)\b")
DOWN = re.compile(r"\b(?:decrease[sd]?|decreasing|reduction|reduced|reduce|decline|worsening|worsened|"
                  r"deterioration|loss|lower)\b")
COMPARATORS = [("ge", r"≥|>=|=>|\b(?:greater|more|higher)\s+than\s+or\s+equal\s+to\b|\bor\s+(?:more|greater|higher|above)\b|"
                     r"\bat\s+least\b|\bno\s+less\s+than\b"),
               ("le", r"≤|<=|=<|\b(?:less|fewer|lower)\s+than\s+or\s+equal\s+to\b|\bor\s+(?:less|fewer|lower|below)\b|"
                     r"\bat\s+most\b|\bno\s+more\s+than\b|\bup\s+to\b"),
               ("gt", r">|\b(?:more|greater|higher)\s+than\b|\babove\b|\bexceeding\b"),
               ("lt", r"<|\b(?:less|fewer|lower)\s+than\b|\bbelow\b")]
ABSOLUTE = re.compile(r"\babsolute\s+change\b")
# words of a measured value: "participants with X" is a results-posting form only for an X that is an event or a state
CONTINUOUS = re.compile(r"\b(?:score|scale|level|concentration|index|value|values|mean|average|median|duration|volume|"
                        r"pressure|weight|density|titer|titre|count|ratio|auc|cmax|time|distance|length|area|rate)s?\b")


HBA1C = re.compile(r"\b(?:glycosylated|glycated)\s+hemoglobin(?:\s+a1c)?\b|\bhemoglobin\s+a1c\b|\bhb\s*a1c\b|"
                   r"\ba1c\b")   # one name for glycated haemoglobin (applied after the spelling rewrites)
PARTICIPANT = {"participant": "participant", "patient": "participant", "subject": "participant",
               "individual": "participant", "people": "participant", "person": "participant"}
VERB_BASE = {"achieved": "achieve", "achieving": "achieve", "achieves": "achieve", "experienced": "experience",
             "experiencing": "experience", "experiences": "experience", "had": "have", "has": "have",
             "having": "have", "attained": "attain", "attaining": "attain", "reached": "reach", "reaching": "reach"}
SUMMARY_WORDS = frozenset({"mean", "average", "median", "level"})
BASELINE_WORDS = frozenset({"baseline", "bl"})


def _clean(s: str) -> str:
    s = htmlmod.unescape(s or "").lower()
    s = s.replace("’", "'").replace("–", "-").replace("—", "-").replace("‐", "-").replace("%", " percent ")
    for a, b in SPELLING:
        s = re.sub(a, b, s)
    s = HBA1C.sub("hba1c", s)
    s = re.sub(r"\b(at|no|or)-(least|most|more|less|greater|fewer)\b", r"\1 \2", s)
    s = re.sub(r"\band\s*/\s*or\b", "or", s)
    for w, n in sorted(WORDNUM.items(), key=lambda x: -len(x[0])):
        s = re.sub(rf"\b{w}(?=[\s-]+{UNIT}\b)", str(n), s)
    return " ".join(s.split())


def strip_prefix(s: str) -> tuple[str, bool]:
    out = s
    for p in PREFIX:
        out = re.sub(p, "", out).strip()
    return out, out != s


# ---------- abbreviations defined in the texts compared ----------

NUMBER_WORDS = ("one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|twenty|thirty|hundred|"
                "first|second|third|fourth|fifth|single|double")
ABBR_DEF = re.compile(r"((?:[\w'-]+\s+){1,10}?)\(([a-z][a-z0-9-]{1,11})\)")


def _initials_match(words: list[str], abbr: str) -> int:
    """How many of the last words spell the abbreviation (its letters in order, the first one the first word's
    initial; a plural "s" at the end may be missing from the words); 0 when they do not."""
    for letters in ([c for c in abbr if c.isalpha()], [c for c in abbr.rstrip("s") if c.isalpha()]):
        if not letters:
            continue
        for k in range(1, len(words) + 1):
            ws = [x for w in words[-k:] for x in w.split("-") if x]
            ws = [w for j, w in enumerate(ws) if j == 0 or w not in STOPWORDS]
            if not ws or ws[0][0] != letters[0]:
                continue
            i = 0
            for w in ws:
                for ch in w:
                    if i < len(letters) and ch == letters[i]:
                        i += 1
                        if ch == w[0]:
                            break
            if i == len(letters) and len(ws) >= min(2, len(letters)):
                return k
    return 0


def abbreviations(*texts: str) -> dict[str, tuple[str, str]]:
    """abbreviation -> (long form as written, long form standing for it), from "long form (ABBR)" in the texts given;
    only definitions whose words spell the abbreviation are kept."""
    out = {}
    for t in texts:
        for m in ABBR_DEF.finditer(t):
            words = m.group(1).split()
            abbr = m.group(2)
            k = _initials_match([w.strip("'-") for w in words], abbr)
            if k:
                written = " ".join(words[-k:])
                # a number the long form does not spell keeps its place: "(CLDEQ-8)" vs "(CLDEQ-4)", "(PHQ-9)"
                digits = re.findall(r"\d+", abbr)
                letters = re.sub(r"[^a-z]", "", abbr)
                near = " ".join(words[-k - 1:])          # the long form and the word before it ("first ... (PFS1)")
                if digits and len(letters) >= 2 and not re.search(rf"\d|\b(?:{NUMBER_WORDS})\b", near):
                    out[abbr] = (written, f"{written} {' '.join(digits)}")
                else:
                    out[abbr] = (written, written)
    return out


def expand(s: str, abbr: dict[str, tuple[str, str]]) -> tuple[str, bool]:
    out = re.sub(r"\b([\w-]+)\s*\(\s*\1\s*\)", r"\1", s)        # "hba1c (hba1c)" after the rewrites
    for a, (written, long) in abbr.items():
        out = re.sub(rf"{re.escape(written)}\s*\(\s*{re.escape(a)}\s*\)", long, out)   # "long form (ABBR)" -> "long form"
        out = re.sub(rf"(?<![\w-]){re.escape(a)}(?![\w-])", long, out)             # "ABBR" elsewhere -> "long form"
    return " ".join(out.split()), out != s


# ---------- time ----------

def _days(n: str, unit: str) -> float:
    return round(float(n) * UNIT_DAYS[unit], 2)


DEFINING_BEFORE = re.compile(r"\b(?:stable|sustained|consecutive|continuous|durable)(?:\s+for)?\s*$")
DEFINING_AFTER = re.compile(r"\s*(?:of\s+)?(?:stable|sustained|consecutive|continuous|durable|point\s+prevalence)\b")


def title_times(s: str) -> tuple[list[float], str]:
    """Time points written in a title ("4-week", "week 12", "24 hours", "Weeks 9-12") in days, and the title with them
    removed."""
    pts: list[float] = []

    def take(m):
        before, after = m.string[max(0, m.start() - 30):m.start()], m.string[m.end():m.end() + 20]
        if DEFINING_BEFORE.search(before) or DEFINING_AFTER.match(after):
            return m.group(0)       # a duration that defines the outcome ("12 weeks stable", "sustained for 8 weeks")
        unit = m.group("u")
        for x in re.findall(r"\d+(?:\.\d+)?", m.group("n")):
            pts.append(_days(x, unit))
        return " "
    prep = r"\b(?:(?:at|by|through|to|after|over|during|for|in|until|within)\s+)?"
    num = r"\d+(?:\.\d+)?"
    s = re.sub(rf"{prep}(?P<u>{UNIT_ALT})s?\s+(?P<n>{num}(?:\s*(?:,|and|or|to|through|-|&)\s*(?:(?:{UNIT_ALT})s?\s*)?"
               rf"{num})*)\b", take, s)                                     # "week 12", "weeks 9 through 12"
    s = re.sub(rf"{prep}(?P<n>{num}(?:\s*(?:-|to|through)\s*{num})?)\s*-?\s*(?P<u>{UNIT_ALT})s?\b", take, s)   # "4-week"
    return pts, " ".join(s.split())


def time_points(s: str) -> set[float]:
    """Time points of a time frame in days, ranges read at both ends ("Weeks 9-12", "9 to 12 weeks", "Day 1 to Day
    28"); baseline is 0."""
    t = _clean(s)
    pts = set(title_times(t)[0])
    if re.search(r"\bbaseline\b|\bpre-?treatment\b|\bday\s*0\b", t):
        pts.add(0.0)
    return pts


def _close(a: float, b: float) -> bool:
    return abs(a - b) <= TOL * max(a, b) + 1e-9      # relative only: 24 and 48 hours are different time points


def _norm_tf(s: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", _clean(s)).split())


BEFORE = re.compile(r"\b(?:before|prior to|preceding|pre-?(?:operative(?:ly)?|op|surgery|surgical|procedure|dose|dosing|"
                    r"treatment|intervention|randomi[sz]ation|injection|infusion))\b", re.I)
AFTER = re.compile(r"\b(?:after|following|since|post-?(?:operative(?:ly)?|op|surgery|surgical|procedure|dose|dosing|"
                   r"treatment|intervention|randomi[sz]ation|injection|infusion|enrol?lment|discharge|block|partum)|"
                   r"post\s+\w+)\b", re.I)


EVENTS = (("surgery", r"surg\w*|operat\w*|op|procedure|implant\w*|transplant\w*|delivery|birth|partum|c?aesarean"),
          ("discharge", r"discharge\w*"), ("randomization", r"randomi[sz]\w*"),
          ("enrollment", r"enrol\w*|registration|inclusion|consent|screening"),
          ("dose", r"dos\w*|injection|infusion|administration|vaccinat\w*"),
          ("admission", r"admission|admit\w*|hospitali[sz]\w*"), ("baseline", r"baseline"))
EVENT_AFTER = re.compile(r"\b(?:after|following|since|post|before|prior to|preceding|pre)[- ]?(?:(?:the|a|an|each|every|"
                         r"last|first|final|start of|end of|completion of|initiation of|study|scheduled|hospital|index)\s+)*"
                         r"([a-z]+)", re.I)


def anchor_events(s: str) -> set[str]:
    """The named events a time frame counts from ("after surgery", "post-randomization"); unnamed ones left out."""
    out = set()
    for m in EVENT_AFTER.finditer(s or ""):
        w = m.group(1).lower()
        out |= {name for name, rx in EVENTS if re.fullmatch(rx, w)}
    return out


def anchor_conflict(a: str, b: str) -> bool:
    """The same numbers, another time: one time frame counts before an event and the other after it ("7-14 days
    before surgery" vs "after surgery"), or both name the event they count from and the events differ ("after surgery"
    vs "after hospital discharge")."""
    side = lambda s: (bool(BEFORE.search(s or "")), bool(AFTER.search(s or "")))
    (ba, aa), (bb, ab) = side(a), side(b)
    if (ba and not aa and ab and not bb) or (aa and not ba and bb and not ab):
        return True
    ea, eb = anchor_events(a), anchor_events(b)
    return bool(ea) and bool(eb) and not (ea & eb)


def timeframe_relation(target: str, plan: str, plan_missing: bool = False) -> tuple[str, list[str]]:
    """(relation, rules): same / equivalent / covered (accepted), differs / partial / unknown / missing_in_plan."""
    if plan_missing or not _norm_tf(plan):
        return "missing_in_plan", []
    if not _norm_tf(target):
        return "unknown", []
    if _norm_tf(target) == _norm_tf(plan):
        return "same", []
    if anchor_conflict(target, plan):
        return "differs", ["timeframe_anchor_differs"]
    bt, bp = re.search(r"\([^)]*\)", target or ""), re.search(r"\([^)]*\)", plan or "")
    if bool(bt) != bool(bp):
        core_t = _norm_tf(re.sub(r"\([^)]*\)", " ", target or ""))
        core_p = _norm_tf(re.sub(r"\([^)]*\)", " ", plan or ""))
        if core_t and core_t == core_p:
            return "same", ["timeframe_bracket_detail"]
    tp, pp = time_points(target), time_points(plan)
    if not tp or not pp:
        return "unknown", []
    rules = []
    if (tp - {0.0}) and (pp - {0.0}) and (0.0 in tp) != (0.0 in pp):
        tp, pp = tp - {0.0}, pp - {0.0}
        rules.append("timeframe_baseline_reference")
    hit = {x for x in tp if any(_close(x, y) for y in pp)}
    if hit == tp and all(any(_close(y, x) for x in tp) for y in pp):
        return "equivalent", rules
    if hit == tp:
        return "covered", rules
    if not (hit - {0.0}) and (tp - {0.0}):
        return "differs", rules
    return "partial", rules


# ---------- meaning ----------

def kind_of_measure(s: str) -> str | None:
    if PROPORTION.search(s) or EVENT_RATE.search(s):
        return "participants_with"
    if TIME_TO.search(s):
        return "time_to_event"
    if PCT_CHANGE.search(s):
        return "percent_change"
    if CHANGE.search(s):
        return "change"
    return None


def _comparators(s: str) -> set[str]:
    out, rest = set(), s
    for name, pat in COMPARATORS:
        if re.search(pat, rest):
            out.add(name)
            rest = re.sub(pat, " ", rest)
    return out


def _numbers(s: str) -> list[str]:
    return sorted(re.findall(r"(?<![\w.])\d+(?:\.\d+)?(?![\w.])", s))


def _ident_numbers(s: str) -> dict[str, list[str]]:
    """Identifiers that carry a number (ACR20, SVR12, PASI75, grade3): stem -> numbers."""
    out: dict[str, list[str]] = {}
    for stem, num in re.findall(r"\b([a-z]{2,})(\d+)\b", s):
        out.setdefault(stem, []).append(num)
    return out


def _tokens(s: str) -> list[str]:
    s = re.sub(r"(?<=[a-z])-(?=[a-z0-9])|(?<=[0-9])-(?=[a-z])", "", s)
    s = re.sub(r"[^\w\s.]|(?<!\d)\.|\.(?!\d)", " ", s)
    toks = []
    for w in s.split():
        if w in STOPWORDS:
            continue
        if len(w) > 4 and w.endswith("s") and not w.endswith("ss") and not w.endswith("us") and not w.endswith("is"):
            w = w[:-1]
        w = VERB_BASE.get(w, PARTICIPANT.get(w, w))
        toks.append(w)
    return toks


DESC_CHANGE = re.compile(r"\bchanges?\b[^.;]{0,120}?\bfrom\s+(?:the\s+|their\s+)?(?:baseline|bl)\b|"
                         r"\bfrom\s+(?:the\s+)?baseline\b[^.;]{0,60}?\bchanges?\b|\bchange\s+from\s+baseline\b|"
                         r"\bminus\s+(?:the\s+)?(?:\w+\s+){0,3}(?:at\s+)?(?:baseline|bl)\b|"
                         r"\bsubtract\w*\b[^.;]{0,80}?\b(?:baseline|bl)\b|\bbaseline\s+(?:value|score|measurement)s?\s+"
                         r"(?:was\s+|were\s+)?subtracted\b", re.I)
DESC_NOT_CHANGE = re.compile(r"\bnot\s+(?:the\s+)?change(?:\s+(?:scores?|from\s+baseline))?\b|\brather\s+than\s+(?:the\s+)?change\b",
                             re.I)


def results_says_value(desc: str | None) -> bool:
    """The posted description says the measure is a value, not a change ("absolute values, not change scores")."""
    return bool(desc) and bool(DESC_NOT_CHANGE.search(" ".join(desc.split())))


def results_says_change(desc: str | None) -> bool:
    """The posted description of a results measure says, in so many words, that it is the (absolute) change from
    baseline; a percent change is not the planned change, and a description naming both is not read."""
    if not desc:
        return False
    d = " ".join(htmlmod.unescape(desc).split())
    return bool(DESC_CHANGE.search(d)) and not PCT_CHANGE.search(d.lower()) and not re.search(r"%\s*change", d, re.I)


def _meaning(t: str, p: str, tf: str, ptf: str, tdesc: str | None = None) -> tuple[dict[str, str], list[str], str, str]:
    """Meaning checks of two normalised titles: (flags, rules, the rest of each title once the kinds of measure,
    comparisons and time points have been read off)."""
    flags: dict[str, str] = {}
    rules: list[str] = []
    # kind of measure
    kt, kp = kind_of_measure(t), kind_of_measure(p)
    if kt and kp and kt != kp:
        if {kt, kp} == {"percent_change", "change"}:
            if ABSOLUTE.search(t if kt == "change" else p):
                flags["percent_vs_absolute_change"] = "mismatch"
            else:
                flags["percent_vs_change_one_side"] = "one_side"
        else:
            flags["kind_of_measure"] = "mismatch"
    elif bool(kt) != bool(kp):
        k = kt or kp
        other = p if kt else t
        if k == "participants_with" and not CONTINUOUS.search(_head(other)):
            rules.append("results_form")
        elif k == "participants_with":
            flags["participants_with_vs_value_one_side"] = "one_side"
        elif k == "change" and kt:
            # results posting reports a change of what the plan measured at baseline and later
            if 0.0 in time_points(ptf) or re.search(r"\bbaseline\b", p):
                rules.append("results_form")
            else:
                flags["change_without_baseline_in_plan_one_side"] = "one_side"
        elif k == "change" and results_says_value(tdesc):
            flags["results_description_value_not_change"] = "mismatch"      # the results say so in so many words
        elif k == "change" and results_says_change(tdesc):
            # the results title names the measure only; its description says it is the change from baseline
            rules.append("results_description_change")
        elif k == "change":
            flags["change_in_plan_value_in_results_one_side"] = "one_side"     # a level reported for a planned change
        else:
            flags[f"{k}_one_side"] = "one_side"
    t, p = EVENT_RATE.sub(r"\1", t), EVENT_RATE.sub(r"\1", p)
    for rx in (PROPORTION, PCT_CHANGE, CHANGE, TIME_TO):
        t, p = rx.sub(" ", t), rx.sub(" ", p)

    # direction
    ut, dt_, up, dp = bool(UP.search(t)), bool(DOWN.search(t)), bool(UP.search(p)), bool(DOWN.search(p))
    if (ut and dp and not dt_ and not up) or (dt_ and up and not ut and not dp):
        flags["direction"] = "mismatch"
    elif (ut or dt_) != (up or dp):
        flags["direction_one_side"] = "one_side"

    # comparisons
    gt_, gp = _comparators(t), _comparators(p)
    if gt_ and gp and gt_ != gp:
        flags["comparison"] = "mismatch"
    elif bool(gt_) != bool(gp):
        flags["comparison_one_side"] = "one_side"
    for _, pat in COMPARATORS:
        t, p = re.sub(pat, " ", t), re.sub(pat, " ", p)

    # time points in the titles
    tt, t = title_times(t)
    tpl, p = title_times(p)
    if sorted(tt) != sorted(tpl):
        only_t = [x for x in tt if not any(_close(x, y) for y in tpl)]
        only_p = [x for x in tpl if not any(_close(x, y) for y in tt)]
        ptf_pts, tf_pts = time_points(ptf), time_points(tf)
        unexplained_t = [x for x in only_t if not any(_close(x, y) for y in ptf_pts)]
        unexplained_p = [x for x in only_p if not any(_close(x, y) for y in tf_pts)]
        if unexplained_t and unexplained_p:
            flags["title_time"] = "mismatch"
        elif unexplained_t or unexplained_p:
            flags["title_time_one_side"] = "one_side"
        else:
            rules.append("results_form")

    # numbers and numbered identifiers
    nt, np_ = _numbers(t), _numbers(p)
    if nt != np_:
        if nt and np_:
            flags["number"] = "mismatch"
        else:
            flags["number_one_side"] = "one_side"
    it, ip = _ident_numbers(t), _ident_numbers(p)
    for stem in set(it) & set(ip):
        if sorted(it[stem]) != sorted(ip[stem]):
            flags["numbered_identifier"] = "mismatch"
    return flags, rules, t, p


def _head(s: str) -> str:
    """The head of an outcome title: the words before its first qualifier ("in", "among", "at", "within", ...)."""
    return re.split(r"\s(?:in|among|at|within|with|during|after|for|from|by|of|on|over|between|as)\s", f" {s} ", maxsplit=1)[0]


def _brackets_off(s: str) -> str:
    prev = None
    while prev != s:
        prev, s = s, re.sub(r"\([^()]*\)|\[[^\[\]]*\]", " ", s)
    return " ".join(s.split())


def compare(target: dict, planned: dict) -> dict:
    """Rule check of one pair. target: {outcome, timeframe}; planned: {measure, timeFrame, time_frame_missing}.
    Returns {verdict: accept | mismatch | data_gap | semantic_check, reason, rules, flags, timeframe_relation}."""
    t_raw, p_raw = target.get("outcome") or "", planned.get("measure") or ""
    tf, ptf = target.get("timeframe") or "", planned.get("timeFrame") or ""
    plan_tf_missing = bool(planned.get("time_frame_missing")) or not (ptf or "").strip()
    rules: list[str] = []
    t, p = _clean(t_raw), _clean(p_raw)
    plain = lambda x: " ".join(htmlmod.unescape(x).lower().replace("%", " percent ").split())
    if t != plain(t_raw) or p != plain(p_raw):
        rules.append("spelling")
    t, ct = strip_prefix(t)
    p, cp = strip_prefix(p)
    if ct or cp:
        rules.append("prefix")
    abbr = abbreviations(t, p)
    t, et = expand(t, abbr)
    p, ep = expand(p, abbr)
    if et or ep:
        rules.append("acronym")
    t0, p0 = t, p
    tdesc = target.get("results_description")
    flags, mrules, t, p = _meaning(t0, p0, tf, ptf, tdesc)
    tb, pb = _brackets_off(t0), _brackets_off(p0)
    if (tb != t0) != (pb != p0):            # a bracketed detail (definition, range) on one side only
        kept, _, _, _ = _meaning(tb, pb, tf, ptf, tdesc)
        for k in [k for k in flags if k not in kept]:
            del flags[k]
            flags["bracket_detail_one_side"] = "one_side"
    rules += mrules
    out = {"flags": flags}
    tok_t, tok_p = _tokens(t), _tokens(p)
    out["tokens_target"], out["tokens_planned"] = " ".join(tok_t), " ".join(tok_p)
    rel, tf_rules = timeframe_relation(tf, ptf, plan_tf_missing)
    out["timeframe_relation"] = rel
    rules.extend(tf_rules)
    out["rules"] = sorted(set(rules))

    mismatch = sorted(k for k, v in flags.items() if v == "mismatch")
    if mismatch:
        return {**out, "verdict": "mismatch", "reason": mismatch[0]}
    if rel == "differs":
        return {**out, "verdict": "mismatch" if _simple(tf) and _simple(ptf) else "semantic_check",
                "reason": "time_point" if _simple(tf) and _simple(ptf) else "time_frame_window"}
    if rel == "missing_in_plan":
        return {**out, "verdict": "data_gap", "reason": "plan_time_frame_missing"}
    one_side = sorted(k for k, v in flags.items() if v == "one_side")
    st_, sp_ = set(tok_t), set(tok_p)
    one_sided = (st_ | sp_) & SUMMARY_WORDS
    if bool(st_ & SUMMARY_WORDS) != bool(sp_ & SUMMARY_WORDS):   # "mean", "median", "level" named on one side only
        tok_t = [w for w in tok_t if w not in one_sided]
        tok_p = [w for w in tok_p if w not in one_sided]
        rules.append("summary_word")
        out["rules"] = sorted(set(rules))
    kt0, kp0 = kind_of_measure(t0), kind_of_measure(p0)
    joined_same = "".join(tok_t) == "".join(tok_p)
    if not joined_same and kt0 and kt0 == kp0 and kt0 in ("change", "percent_change") and (set(tok_t) | set(tok_p)) & BASELINE_WORDS:
        # "from baseline" in a change named on both sides: the reference of every change
        tok_t = [w for w in tok_t if w not in BASELINE_WORDS]
        tok_p = [w for w in tok_p if w not in BASELINE_WORDS]
        rules.append("change_reference_baseline")
    if not joined_same and ("score" in tok_t) != ("score" in tok_p):   # "SPPB score" vs "SPPB": the score of the named measure
        tok_t = [w for w in tok_t if w != "score"]
        tok_p = [w for w in tok_p if w != "score"]
        rules.append("score_word")
    out["rules"] = sorted(set(rules))
    same_words = "".join(tok_t) == "".join(tok_p) and bool(tok_t)
    if not same_words:
        if not tok_t or not tok_p:
            return {**out, "verdict": "semantic_check", "reason": "nothing_left_to_compare"}
        st, sp = set(tok_t), set(tok_p)
        if st < sp or sp < st:
            reason = "plan_adds_words" if st < sp else "target_adds_words"
        elif st == sp:
            reason = "word_order"
        else:
            reason = "different_words"
        return {**out, "verdict": "semantic_check", "reason": reason}
    if one_side:
        return {**out, "verdict": "semantic_check", "reason": one_side[0]}
    if rel in ("same", "equivalent", "covered"):
        return {**out, "verdict": "accept", "reason": "same_words_" + rel}
    return {**out, "verdict": "semantic_check", "reason": "time_frame_" + rel}


SIMPLE_REST = frozenset("baseline week weeks day days month months year years hour hours minute minutes at and to from "
                        "through of the end visit post pre treatment study".split())
WINDOW = re.compile(r"up to|until|through|approximately|estimated|median|average|after (the )?last|from randomi[sz]|"
                    r"duration|every|each|per |or |as needed|discharge|follow[- ]?up period", re.I)


def _simple(s: str) -> bool:
    """Only time points ("Week 28", "52 weeks"): a different number is a different time point."""
    if not s or WINDOW.search(s) or not time_points(s):
        return False
    rest = [w for w in _norm_tf(s).split() if not re.fullmatch(r"\d+(\.\d+)?", w) and w not in SIMPLE_REST]
    return len(rest) <= 1


def audit_visit(target: dict, planned: dict) -> dict:
    """Compare two standalone visit labels alongside the existing window verdict.

    Different scales can refer to the same visit under a particular protocol.
    The keys alone cannot establish that mapping or identify the outcome.
    """
    from hyparena.normalization import headers

    baseline = compare(target, planned)
    match = headers.compare("visit", target.get("timeframe"), planned.get("timeFrame"))
    status = "review"
    if not planned.get("time_frame_missing"):
        if match["status"] in ("exact", "alias"):
            status = "same_visit"
        elif match["status"] == "distinct":
            period = match["requested_key"].partition(":")[0]
            if period == match["observed_key"].partition(":")[0]:
                status = "different_number"
    return dict(visit=status, labels=match, window=baseline, scoring_eligible=False)
