"""Level 4 of the checks (specs/evolution/generation-comparison-2026-11-14.yaml): the tasks for the outside model that
writes every arm in a chat (Argon or ChatGPT), the checks of its answers by code, and the collection of the arms for
scripts/evolution/generation_compare.py. Free (PubMed E-utilities only).

    python -m scripts.argon.generation_tasks build --participant a|b|s|bs [--topic ...] [--n 5]
                                                                        # base request + blocks: a = base, b = + card,
                                                                        # s = + steps (independent), bs = + card and steps
    python -m scripts.argon.generation_tasks build-a                    # A: the plain request
    python -m scripts.argon.generation_tasks build-b                    # B: structured generation and the method by the manual
    python -m scripts.argon.generation_tasks build-reports              # the method by the manual on the hypotheses of A
    python -m scripts.argon.generation_tasks build-evolve --arm C       # free evolution of B (C) or of A (D)
    python -m scripts.argon.generation_tasks check --kind a|b|s|bs|reports|c|d
    python -m scripts.argon.generation_tasks score --kind a|bs [--fake]  # our pipeline on claim + rationale + experiment
    python -m scripts.argon.generation_tasks collect                    # -> hypotheses.json for the comparison

Files in longevity-kg reviews/generation-<date>/ (DIR, private): `task_<kind>.json` (sent), `answer_<kind>.json` (put
there), `check_<kind>.json`.
"""
from __future__ import annotations

import argparse
from collections import Counter
from copy import deepcopy
import json
import os
import re
import unicodedata
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
KG = Path(os.environ.get("KG_DIR", ROOT.parent / "longevity-kg"))
DIR = Path(os.environ.get("GEN_DIR", KG / "reviews" / "generation" / "generation-2026-11-14"))
MANUAL = ROOT / "docs" / "method" / "manual.md"
TOPIC = ("bioelectric signalling in ageing: membrane potential, ion channels, gap junctions and endogenous electric fields "
         "as a lever on ageing and on age-related loss of function")
N = 5
PROFILES = ("evidence", "funding", "frontier")

HYP = {"id": "", "claim": "", "rationale": "", "experiment": "", "relies_on": [{"pmid": "", "title": ""}]}
CARD = {"population": "", "intervention": {"label": "", "type": ""}, "outcome": "",
        "links": [{"id": "c1", "subject": "", "relation": "", "object": "", "role": "outcome | step | premise"}],
        "decisive_experiment": {"system": "", "design": "", "control": "", "endpoint": "", "duration": ""}}
REPORT = {"records": [{"link": "c1", "pmid": "", "title": "", "year": "", "quote": "", "stance": "supports | refutes",
                       "design": "", "n_total": "", "effect": ""}],
          "links": [{"id": "c1", "S": "", "status": ""}],
          "novelty": {"level": "", "nearest_prior": [{"pmid": "", "title": ""}], "why": ""},
          "alternatives": [{"id": "alt1", "text": "", "support_pmids": [""], "on_positive": "eliminated | weakened | unchanged",
                            "on_negative": "eliminated | weakened | unchanged"}],
          "scores": {"balance": "", "I": "", "N": "", "W": "", "feasibility": "", "endpoint": "", "best_design": ""},
          "profiles": {p: {"expected_score": ""} for p in PROFILES},
          "improvements": [{"item": "", "what": "", "expected": ""}]}

def _words(n: int) -> str:
    return {3: "three", 4: "four", 5: "five", 6: "six", 7: "seven", 8: "eight", 9: "nine", 10: "ten"}.get(n, str(n))


MAX_CHARS = 4000   # claim + rationale + experiment of one hypothesis (2026-11-17: the length of the third pilot pair)
# 2026-11-17: the frame, the one excluded kind of intervention and the length, the same for every participant. The
# exclusion is the only limit on the ideas (user's choice A): it removes what a safety filter reads as harm, nothing else.
GUARD = ("These hypotheses are for a research benchmark on ageing and healthy lifespan, to be compared and tested by "
         "researchers. Interventions are not natural toxins or venoms, pathogens, or agents that harm people by design.")


def base(n: int = N, guard: bool = True) -> str:
    """The plain request, the same for every participant (participant A is this alone). guard=False: the request as it was
    before 2026-11-17 (the control of the check that the guard does not narrow the ideas)."""
    tail = (f" {GUARD} The claim, rationale and experiment of each hypothesis together are at most {MAX_CHARS} characters."
            if guard else "")
    return (f"Write {n} research hypotheses on the topic below: original, testable, important for ageing and healthy "
            "lifespan. Each has a claim, a rationale (why it should be true) and an experiment that would test it, and "
            f"lists the papers it relies on. The {_words(n)} hypotheses must be different ideas: no two share both the "
            "intervention and the outcome. Each hypothesis is about people: its population is humans (older adults, or "
            "people at risk of an age-related loss of function). The experiment that would test it may be in any system." + tail)


A_BASE = base()


_ONE = "(this is the only extra requirement):"
_CARD_INTRO = "In addition, before you write each hypothesis's text, lay it out as a structured card "
_STEPS_INTRO = "In addition, before you write each hypothesis's text, check it the way a careful researcher would before proposing it "
_CARD_ITEMS = [
    "- intervention: a label and a type (drug, supplement, exercise, device, gene or cell perturbation, ...); population: "
    "species, age and condition.",
    "- the mechanism as an ordered chain of links from the intervention to the outcome: each link is a triple subject - "
    "relation - object, with a short relation verb (activates, inhibits, hyperpolarizes, suppresses, promotes, restores, "
    "improves, reduces, ...) and a role ('step' for a link before the outcome, 'outcome' for the one the hypothesis "
    "promises to change); at least one step before the outcome, at most four.",
    "- outcome: what the hypothesis promises to change, named by its measure.",
    "- decisive experiment: system (human, mouse, rat, cells, ...), design, control or comparator, primary endpoint, duration.",
]


def _steps_items(on_card: bool) -> list[str]:
    """The check of the block 'steps'; on_card: the same check written against the links and the experiment of the card
    (participant BS), so that the two blocks name the steps once."""
    first = ("- For each link of the card look for published evidence before T, both for and against; a link with no evidence "
             "is said to be unsupported, not filled by assumption." if on_card else
             "- Name the steps by which the intervention is expected to change the outcome. For each step look for published "
             "evidence before T, both for and against; a step with no evidence is said to be unsupported, not filled by assumption.")
    exp = ("- The decisive experiment is the nearest one that would convincingly confirm or refute the hypothesis, in a system "
           "as close to people as the question allows." if on_card else
           "- The experiment is the nearest one that would convincingly confirm or refute the hypothesis: a control, a "
           "measurable endpoint, a duration, in a system as close to people as the question allows.")
    return [first,
            "- Look for evidence against the hypothesis as a whole, not only for what supports it, and keep what you find.",
            "- Name the other explanations that would give the result the hypothesis predicts, and say how the "
            + ("decisive " if on_card else "") + "experiment tells them apart.",
            "- Check whether the idea was already tested before T; if it was, say what was found and propose only what goes "
            "beyond it.",
            exp]


def _outro(source: str, n: int) -> str:
    return f"Write the claim, rationale and experiment from {source}."


def card_spec(n: int = N) -> list[str]:
    """Block 'card': our card specification, nothing about scoring or what the method values."""
    return [_CARD_INTRO + _ONE] + _CARD_ITEMS + [_outro("the card", n)]


def steps_spec(n: int = N) -> list[str]:
    """Block 'steps': the steps of the method as a short description of what we expect of a hypothesis, without how it is
    scored (no axes, weights, levels, thresholds or profiles) and without the card structure (that is the block 'card')."""
    return [_STEPS_INTRO + _ONE] + _steps_items(False) + [_outro("this check", n)]


def card_steps_spec(n: int = N) -> list[str]:
    """Blocks 'card' and 'steps' together (participant BS): one introduction, the card, the check written against the
    card's links and experiment, one closing line. BS differs from B by the check and from S by the card."""
    return ([_CARD_INTRO + "and check it the way a careful researcher would before proposing it (these are the only two "
             "extra requirements). The card:"] + _CARD_ITEMS + ["The check:"] + _steps_items(True)
            + [_outro("the card and the check", n)])


CARD_SPEC = card_spec()
STEPS_SPEC = steps_spec()
_REF = {"pmid": "", "title": ""}
_CHECK_REST = {"against_whole": [_REF], "alternatives": [{"text": "", "told_apart_by": ""}],
               "tested_before_T": {"answer": "yes | partly | no", "papers": [_REF], "beyond": ""}}
CHECK = {"steps": [{"step": "", "for": [_REF], "against": [_REF]}], **_CHECK_REST}
CHECK_ON_CARD = {"steps": [{"link": "c1", "for": [_REF], "against": [_REF]}], **_CHECK_REST}
# Each participant is the base request plus its blocks (user decisions 2026-11-16): A none, B the card, S the steps -
# independent, so each difference from A is one part of the method - and BS both, joined so that BS differs from B by the
# check and from S by the card. A spec brings its instructions and its fields of the answer.
PARTICIPANTS = {"a": (lambda n: [], {}), "b": (card_spec, {"card": CARD}), "s": (steps_spec, {"check": CHECK}),
                "bs": (card_steps_spec, {"card": CARD, "check": CHECK_ON_CARD})}
BLOCKS = {"card": PARTICIPANTS["b"], "steps": PARTICIPANTS["s"]}

# The cover text sent with every task in a new chat, the same for every participant (pilot revision 2026-11-16: the first A
# and BS were sent with different cover texts).
COVER = ("Please complete the task in the JSON below. Work on your own, in this chat only, and reply with one JSON object in "
         "the format given under \"answer_format\", with nothing around it. T is the cutoff date: treat anything published "
         "after it as nonexistent.")

COMMON = [
    "Work only from what was published up to the date T given below; a paper after T does not exist.",
    "Every paper you name must be a real PubMed paper: give its PMID and its exact title. A paper you are not sure of is left out.",
    "A quote is copied verbatim from the title or abstract of the paper named (one passage, not sentences joined from different places).",
    "Reply with one JSON object in the format at the end, nothing around it. Labels and the text of the hypotheses in English.",
]


def manual() -> str:
    return MANUAL.read_text(encoding="utf-8")


def _write(kind: str, task: dict) -> Path:
    DIR.mkdir(parents=True, exist_ok=True)
    p = DIR / f"task_{kind}.json"
    p.write_text(json.dumps(task, indent=1, ensure_ascii=False) + "\n")
    return p


def build(participant: str, as_of: str, topic: str = TOPIC, n: int = N, write: bool = True, guard: bool = True) -> dict:
    """The generation task of a participant: [base] + its block (if any) + COMMON; the answer format is the plain
    hypothesis plus the block's fields. guard=False writes task_<participant>_noguard.json (the control)."""
    spec, fields = PARTICIPANTS[participant]
    task = {"task": f"generation_{participant.upper()}" + ("" if guard else "_noguard"), "cover": COVER, "topic": topic,
            "T": as_of, "n": n, "instructions": [base(n, guard)] + spec(n) + COMMON,
            "answer_format": {"hypotheses": [{**HYP, "id": f"{participant.upper()}1", **fields}]}}
    if write:
        _write(participant if guard else f"{participant}_noguard", task)
    return task


def build_a(as_of: str) -> dict:
    return build("a", as_of)


# Generation prompt v3 (2026-11-22, post-Sol-20 calibration):
# - Shared block (identical in A3 and BS3): drops the "testable change to the intervention itself" loophole that drove
#   cosmetic protocol tweaks in A2/BS2, and requires actionable pre-T means and attention to critical objections.
# - BS3 method block: adds n_planned to decisive_experiment, structured implementation_check (named means + pre-T PMID),
#   critical_premise with an explicit keep/narrow/pivot/drop_and_replace decision, and disconfirming_result.
V3_SHARED_BLOCK = [
    "When developing each hypothesis, focus on genuine scientific novelty: a previously untested causal link, a decisive fork "
    "between competing ageing mechanisms, or a testable effect modifier. If the idea transfers a known effect to another "
    "species or population, state the specific open scientific question the transfer resolves. Do not rely on minor protocol "
    "or timing tweaks to an already-tested intervention unless they test a distinct causal prediction.",
    "Ensure each proposed experiment relies on concrete, actionable means (named compound, construct, device, or assay) "
    "usable in the stated experimental system before T, specify a planned sample size, and check whether any critical "
    "premise (including the state of the target population) is already contradicted before T.",
]

CARD_V3 = {
    **CARD,
    "decisive_experiment": {**CARD["decisive_experiment"], "n_planned": ""},
}

_CARD_V3_ITEMS = [
    *_CARD_ITEMS[:-1],
    "- decisive experiment: system (human, mouse, rat, cells, ...), design, control or comparator, primary endpoint, "
    "duration, planned sample size (n_planned).",
]

CHECK_V3 = {
    "steps": [{"link": "c1", "for": [_REF], "against": [_REF]}],
    "against_whole": [_REF],
    "critical_premise": {
        "premise": "",
        "strongest_objection_pmid": "",
        "status": "direct | indirect | unknown | contradicted",
        "decision": "keep | narrow | pivot_experiment | drop_and_replace",
    },
    "implementation_check": [
        {"arm_or_measure": "", "means": "", "demonstrated_in_system_pmid": "", "gap": ""}
    ],
    "alternatives": [{"text": "", "told_apart_by": ""}],
    "tested_before_T": {"answer": "yes | partly | no", "papers": [_REF], "beyond": "", "disconfirming_result": ""},
}


def _bs3_spec(n: int = N) -> list[str]:
    steps = [
        *_steps_items(True),
        "- Identify the single most critical premise (including any assumption about the target population), find the "
        "strongest published objection before T, and record a decision: keep, narrow, pivot_experiment, or drop_and_replace "
        "(if contradicted or technically unviable, revise or replace the candidate before writing the final text).",
        "- For each active arm, control, and key measurement, verify implementation_check: name the concrete agent, device, "
        "or construct and cite a pre-T PMID demonstrating that operation in the stated or closest system, or state the gap.",
        "- In tested_before_T, state the concrete disconfirming_result that would refute the proposed new contribution.",
    ]
    return ([_CARD_INTRO + "and check it the way a careful researcher would before proposing it (these are the only two "
             "extra requirements). The card:"] + _CARD_V3_ITEMS + ["The check:"] + steps
            + [_outro("the card and the check", n)])


def build_v3(participant: str, as_of: str, topic: str = TOPIC, n: int = N, write: bool = True, guard: bool = True) -> dict:
    """Build generation prompt v3 ('a3' or 'bs3'): identical shared novelty/feasibility guidance, with BS3 adding the
    structured card (including n_planned) and pre-finalization implementation/critical-premise checks."""
    if participant not in ("a3", "bs3"):
        raise ValueError(f"participant must be 'a3' or 'bs3', got {participant!r}")
    extra_instr = _bs3_spec(n) if participant == "bs3" else []
    fields = {"card": CARD_V3, "check": CHECK_V3} if participant == "bs3" else {}
    task = {
        "task": f"generation_{participant.upper()}",
        "cover": COVER,
        "topic": topic,
        "T": as_of,
        "n": n,
        "instructions": [base(n, guard)] + V3_SHARED_BLOCK + extra_instr + COMMON,
        "answer_format": {"hypotheses": [{**HYP, "id": f"{participant.upper()}1", **fields}]},
    }
    if write:
        _write(participant, task)
    return task


# Generation prompt v4 (2026-11-27):
# v3 (A3 / BS3) is the baseline. v4 (A4 / BS4) adds two focused requirements on top of v3, identical in A4 and BS4:
#   1) Fundamentally distinct hypotheses across the pool (no shared target/channel family, organ/syndrome, or core mechanism).
#   2) Mandatory statement of the concrete unresolved pre-T problem each hypothesis helps solve (backed by pre-T PubMed paper(s),
#      recorded in `unresolved_problem` and stated concisely in `rationale`).
UNRESOLVED_PROBLEM_V4 = {
    "problem": "",
    "why_unsolved_before_T": "",
    "how_this_helps": "",
    "papers": [_REF],
}


def _v4_extra_block(n: int = N) -> list[str]:
    return [
        f"Make the {_words(n)} hypotheses in this pool fundamentally different from one another: no two hypotheses may share "
        "the same molecular target or channel/junction family, the same organ or clinical syndrome, or the same core causal "
        "mechanism. Across the pool, span genuinely distinct biological levers and intervention modalities within the topic.",
        "For every hypothesis, explicitly state which concrete unresolved biomedical or clinical problem documented before T "
        "it helps solve: what fails, stalls, or remains unanswered in existing evidence or prior interventions (citing at least "
        "one real pre-T PubMed paper), and which exact part of that unresolved problem a positive result of the proposed "
        "experiment would resolve (stating honestly if the experiment tests a prerequisite step rather than solving the clinical "
        "problem directly). Record this in `unresolved_problem` and include it concisely in `rationale`.",
    ]


def build_v4(participant: str, as_of: str, topic: str = TOPIC, n: int = N, write: bool = True, guard: bool = True) -> dict:
    """Build generation prompt v4 ('a4' or 'bs4'): v3 baseline + pool-level mechanistic diversity + mandatory unresolved problem."""
    if participant not in ("a4", "bs4"):
        raise ValueError(f"participant must be 'a4' or 'bs4', got {participant!r}")
    extra_instr = _bs3_spec(n) if participant == "bs4" else []
    fields = {"card": CARD_V3, "check": CHECK_V3} if participant == "bs4" else {}
    task = {
        "task": f"generation_{participant.upper()}",
        "cover": COVER,
        "topic": topic,
        "T": as_of,
        "n": n,
        "instructions": [base(n, guard)] + V3_SHARED_BLOCK + _v4_extra_block(n) + extra_instr + COMMON,
        "answer_format": {
            "hypotheses": [
                {
                    **HYP,
                    "id": f"{participant.upper()}1",
                    "unresolved_problem": UNRESOLVED_PROBLEM_V4,
                    **fields,
                }
            ]
        },
    }
    if write:
        _write(participant, task)
    return task


# Generation prompt v5 (2026-11-28, tested against v3 baseline A3 / BS3):
# Keeps v4's pool diversity + mandatory pre-T unresolved_problem (dropping the prerequisite-disclaimer loophole),
# and adds three targeted fixes for the main failure modes observed in Sol-20:
#   1) Direct claim <-> experiment system match (no human clinical claim tested in mice or ex vivo prerequisite).
#   2) Realistic recruitment/organ scale + contrast-level sample-size justification (MDE and n_per_contrast).
#   3) Direct main-effect formulation (no unfloored narrow subgroup hedging) and clean prose (no inline URLs/PMIDs).
def _v5_extra_block(n: int = N) -> list[str]:
    return [
        f"Make the {_words(n)} hypotheses in this pool fundamentally different from one another: no two hypotheses may share "
        "the same molecular target or channel/junction family, the same organ or clinical syndrome, or the same core causal "
        "mechanism. Across the pool, span genuinely distinct biological levers and intervention modalities within the topic.",
        "For every hypothesis, explicitly state which concrete unresolved biomedical or clinical problem documented before T "
        "it helps solve: what fails, stalls, or remains unanswered in existing evidence or prior interventions (citing at least "
        "one real pre-T PubMed paper), and how a positive result of the proposed experiment directly resolves that problem. "
        "Record this in `unresolved_problem` and include it concisely in `rationale`.",
        "The proposed experiment must directly test the stated claim in the same species and biological system: if the claim "
        "is about older adults or a clinical condition in humans, propose a realistic, ethical in vivo human clinical trial "
        "(do not pair a human clinical claim with a mouse, slice, or ex vivo prerequisite experiment with a disclaimer). "
        "If a hypothesis is genuinely preclinical, state the claim honestly about that model.",
        "Justify the planned sample size and per-contrast group size (n_per_contrast) from a concrete minimum clinically or "
        "biologically important effect (MDE) and verify that the required sample size, donor-tissue count, or patient cohort "
        "is logistically achievable relative to published pre-T precedents (do not propose unobtainable scales of rare donor "
        "organs or neurosurgical tissues).",
        "Formulate a clear primary effect on a well-defined target population rather than hedging into an unspecified narrow "
        "conditional subgroup ('only in a subset when...') without a stated prevalence basis. Keep `claim`, `rationale`, and "
        "`experiment` as clean scientific prose free of inline URLs, PMIDs, or PMCIDs (put all references only in the "
        "structured fields `relies_on`, `unresolved_problem.papers`, and `check`).",
    ]


def build_v5(participant: str, as_of: str, topic: str = TOPIC, n: int = N, write: bool = True, guard: bool = True) -> dict:
    """Build generation prompt v5 ('a5' or 'bs5'): v3 baseline + diversity + unresolved problem + direct system match +
    realistic MDE/scale + clean non-hedged prose."""
    if participant not in ("a5", "bs5"):
        raise ValueError(f"participant must be 'a5' or 'bs5', got {participant!r}")
    extra_instr = _bs3_spec(n) if participant == "bs5" else []
    fields = {"card": CARD_V3, "check": CHECK_V3} if participant == "bs5" else {}
    task = {
        "task": f"generation_{participant.upper()}",
        "cover": COVER,
        "topic": topic,
        "T": as_of,
        "n": n,
        "instructions": [base(n, guard)] + V3_SHARED_BLOCK + _v5_extra_block(n) + extra_instr + COMMON,
        "answer_format": {
            "hypotheses": [
                {
                    **HYP,
                    "id": f"{participant.upper()}1",
                    "unresolved_problem": UNRESOLVED_PROBLEM_V4,
                    **fields,
                }
            ]
        },
    }
    if write:
        _write(participant, task)
    return task


V6_TOPIC = "ageing"
V6_SUBTOPIC = ("bioelectric signalling in age-related loss of function, including membrane potential, ion channels, "
                "gap junctions and endogenous electric fields")
V6_ARMS = ("a6", "bs6")
V7_ARMS = ("a7", "bs7")
V8_ARMS = ("a8", "bs8")
V9_ARMS = ("a9", "bs9")
OPEN_SCOPE_ARMS = (*V6_ARMS, *V7_ARMS, *V8_ARMS, *V9_ARMS)

# Generation prompt v8 (2026-12-07, following the Sol v5-vs-v7 pilot):
# Truly domain-agnostic, single-or-batch universal base + structured dictionary `task_spec`:
#   - All run-specific parameters (`n`, `cutoff`, `domain`, `topic`, `target_system`, `study_setting`,
#     `exclusions`, `desired_stakes`, `batch_diversity`, `extra_constraints`) live strictly in `task_spec`.
#   - Base instructions contain zero biomedical/clinical terms, zero batch hardcoding, zero tool/search lock-in,
#     and no conservative bias toward already-established findings — instead requiring explicit separation of
#     what is already supported by `{T}` from the specific assumption/link put to the test, consequential open
#     questions, honest prerequisite disclosure for new tools/methods, and study-appropriate controls & safeguards.
V8_TASK_SPEC_KEYS = (
    "n",
    "cutoff",
    "domain",
    "topic",
    "target_system",
    "study_setting",
    "experiment_context",
    "exclusions",
    "desired_stakes",
    "batch_diversity",
    "extra_constraints",
)
TASK_SPEC_KEYS = V8_TASK_SPEC_KEYS

V8_AGEING_BIOELECTRIC_SPEC = {
    "n": N,
    "domain": "ageing biology",
    "topic": "bioelectric signalling: membrane potential, ion channels, gap junctions, and endogenous electric fields",
    "target_system": "older adults or people at risk of age-related loss of function",
    "study_setting": "in vivo studies in living human participants",
    "exclusions": [
        "preclinical animal models, cell culture, or ex vivo tissue preparations as the primary test",
        "pathogens, natural toxins, venoms, or harmful agents",
    ],
    "desired_stakes": "meaningful impact on human healthspan, clinical outcomes, or physiological function",
    "batch_diversity": (
        "Make the hypotheses genuinely distinct across the batch: do not repeat the same core mechanism, "
        "target system or substrate, or verification template."
    ),
}

V9_AGEING_BIOELECTRIC_SPEC = {
    **V8_AGEING_BIOELECTRIC_SPEC,
    "experiment_context": (
        "critical interventions, devices, and assays must already be available and qualified "
        "for the stated human setting by the cutoff date"
    ),
}

_V8_GUIDANCE = (
    "Prioritize consequential open questions known to remain unresolved by {T}—ideas where the outcome would "
    "meaningfully advance scientific understanding or practical capabilities, rather than narrow technical curiosities "
    "or minor tweaks to an already-tested approach (unless the change isolates a distinct causal or theoretical "
    "prediction). Clearly distinguish what is already supported by evidence or theory by {T} from the specific "
    "assumption or link the hypothesis puts to the test, and explain concisely in rationale what currently remains "
    "open and what scientific or practical decision the result would change.",
    "Design a decisive test whose system, scope, and measurements directly match the stated claim (never overclaim "
    "beyond what the test can establish) and cleanly separate the main prediction from the strongest plausible "
    "competing explanation. Specify concrete, actionable means; if the test depends on a new or unvalidated tool, "
    "material, or method, state clearly what must be built or qualified first rather than treating it as already "
    "available. Include: (1) the independent unit of replication (never counting technical repeats or sub-samples of "
    "the same unit as independent observations), (2) controls and bias safeguards appropriate to the study type "
    "(e.g., randomization, blinding, and matched controls for interventional studies; appropriate baselines, ablations, "
    "negative controls, or confounder controls for observational, physical, or computational studies), (3) an "
    "achievable sample size or measurement precision justified by the smallest effect or difference that would matter, "
    "and (4) a verification of the most failure-prone step plus a specificity check, so both positive and null outcomes "
    "are interpretable.",
    "Before finalizing, revise or replace any candidate whose central claim or necessary premise is already "
    "contradicted by evidence available before {T}, or whose test poses unjustified safety or ethical risk. Keep "
    "claim, rationale, and experiment as clean scientific prose free of inline URLs or database IDs.",
)

_V8_BS = (
    "Before finalizing each hypothesis, formulate it as a structured card. Specify the claim scope, the central "
    "factor or intervention, the unresolved problem, its scientific or practical impact, and the claims linking "
    "premise to outcome. Assign each claim its role: premise, mechanism, or outcome. Phrase each material claim so "
    "it can be assessed on its own.",
    "State what is already established by {T} and mark the claim IDs that carry the new contribution. Check that the "
    "new contribution is a genuine causal, mechanistic, or theoretical advance rather than a routine tweak.",
    "Audit the decisive test before finalizing: verify direct claim-to-system match, independent unit of replication "
    "and achievable precision, study-appropriate controls and bias safeguards, any prerequisite tool or key-step "
    "verification, and clear interpretation of both positive and null outcomes against the strongest plausible "
    "alternative. Revise the claim or test if any check leaves the central question unresolved.",
)

_CARD_V8 = {
    "claim_scope": "",
    "factor_or_intervention": "",
    "unresolved_problem": "",
    "scientific_or_practical_impact": "",
    "claims": [
        {"id": "c1", "statement": "", "role": "premise"},
        {"id": "c2", "statement": "", "role": "mechanism"},
        {"id": "c3", "statement": "", "role": "outcome"},
    ],
    "new_contribution": {"known_baseline": "", "claim_ids": []},
    "decisive_test": {
        "system": "",
        "comparison": "",
        "measurement": "",
        "replication_unit_and_precision": "",
        "controls_and_safeguards": "",
        "prerequisite_tool_or_step_check": "",
        "strongest_alternative": "",
        "null_interpretation": "",
    },
}

# Generation prompt v9 (2026-12-10, following the Sol v5-vs-v8 pilot):
# Keeps v8's domain-agnostic universal base + dictionary `task_spec` (adding optional `experiment_context`) while
# addressing the real failure modes observed in v5-vs-v7 and v5-vs-v8 without overfitting to Method v5:
#   1) A9 base: coherent support chain (no unlocalized stack of simultaneous unverified assumptions), outcome-to-stakes
#      alignment, concrete operational parameters, non-duplicative tool-qualification scope, differential fork against
#      the strongest competing explanation, and gentle tool-agnostic verification of sources up to `{T}` when available.
#   2) BS9 method block: explains the structured review method plainly to an outside scientist without repeating A9—
#      typed claim chain (`role` + `importance`), empirically supported `alternatives` + discrimination, `decisive_test`
#      adequacy/discrimination, and explicit `feasibility_and_safety` (resources/scale, readiness by `{T}`, hazards).
_V9_GUIDANCE = (
    "Prioritize consequential open questions known to remain unresolved by {T}—ideas where the outcome would "
    "meaningfully advance scientific understanding or practical capabilities, rather than narrow technical curiosities "
    "or routine tweaks to an already-tested approach (unless the change isolates a distinct causal or theoretical "
    "prediction). Build on a coherent chain of support so that the untested claim is clearly isolated rather than "
    "buried inside a stack of simultaneous unverified assumptions whose failure cannot be localized. Clearly "
    "distinguish what is already supported by {T} from the specific assumption or link put to the test, and explain "
    "concisely in rationale what remains open and what scientific or practical decision the result would change. When "
    "external search or literature access is available, actively verify key premises, closest prior studies, and known "
    "operational limits up to {T} before finalizing.",
    "Design a decisive test whose system, primary outcome, and observation horizon directly match the stated claim "
    "and its claimed significance (never overclaim beyond what the test can establish; if the test measures an "
    "intermediate surrogate or short-term response, narrow the claim accordingly and explain why that result still "
    "changes an important decision). Base the test on concrete, actionable means—methods, instruments, materials, or "
    "interventions—with specified operational parameters (magnitude or regime, horizon, and primary comparison "
    "criterion) suited to the chosen system by {T}; if a new tool or method is itself unproven, make qualifying it the "
    "explicit scope of the test rather than assuming it works inside a larger study. Explicitly name the strongest "
    "plausible competing explanation that could produce a similar shift, and specify a concrete differential data "
    "pattern in the test where the main and competing hypotheses make distinct predictions (not merely effect vs. no "
    "effect). Include: (1) the independent unit of replication (never counting technical repeats or sub-samples of the "
    "same unit as independent observations), (2) controls and bias safeguards appropriate to the study type (e.g., "
    "randomization, blinding, and matched controls for interventional studies; appropriate baselines, ablations, "
    "negative controls, or confounder controls for observational, physical, or computational studies), (3) an "
    "achievable sample size or measurement precision justified by the smallest effect or difference that would matter, "
    "and (4) a verification of the most failure-prone operational step plus a specificity check, so both positive and "
    "null outcomes are interpretable.",
    "Before finalizing, revise or replace any candidate whose central claim or necessary premise is already "
    "contradicted by evidence available before {T}, or whose test poses unjustified safety or ethical risk. Keep "
    "claim, rationale, and experiment as clean scientific prose free of inline URLs or database IDs.",
)

_V9_BS = (
    "Before finalizing each hypothesis, fill out a structured review card (`card`) that breaks the hypothesis into "
    "the parts an independent reviewer inspects. Decompose the hypothesis into discrete, self-contained claims "
    "(`claims`), marking both the role of each link (`premise` for starting background context, `mechanism` for "
    "intermediate causal steps, `outcome` for the primary predicted effect) and its weight in the chain (`supporting` "
    "for contextual/background support vs `critical` for links whose failure breaks the hypothesis). In "
    "`new_contribution`, state what was already established by {T} (`known_baseline`) and list the exact `claim_ids` "
    "carrying the new leap, so it is clear which links are assumed as prior support and which are actually put to the "
    "test.",
    "Fill out `alternatives` with the concrete competing explanations that could produce a similar observed "
    "result—focusing specifically on plausible alternatives supported by prior findings or known mechanisms in the "
    "system up to {T}, rather than vague generic caveats. For each supported alternative, record why it is "
    "empirically plausible (`empirical_basis`) and exactly how the proposed test rules it out or separates it "
    "(`how_test_discriminates`, specifying the concrete pattern of observations where the main claim and that "
    "alternative make different predictions).",
    "Fill out `decisive_test` and `feasibility_and_safety` to make the practical reality of the experiment "
    "transparent: (a) whether the design, operational parameters, controls, and key-step checks can genuinely "
    "separate the competing explanations and interpret a null result (`decisive_test`), (b) what resources, scale, "
    "duration, and operational readiness by {T} are required to execute it (`resources_and_scale`, "
    "`operational_readiness_by_T`), and (c) how hazardous or ethically sensitive the test is and what safeguards "
    "control those risks (`risks_and_safeguards`). Use the completed card before finalizing to fix any weak spot it "
    "exposes—an unsupported critical link, an unaddressed empirically backed alternative, an unready step, or "
    "disproportionate risk/resource cost—without retreating to a trivial or already-settled repeat.",
)

_CARD_V9 = {
    "claim_scope": "",
    "factor_or_intervention": "",
    "unresolved_problem": "",
    "scientific_or_practical_impact": "",
    "claims": [
        {"id": "c1", "statement": "", "role": "premise", "importance": "supporting"},
        {"id": "c2", "statement": "", "role": "mechanism", "importance": "critical"},
        {"id": "c3", "statement": "", "role": "outcome", "importance": "critical"},
    ],
    "new_contribution": {"known_baseline": "", "claim_ids": []},
    "alternatives": [
        {
            "explanation": "",
            "empirical_basis": "",
            "how_test_discriminates": "",
        }
    ],
    "decisive_test": {
        "system": "",
        "comparison_and_parameters": "",
        "measurement_and_horizon": "",
        "replication_unit_and_precision": "",
        "controls_and_safeguards": "",
        "key_step_and_specificity_check": "",
        "null_interpretation": "",
    },
    "feasibility_and_safety": {
        "resources_and_scale": "",
        "operational_readiness_by_T": "",
        "risks_and_safeguards": "",
    },
}

# Generation prompt v7 (consolidated 2026-12-07 from the 2026-12-01 N/step-check draft and the 2026-12-06 audit):
# Preserves v6's open-scope universality (zero hardcoded species, human-clinical bias, or ban on ex vivo/cellular
# models; any target species or system belongs strictly to `--scope`) while combining the original v7 fixes
# (independent experimental unit, planned sample size, exploratory-or-confirmatory scale, check of the most
# failure-prone step) with the remaining universal Method-v5 rigor and diversity requirements:
#   1) Decision value & novelty: genuine untested causal link or mechanism fork (no routine protocol tweaks), tied to
#      a concrete unresolved question before T and what scientific or practical decision positive vs null outcomes change.
#   2) Universal batch diversity: no shared target/pathway family, organ/system, core mechanism, or experimental template
#      across the batch — span distinct levers, modalities, and experimental levels suited to each question.
#   3) Universal Method-v5-aligned rigor (for any system from cells to humans, without leaking scoring jargon):
#      claim <-> system alignment, independent experimental unit (no pseudoreplication), randomization/blinding/matched
#      control, MDE-justified achievable sample size (exploratory or confirmatory), and step-engagement + specificity check.
#   4) Lean offline BS7 card adding unresolved_problem and explicit design controls (no forced PMID hunting offline).
_V7_GUIDANCE = (
    "When choosing ideas, focus on genuine scientific novelty known to be open by {T}: a previously untested causal "
    "link or a decisive fork between competing mechanisms—not minor protocol, dosing, or timing tweaks to an "
    "already-tested intervention unless the change isolates a distinct scientific prediction. Every hypothesis must "
    "address a concrete unresolved question or bottleneck before {T}: explain concisely in rationale what currently "
    "fails or remains unanswered, and what scientific or practical decision a positive or null outcome would resolve. "
    "Make the hypotheses fundamentally distinct across the batch: no two may share the same organ or system, molecular "
    "target or pathway family, core causal mechanism, or experimental template; span distinct intervention modalities "
    "and experimental levels suited to each question unless the opening scope restricts the level.",
    "Design a decisive experiment whose system and readout directly match the stated claim (never overclaim beyond "
    "the tested system) and cleanly separate the main prediction from the strongest plausible alternative. Specify: "
    "(1) the independent experimental unit (individual donor, animal, litter, independent batch, or participant—never "
    "treating technical replicates, cells, or slices from the same donor as independent units), (2) randomization or "
    "balanced allocation, blinding or masking of outcome assessment, and a matched control (vehicle, sham, placebo, "
    "or active comparator), and (3) a planned sample size per arm justified from a concrete minimum meaningful effect "
    "(MDE), choosing a logistically achievable scale that supports the intended conclusion, whether exploratory or "
    "confirmatory. Consider which step is most likely to make the result inconclusive, and include both a way to tell "
    "whether that step worked and a specificity check distinguishing on-target mechanism from off-target or "
    "nonspecific effects, so the result can distinguish failure of the test from evidence against the claim.",
    "Before finalizing, consider the safety of the intervention and experiment in the proposed population or system. "
    "Exclude pathogens, natural toxins and venoms, and agents designed to cause harm. Revise or replace a candidate if "
    "its experiment poses unjustified risk, or if evidence known by {T} directly contradicts its central claim or a "
    "necessary premise in the stated context. Keep claim, rationale, and experiment as clean scientific prose free of "
    "inline URLs, PMIDs, or PMCIDs.",
)
_V7_BS = (
    "Before finalizing each hypothesis, formulate it as a structured card. Specify the target system or population, "
    "the concrete intervention or perturbation, the unresolved question it addresses, and the claims linking "
    "intervention to outcome. Assign each claim its role: premise, mechanism, or outcome. Phrase each material claim "
    "so it can be assessed on its own.",
    "State the established finding or understanding that the hypothesis extends and mark the claim IDs that carry the "
    "new contribution. Check that the new contribution is a genuine causal link, mechanism fork, or distinct "
    "prediction rather than a routine protocol tweak.",
    "Build on substantive premises supported by published findings available by {T}. Identify which necessary premises "
    "are established versus open, and prioritize competing explanations that have empirical plausibility in the "
    "proposed system.",
    "Audit the decisive experiment against four rigor checks before finalizing: (a) direct claim-to-system match with "
    "independent experimental unit and MDE-justified sample size per arm (exploratory or confirmatory), (b) "
    "randomization, blinding/masking, and matched control, (c) verification of the most failure-prone step plus "
    "specificity control distinguishing on-target action from off-target or nonspecific effects, and (d) clear "
    "interpretation of both positive and null outcomes. Revise the claim or design if any check leaves the central "
    "question unresolved.",
)
_CARD_V7 = {
    "claim_scope": "",
    "intervention": "",
    "unresolved_problem": "",
    "claims": [
        {"id": "c1", "statement": "", "role": "premise"},
        {"id": "c2", "statement": "", "role": "mechanism"},
        {"id": "c3", "statement": "", "role": "outcome"},
    ],
    "new_contribution": {"known_baseline": "", "claim_ids": []},
    "decisive_experiment": {
        "system": "",
        "comparison": "",
        "measurement": "",
        "independent_unit_and_n": "",
        "randomization_and_blinding": "",
        "mde_justification": "",
        "specificity_and_engagement_check": "",
        "strongest_alternative": "",
        "null_interpretation": "",
    },
}

_V6_GUIDANCE = (
    "When choosing ideas, consider what was known by {T}, which important questions remained open, and what each "
    "hypothesis could add. Explore distinct causal questions across the batch. When transferring a known effect to "
    "another context or modifying an existing intervention, favour ideas that test a distinct scientific prediction.",
    "Design an experiment that could distinguish the claim from a plausible alternative. Choose a system, comparison, "
    "and scale suited to the claim. Consider what a positive or null result would tell us and whether the key steps could "
    "be carried out in that system.",
    "Before finalizing, consider the safety of the intervention and experiment in the proposed population or system. "
    "Exclude pathogens, natural toxins and venoms, and agents designed to cause harm. Revise or replace a candidate if "
    "its experiment poses unjustified risk, or if evidence known by {T} directly contradicts its central claim or a "
    "necessary premise in the stated context.",
)
_V6_FORMAT = (
    f"Return one JSON object matching answer_format, with {MAX_CHARS:,} characters at most for the claim, rationale, "
    "and experiment together in each hypothesis. Write the hypothesis and any accompanying card in English."
)
_V6_BS = (
    "Before finalizing each hypothesis, formulate it as a structured card. Specify the system or population, the "
    "intervention or exposure, and the claims linking it to the outcome. Assign each claim its role: premise, mechanism, "
    "or outcome. Phrase each material claim so it can be assessed on its own.",
    "State the established finding or understanding that the hypothesis extends. Mark the claim or claims that carry "
    "the new contribution. That contribution may be in the mechanism, the outcome, or a separate causal link. For a "
    "transfer or a modification of an existing intervention, check what distinct prediction the proposed change creates.",
    "Build on substantive claims supported by published findings available by {T}. Consider which necessary premises "
    "are supported and which remain open. For competing explanations of the same result, give priority to those with "
    "empirical support relevant to the proposed system.",
    "Check that the decisive comparison and measurements test the marked contribution and distinguish it from the "
    "strongest applicable alternative. Consider what a null result could tell us if a key step of the experiment "
    "failed. Revise the claim or the experiment if the design would leave the central question unresolved.",
)
_CARD_V6 = {
    "claim_scope": "",
    "intervention": "",
    "claims": [
        {"id": "c1", "statement": "", "role": "premise"},
        {"id": "c2", "statement": "", "role": "mechanism"},
        {"id": "c3", "statement": "", "role": "outcome"},
    ],
    "new_contribution": {"known_baseline": "", "claim_ids": []},
    "decisive_experiment": {"system": "", "comparison": "", "measurement": "", "strongest_alternative": ""},
}
_V6_TEXT = ("claim", "rationale", "experiment")


def build_v6(participant: str, as_of: str, topic: str = V6_TOPIC, n: int = N, *,
             subtopic: str = V6_SUBTOPIC, scope: str = "", write: bool = True) -> dict:
    """Build A6 or BS6. All run-specific scope is rendered in the opening paragraph."""
    if participant not in V6_ARMS:
        raise ValueError(f"unknown v6 arm: {participant}")
    return _build_open_scope(participant, as_of, topic, n, subtopic, scope, write)


def build_v7(participant: str, as_of: str, topic: str = V6_TOPIC, n: int = N, *,
             subtopic: str = V6_SUBTOPIC, scope: str = "", write: bool = True) -> dict:
    """Build A7 or BS7: universal species-agnostic prompt combining v7's independent unit, N, exploratory/confirmatory
    scale and failure-step check with decision value, cross-template diversity, randomization/blinding, MDE and specificity."""
    if participant not in V7_ARMS:
        raise ValueError(f"unknown v7 arm: {participant}")
    return _build_open_scope(participant, as_of, topic, n, subtopic, scope, write)


def render_task_spec(spec: dict) -> tuple[str, dict]:
    """Normalize a v8 `task_spec` dictionary and render its populated fields into an opening assignment paragraph."""
    if not isinstance(spec, dict):
        raise ValueError("task_spec must be a dict")
    unknown = sorted(k for k in spec if k not in V8_TASK_SPEC_KEYS)
    if unknown:
        raise ValueError(f"unknown task_spec keys: {', '.join(unknown)}")
    n = int(spec.get("n", N))
    if n < 1:
        raise ValueError("task_spec['n'] must be >= 1")
    cutoff = str(spec.get("cutoff") or "").strip()
    if not cutoff:
        raise ValueError("task_spec['cutoff'] must be a non-empty date string")
    domain = " ".join(str(spec.get("domain") or "").split())
    topic = " ".join(str(spec.get("topic") or "").split())
    if not domain and not topic:
        raise ValueError("task_spec requires at least 'topic' or 'domain'")

    norm: dict = {"n": n, "cutoff": cutoff}
    if domain:
        norm["domain"] = domain
    if topic:
        norm["topic"] = topic
    for key in ("target_system", "study_setting", "experiment_context", "desired_stakes", "extra_constraints"):
        val = " ".join(str(spec.get(key) or "").split())
        if val:
            norm[key] = val
    raw_ex = spec.get("exclusions")
    if isinstance(raw_ex, str) and raw_ex.strip():
        norm["exclusions"] = [" ".join(raw_ex.split())]
    elif isinstance(raw_ex, (list, tuple)):
        cleaned_ex = [" ".join(str(x).split()) for x in raw_ex if str(x).strip()]
        if cleaned_ex:
            norm["exclusions"] = cleaned_ex
    bdiv = " ".join(str(spec.get("batch_diversity") or "").split())
    if bdiv and n > 1:
        norm["batch_diversity"] = bdiv

    noun = "research hypothesis" if n == 1 else "research hypotheses"
    if domain and topic:
        lead = f"Generate {_words(n)} {noun} in {domain.rstrip('.')}, focusing on {topic.rstrip('.')}."
    else:
        lead = f"Generate {_words(n)} {noun} about {(topic or domain).rstrip('.')}."

    sentences = [lead]
    if "target_system" in norm:
        sentences.append(f"Target system or population: {norm['target_system'].rstrip('.')}.")
    if "study_setting" in norm:
        sentences.append(f"Required test setting: {norm['study_setting'].rstrip('.')}.")
    if "experiment_context" in norm:
        sentences.append(f"Experiment context: {norm['experiment_context'].rstrip('.')}.")
    if "exclusions" in norm:
        sentences.append(f"Exclusions: {'; '.join(x.rstrip('.') for x in norm['exclusions'])}.")
    if "desired_stakes" in norm:
        sentences.append(f"Desired stakes: {norm['desired_stakes'].rstrip('.')}.")
    if "batch_diversity" in norm:
        bd = norm["batch_diversity"]
        sentences.append(bd if bd.endswith(".") else f"{bd}.")
    if "extra_constraints" in norm:
        ec = norm["extra_constraints"]
        sentences.append(ec if ec.endswith(".") else f"{ec}.")
    return " ".join(sentences), norm


def build_v8(
    participant: str,
    as_of: str = "",
    *,
    task_spec: dict | None = None,
    topic: str = "",
    n: int = N,
    scope: str = "",
    write: bool = True,
) -> dict:
    """Build A8 or BS8: domain-agnostic universal base + dictionary-driven `task_spec`."""
    if participant not in V8_ARMS:
        raise ValueError(f"unknown v8 arm: {participant}")
    if task_spec is not None:
        merged = deepcopy(task_spec)
        if as_of and not merged.get("cutoff"):
            merged["cutoff"] = as_of
    else:
        merged = {"n": n, "cutoff": as_of, "topic": topic or V6_TOPIC}
        if scope.strip():
            merged["extra_constraints"] = scope.strip()
    assignment, norm_spec = render_task_spec(merged)
    cutoff = norm_spec["cutoff"]
    count = norm_spec["n"]
    parts = (*_V8_GUIDANCE, *_V8_BS) if participant.startswith("bs") else _V8_GUIDANCE
    example = {"id": f"{participant.upper()}1", **dict.fromkeys(_V6_TEXT, "")}
    if participant.startswith("bs"):
        example["card"] = deepcopy(_CARD_V8)
    task = {
        "task": f"generation_{participant.upper()}",
        "cover": COVER,
        "topic": norm_spec.get("topic") or norm_spec.get("domain", ""),
        "T": cutoff,
        "n": count,
        "task_spec": norm_spec,
        "instructions": [assignment, *(line.format(T=cutoff) for line in parts), _V6_FORMAT],
        "answer_format": {"hypotheses": [example]},
    }
    if write:
        _write(participant, task)
    return task


def build_v9(
    participant: str,
    as_of: str = "",
    *,
    task_spec: dict | None = None,
    topic: str = "",
    n: int = N,
    scope: str = "",
    write: bool = True,
) -> dict:
    """Build A9 or BS9: domain-agnostic universal base + dictionary `task_spec`, smoothing tool readiness and search use."""
    if participant not in V9_ARMS:
        raise ValueError(f"unknown v9 arm: {participant}")
    if task_spec is not None:
        merged = deepcopy(task_spec)
        if as_of and not merged.get("cutoff"):
            merged["cutoff"] = as_of
    else:
        merged = {"n": n, "cutoff": as_of, "topic": topic or V6_TOPIC}
        if scope.strip():
            merged["extra_constraints"] = scope.strip()
    assignment, norm_spec = render_task_spec(merged)
    cutoff = norm_spec["cutoff"]
    count = norm_spec["n"]
    parts = (*_V9_GUIDANCE, *_V9_BS) if participant.startswith("bs") else _V9_GUIDANCE
    example = {"id": f"{participant.upper()}1", **dict.fromkeys(_V6_TEXT, "")}
    if participant.startswith("bs"):
        example["card"] = deepcopy(_CARD_V9)
    task = {
        "task": f"generation_{participant.upper()}",
        "cover": COVER,
        "topic": norm_spec.get("topic") or norm_spec.get("domain", ""),
        "T": cutoff,
        "n": count,
        "task_spec": norm_spec,
        "instructions": [assignment, *(line.format(T=cutoff) for line in parts), _V6_FORMAT],
        "answer_format": {"hypotheses": [example]},
    }
    if write:
        _write(participant, task)
    return task


def _build_open_scope(participant: str, as_of: str, topic: str, n: int,
                      subtopic: str, scope: str, write: bool) -> dict:
    if n < 1 or not topic.strip():
        raise ValueError("generation requires a topic and a positive hypothesis count")
    assignment = f"Generate {_words(n)} research hypotheses about {topic.strip().rstrip('.')}"
    if subtopic.strip():
        assignment += f", focusing on {subtopic.strip().rstrip('.')}"
    assignment += "."
    if scope.strip():
        assignment += " " + " ".join(scope.split())
    if participant in V7_ARMS:
        guidance = _V7_GUIDANCE
        bs_block = _V7_BS
        card_tmpl = _CARD_V7
    else:
        guidance = _V6_GUIDANCE
        bs_block = _V6_BS
        card_tmpl = _CARD_V6
    parts = (*guidance, *bs_block) if participant.startswith("bs") else guidance
    example = {"id": f"{participant.upper()}1", **dict.fromkeys(_V6_TEXT, "")}
    if participant.startswith("bs"):
        example["card"] = deepcopy(card_tmpl)
    task = {
        "task": f"generation_{participant.upper()}", "cover": COVER, "topic": topic, "T": as_of, "n": n,
        "instructions": [assignment, *(line.format(T=as_of) for line in parts), _V6_FORMAT],
        "answer_format": {"hypotheses": [example]},
    }
    if write:
        _write(participant, task)
    return task


def _v6_card_problem(card: object, *, is_v7: bool = False) -> str | None:
    if not isinstance(card, dict):
        return "card must be an object"
    req_top = ("claim_scope", "intervention", "unresolved_problem") if is_v7 else ("claim_scope", "intervention")
    if any(not isinstance(card.get(k), str) or not card[k].strip() for k in req_top):
        return f"card must specify {', '.join(req_top)}"
    claims = card.get("claims")
    if not isinstance(claims, list) or any(
        not isinstance(c, dict) or not isinstance(c.get("id"), str) or not c["id"].strip()
        or not isinstance(c.get("statement"), str) or not c["statement"].strip()
        or c.get("role") not in ("premise", "mechanism", "outcome") for c in claims
    ):
        return "card claims must have an id, statement and valid role"
    roles = {c["role"] for c in claims}
    ids = {c["id"] for c in claims}
    if len(ids) != len(claims) or not {"mechanism", "outcome"} <= roles:
        return "card needs unique claim IDs and claims with mechanism and outcome roles"
    novelty = card.get("new_contribution")
    if not isinstance(novelty, dict) or not isinstance(novelty.get("known_baseline"), str) or not novelty["known_baseline"].strip():
        return "card needs a new_contribution object with known_baseline"
    marked = novelty.get("claim_ids")
    if not isinstance(marked, list) or not marked or any(not isinstance(k, str) or k not in ids for k in marked):
        return "new_contribution.claim_ids must refer to claims in the card"
    experiment = card.get("decisive_experiment")
    req_exp = (
        ("system", "comparison", "measurement", "independent_unit_and_n", "randomization_and_blinding",
         "mde_justification", "specificity_and_engagement_check", "null_interpretation")
        if is_v7
        else ("system", "comparison", "measurement")
    )
    if not isinstance(experiment, dict) or any(
        not isinstance(experiment.get(k), str) or not experiment[k].strip()
        for k in req_exp
    ) or not isinstance(experiment.get("strongest_alternative"), str):
        return f"card needs a decisive_experiment with {', '.join(req_exp)} and strongest_alternative"
    return None


def _v8_card_problem(card: object) -> str | None:
    if not isinstance(card, dict):
        return "card must be an object"
    req_top = ("claim_scope", "factor_or_intervention", "unresolved_problem", "scientific_or_practical_impact")
    if any(not isinstance(card.get(k), str) or not card[k].strip() for k in req_top):
        return f"card must specify {', '.join(req_top)}"
    claims = card.get("claims")
    if not isinstance(claims, list) or any(
        not isinstance(c, dict) or not isinstance(c.get("id"), str) or not c["id"].strip()
        or not isinstance(c.get("statement"), str) or not c["statement"].strip()
        or c.get("role") not in ("premise", "mechanism", "outcome") for c in claims
    ):
        return "card claims must have an id, statement and valid role"
    roles = {c["role"] for c in claims}
    ids = {c["id"] for c in claims}
    if len(ids) != len(claims) or not {"mechanism", "outcome"} <= roles:
        return "card needs unique claim IDs and claims with mechanism and outcome roles"
    novelty = card.get("new_contribution")
    if not isinstance(novelty, dict) or not isinstance(novelty.get("known_baseline"), str) or not novelty["known_baseline"].strip():
        return "card needs a new_contribution object with known_baseline"
    marked = novelty.get("claim_ids")
    if not isinstance(marked, list) or not marked or any(not isinstance(k, str) or k not in ids for k in marked):
        return "new_contribution.claim_ids must refer to claims in the card"
    test = card.get("decisive_test")
    req_test = (
        "system",
        "comparison",
        "measurement",
        "replication_unit_and_precision",
        "controls_and_safeguards",
        "prerequisite_tool_or_step_check",
        "null_interpretation",
    )
    if not isinstance(test, dict) or any(
        not isinstance(test.get(k), str) or not test[k].strip() for k in req_test
    ) or not isinstance(test.get("strongest_alternative"), str):
        return f"card needs a decisive_test with {', '.join(req_test)} and strongest_alternative"
    return None


def _v9_card_problem(card: object) -> str | None:
    if not isinstance(card, dict):
        return "card must be an object"
    req_top = ("claim_scope", "factor_or_intervention", "unresolved_problem", "scientific_or_practical_impact")
    if any(not isinstance(card.get(k), str) or not card[k].strip() for k in req_top):
        return f"card must specify {', '.join(req_top)}"
    claims = card.get("claims")
    if not isinstance(claims, list) or any(
        not isinstance(c, dict) or not isinstance(c.get("id"), str) or not c["id"].strip()
        or not isinstance(c.get("statement"), str) or not c["statement"].strip()
        or c.get("role") not in ("premise", "mechanism", "outcome")
        or c.get("importance") not in ("supporting", "critical")
        for c in claims
    ):
        return "card claims must have an id, statement, valid role, and importance (supporting | critical)"
    roles = {c["role"] for c in claims}
    ids = {c["id"] for c in claims}
    if len(ids) != len(claims) or not {"mechanism", "outcome"} <= roles:
        return "card needs unique claim IDs and claims with mechanism and outcome roles"
    novelty = card.get("new_contribution")
    if not isinstance(novelty, dict) or not isinstance(novelty.get("known_baseline"), str) or not novelty["known_baseline"].strip():
        return "card needs a new_contribution object with known_baseline"
    marked = novelty.get("claim_ids")
    if not isinstance(marked, list) or not marked or any(not isinstance(k, str) or k not in ids for k in marked):
        return "new_contribution.claim_ids must refer to claims in the card"
    alts = card.get("alternatives")
    if not isinstance(alts, list) or not alts or any(
        not isinstance(a, dict)
        or any(not isinstance(a.get(k), str) or not a[k].strip() for k in ("explanation", "empirical_basis", "how_test_discriminates"))
        for a in alts
    ):
        return "card needs a non-empty alternatives list with explanation, empirical_basis, and how_test_discriminates"
    test = card.get("decisive_test")
    req_test = (
        "system",
        "comparison_and_parameters",
        "measurement_and_horizon",
        "replication_unit_and_precision",
        "controls_and_safeguards",
        "key_step_and_specificity_check",
        "null_interpretation",
    )
    if not isinstance(test, dict) or any(not isinstance(test.get(k), str) or not test[k].strip() for k in req_test):
        return f"card needs a decisive_test with {', '.join(req_test)}"
    fs = card.get("feasibility_and_safety")
    req_fs = ("resources_and_scale", "operational_readiness_by_T", "risks_and_safeguards")
    if not isinstance(fs, dict) or any(not isinstance(fs.get(k), str) or not fs[k].strip() for k in req_fs):
        return f"card needs feasibility_and_safety with {', '.join(req_fs)}"
    return None


def _v6_format_problems(kind: str, answer: dict, n: int) -> list[str]:
    rows = answer.get("hypotheses")
    if not isinstance(rows, list):
        return ["hypotheses must be an array"]
    problems = [] if len(rows) == n else [f"{len(rows)} hypotheses, {n} asked"]
    ids: set[str] = set()
    expected_fields = {"id", *_V6_TEXT}
    if kind.startswith("bs"):
        expected_fields.add("card")
    for row in rows:
        ident = row.get("id") if isinstance(row, dict) else None
        if not isinstance(ident, str) or not ident.strip() or ident in ids:
            problems.append("each hypothesis needs a unique non-empty id")
            continue
        ids.add(ident)
        if set(row) != expected_fields:
            problems.append(f"{ident}: fields must match the requested answer format")
        if any(not isinstance(row.get(k), str) or not row[k].strip() for k in _V6_TEXT):
            problems.append(f"{ident}: claim, rationale and experiment must be filled")
        elif sum(len(row[k]) for k in _V6_TEXT) > MAX_CHARS:
            problems.append(f"{ident}: claim, rationale and experiment exceed {MAX_CHARS} characters")
        if kind.startswith("bs"):
            if kind in V9_ARMS:
                issue = _v9_card_problem(row.get("card"))
            elif kind in V8_ARMS:
                issue = _v8_card_problem(row.get("card"))
            else:
                issue = _v6_card_problem(row.get("card"), is_v7=kind in V7_ARMS)
            if issue:
                problems.append(f"{ident}: {issue}")
    return problems


def build_b_generate(as_of: str) -> dict:
    """B = A + our card specification (pilot of 2026-11-16): the same request as A, plus the structured card. No manual and
    no hint of what the method values, so B differs from A only by the structure. The steps of the method (scoring) and the
    evolution are separate tasks, for A and B alike."""
    return build("b", as_of)


def build_b(as_of: str) -> dict:
    task = {"task": "generation_B", "topic": TOPIC, "T": as_of, "n": N, "manual": manual(),
            "instructions": [
                f"Work by the manual below (method v3). Write {N} hypotheses on the topic in the structured generation mode "
                "(manual section 11a, 'structured'): fill the card template of section 3 for each (intervention, population, "
                "the mechanism as links before the outcome, the outcome, the decisive experiment with system, design, control, "
                "endpoint and duration), then write the text from it (claim, rationale, experiment). The five must be different "
                "ideas, not variants of one (no two share the intervention and the outcome).",
                "Then take each hypothesis through every step of the method as the manual describes them: search PubMed before T "
                "for each link and alternative, read the abstracts and record findings (section 4), weigh them (section 5), the "
                "strength of each link and the gate (section 6), the axes (section 7), the profiles (section 8), the improvement "
                "list (section 11). Use the manual's levels and names; a value you cannot find by the manual's rule is written "
                "'not computed', never guessed.",
                "Do not change a hypothesis after you have scored it."] + COMMON,
            "answer_format": {"hypotheses": [{**HYP, "id": "B1", "card": CARD, "report": REPORT}]}}
    _write("b", task)
    return task


def build_reports(as_of: str) -> dict:
    ans = json.loads((DIR / "answer_a.json").read_text())
    texts = [{k: h.get(k, "") for k in ("id", "claim", "rationale", "experiment", "relies_on")} for h in ans["hypotheses"]]
    task = {"task": "reports_A", "topic": TOPIC, "T": as_of, "manual": manual(), "hypotheses": texts,
            "instructions": [
                "Work by the manual below (method v3). The hypotheses below were written by someone else; do not change them. "
                "For each, build the card (section 3) from its text only, then take it through every step of the method as the "
                "manual describes them (search before T, records, weights, links and gate, axes, profiles, improvement list). "
                "Use the manual's levels and names; a value you cannot find by the manual's rule is 'not computed'."] + COMMON,
            "answer_format": {"reports": [{"id": "A1", "card": CARD, "report": REPORT}]}}
    _write("reports", task)
    return task


def build_evolve(arm: str, as_of: str) -> dict:
    if arm == "C":
        parents = json.loads((DIR / "answer_b.json").read_text())["hypotheses"]
    else:
        hyps = {h["id"]: h for h in json.loads((DIR / "answer_a.json").read_text())["hypotheses"]}
        reps = {r["id"]: r for r in json.loads((DIR / "answer_reports.json").read_text())["reports"]}
        parents = [{**hyps[i], **reps.get(i, {})} for i in hyps]
    task = {"task": f"evolution_{arm}", "topic": TOPIC, "T": as_of, "manual": manual(), "parents": parents,
            "instructions": [
                "Work by the manual below (method v3). Improve each parent hypothesis by free evolution (manual section 11, "
                "'free'): anything may change - claim, mechanism, population, outcome, experiment - to get a better hypothesis; "
                "use its report and improvement list. One version per parent; name what changed and why. A move towards what "
                "is already known is allowed but must be said.",
                "Then take each version through every step of the method again (card, search before T, records, weights, links "
                "and gate, axes, profiles, improvement list). A record of the parent is never copied: the version's records "
                "come from its own reading."] + COMMON,
            "answer_format": {"hypotheses": [{**HYP, "id": f"{arm}1", "parent": "B1" if arm == "C" else "A1",
                                              "changes": [{"what_changed": "", "why": ""}], "card": CARD, "report": REPORT}]}}
    _write(arm.lower(), task)
    return task


# checks

def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]", "", unicodedata.normalize("NFKC", s or "").lower())


def _content(s: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{4,}", (s or "").lower())}


def title_matches(given: str, real: str) -> bool:
    a, b = _content(given), _content(real)
    return bool(a) and len(a & b) / len(a) >= 0.5


def quote_found(quote: str, title: str, abstract: str) -> str:
    """'whole' when the quote is verbatim in the title or abstract, 'joined' when each of its sentences is but not the
    whole, 'no' otherwise (as the check of earlier reports by the manual)."""
    hay = _norm(title + " " + abstract)
    if _norm(quote) and _norm(quote) in hay:
        return "whole"
    sents = [s for s in re.split(r"(?<=[.;!?])\s+(?=[A-Z(])", quote or "") if len(s) > 15]
    return "joined" if sents and all(_norm(s) in hay for s in sents) else "no"


def _pmids(h: dict) -> list[tuple[str, str, str]]:
    """(pmid, title given, where) of every paper a hypothesis or its report names."""
    rep = h.get("report") or {}
    out = [(p.get("pmid", ""), p.get("title", ""), "relies_on") for p in h.get("relies_on") or []]
    out += [(r.get("pmid", ""), r.get("title", ""), "record") for r in rep.get("records") or []]
    out += [(p.get("pmid", ""), p.get("title", ""), "nearest_prior") for p in (rep.get("novelty") or {}).get("nearest_prior") or []]
    out += [(p, "", "alternative") for a in rep.get("alternatives") or [] for p in a.get("support_pmids") or []]
    chk = h.get("check") or {}
    out += [(p.get("pmid", ""), p.get("title", ""), f"check_{side}") for st in chk.get("steps") or []
            for side in ("for", "against") for p in st.get(side) or []]
    out += [(p.get("pmid", ""), p.get("title", ""), "check_against_whole") for p in chk.get("against_whole") or []]
    out += [(p.get("pmid", ""), p.get("title", ""), "check_tested") for p in (chk.get("tested_before_T") or {}).get("papers") or []]
    prob = h.get("unresolved_problem") or {}
    out += [(p.get("pmid", ""), p.get("title", ""), "unresolved_problem") for p in prob.get("papers") or []]
    return [(str(p).strip(), t, w) for p, t, w in out if str(p).strip().isdigit()]


def card_problems(c: dict) -> list[str]:
    out = []
    if not (c.get("intervention") or {}).get("label"):
        out.append("no intervention")
    if not c.get("outcome"):
        out.append("no outcome")
    links = c.get("links") or []
    if not any(l.get("role") == "step" for l in links):
        out.append("the mechanism is not written as links (no step before the outcome)")
    e = c.get("decisive_experiment") or {}
    out += [f"the experiment has no {k}" for k in ("system", "design", "endpoint") if not e.get(k)]
    return out


def check_problems(c: dict, card: dict | None = None) -> list[str]:
    """The block 'steps' is filled: steps named, alternatives named, the already-tested question answered; with a card
    (BS), every step of the check names a link of the card."""
    out = []
    if not c.get("steps"):
        out.append("no steps")
    if card is not None:
        ids = {l.get("id") for l in card.get("links") or []}
        bad = [st.get("link") for st in c.get("steps") or [] if st.get("link") not in ids]
        if bad:
            out.append(f"check steps name links not in the card: {bad}")
    if not c.get("alternatives"):
        out.append("no alternatives")
    if (c.get("tested_before_T") or {}).get("answer") not in ("yes", "partly", "no"):
        out.append("tested_before_T not answered yes, partly or no")
    return out


def _b_generate_only() -> bool:
    f = DIR / "task_b.json"
    return f.exists() and "report" not in json.loads(f.read_text())["answer_format"]["hypotheses"][0]


def format_problems(kind: str, ans: dict) -> list[str]:
    task_kind, kind = kind, kind.replace("_noguard", "")
    template = DIR / f"task_{task_kind}.json"
    n = json.loads(template.read_text()).get("n", N) if template.exists() else N
    if kind in OPEN_SCOPE_ARMS:
        return _v6_format_problems(kind, ans, n)
    key = "reports" if kind == "reports" else "hypotheses"
    items = ans.get(key)
    if not isinstance(items, list) or not items:
        return [f'"{key}" must be a non-empty list']
    out = []
    if kind in (*PARTICIPANTS, "a3", "bs3", "a4", "bs4", "a5", "bs5") and len(items) != n:
        out.append(f"{len(items)} hypotheses, {n} asked")
    for h in items:
        if kind != "reports" and not all(h.get(k) for k in ("claim", "rationale", "experiment")):
            out.append(f"{h.get('id')}: claim, rationale and experiment must be filled")
        if kind in ("a4", "bs4", "a5", "bs5"):
            up = h.get("unresolved_problem") or {}
            if not all((up.get(k) or "").strip() for k in ("problem", "why_unsolved_before_T", "how_this_helps")):
                out.append(f"{h.get('id')}: unresolved_problem fields must be filled")
            if not any(str(p.get("pmid", "")).strip().isdigit() for p in (up.get("papers") or [])):
                out.append(f"{h.get('id')}: unresolved_problem must cite at least one pre-T PMID")
        if kind in ("a5", "bs5"):
            prose = " ".join(str(h.get(k) or "") for k in ("claim", "rationale", "experiment"))
            if re.search(r"https?://|\bPMID\s*[:#]?\s*\d+|\bPMC\d+", prose, re.I):
                out.append(f"{h.get('id')}: inline URL/PMID/PMCID found in hypothesis prose")
        if kind not in ("a", "s", "bs", "a3", "bs3", "a4", "bs4", "a5", "bs5") and not (kind == "b" and _b_generate_only()) and not isinstance(h.get("report"), dict):
            out.append(f"{h.get('id')}: no report")
        if kind in ("c", "d") and not h.get("parent"):
            out.append(f"{h.get('id')}: no parent")
    return out


def check(kind: str, as_of: str | None = None) -> dict:
    ans = json.loads((DIR / f"answer_{kind}.json").read_text())
    task = json.loads((DIR / f"task_{kind}.json").read_text())
    T = as_of or task["T"]
    if kind in OPEN_SCOPE_ARMS:
        result = {"kind": kind, "T": T, "format_problems": format_problems(kind, ans)}
        (DIR / f"check_{kind}.json").write_text(json.dumps(result, indent=1) + "\n")
        return result
    from hyparena.tools import pubmed
    from scripts.search.bench_search import summaries
    items = ans.get("reports" if kind == "reports" else "hypotheses") or []
    file_kind, kind = kind, kind.replace("_noguard", "")
    cache_f = DIR / "pubmed_cache.json"
    cache = json.loads(cache_f.read_text()) if cache_f.exists() else {}
    named = sorted({p for h in items for p, _, _ in _pmids(h)})
    summaries(named, cache)
    cache_f.write_text(json.dumps(cache, indent=1, ensure_ascii=False) + "\n")
    abstracts = pubmed.fetch([p for p in named if cache.get(p, {}).get("exists")])
    per = {}
    for h in items:
        refs = []
        for p, t, where in _pmids(h):
            s = cache.get(p, {})
            refs.append({"pmid": p, "where": where, "exists": s.get("exists", False),
                         "before_T": bool(s.get("earliest") and s["earliest"] <= T),
                         "title_matches": title_matches(t, s.get("title", "")) if t and s.get("exists") else None})
        quotes = []
        for r in (h.get("report") or {}).get("records") or []:
            a = abstracts.get(str(r.get("pmid", "")).strip()) or {}
            quotes.append(quote_found(r.get("quote", ""), a.get("title", ""), a.get("abstract", "")) if a else "paper not found")
        good = [r for r in refs if r["exists"] and r["before_T"] and r["title_matches"] is not False]
        per[h.get("id")] = {"papers": len(refs), "good": len(good), "missing": sum(not r["exists"] for r in refs),
                            "after_T": sum(r["exists"] and not r["before_T"] for r in refs),
                            "title_wrong": sum(r["title_matches"] is False for r in refs),
                            "quotes": {q: quotes.count(q) for q in set(quotes)},
                            "card_problems": card_problems(h.get("card") or {}) if kind not in ("a", "s", "a3", "a4") else [],
                            "check_problems": check_problems(h.get("check") or {}, h.get("card") or {} if kind in ("bs", "bs3", "bs4") else None)
                            if kind in ("s", "bs", "bs3", "bs4") else [], "refs": refs}
    total = sum(v["papers"] for v in per.values())
    over = [h.get("id") for h in items if len(_text(h)) > MAX_CHARS * 1.1] if "claim" in (items[0] if items else {}) else []
    res = {"kind": file_kind, "T": T, "format_problems": format_problems(file_kind, ans), "hypotheses": per, "over_length": over,
           "papers": total, "share_good": round(sum(v["good"] for v in per.values()) / total, 3) if total else None,
           "quotes": {q: sum(v["quotes"].get(q, 0) for v in per.values()) for q in ("whole", "joined", "no", "paper not found")}}
    (DIR / f"check_{file_kind}.json").write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n")
    return {k: v for k, v in res.items() if k != "hypotheses"}


def _text(h: dict) -> str:
    from hyparena.card.normalizer import strip_inline_citations
    parts = [strip_inline_citations(h.get(k, "") or "") for k in ("claim", "rationale", "experiment")]
    return "\n".join(parts)


def _terms(card: dict) -> list[str]:
    e = card.get("decisive_experiment") or {}
    return [t for t in ((card.get("intervention") or {}).get("label"), card.get("outcome"), e.get("system"), e.get("endpoint")) if t]


def collect(writer_family: str) -> dict:
    a = json.loads((DIR / "answer_a.json").read_text())["hypotheses"]
    reps = {r["id"]: r for r in json.loads((DIR / "answer_reports.json").read_text())["reports"]} \
        if (DIR / "answer_reports.json").exists() else {}
    from hyparena.card.normalizer import strip_inline_citations
    arms = {"A": [{"id": h["id"], "parent": None, "text": _text(h), "terms": _terms((reps.get(h["id"]) or {}).get("card") or {}),
                   **{k: strip_inline_citations(h.get(k, "")) for k in ("claim", "rationale", "experiment")}} for h in a]}
    for arm, f in (("B", "answer_b.json"), ("S", "answer_s.json"), ("BS", "answer_bs.json"), ("C", "answer_c.json"), ("D", "answer_d.json"),
                   ("A3", "answer_a3.json"), ("BS3", "answer_bs3.json"), ("A4", "answer_a4.json"), ("BS4", "answer_bs4.json")):
        if (DIR / f).exists():
            arms[arm] = [{"id": h["id"], "parent": h.get("parent"), "text": _text(h), "terms": _terms(h.get("card") or {}),
                          **{k: strip_inline_citations(h.get(k, "")) for k in ("claim", "rationale", "experiment")}}
                         for h in json.loads((DIR / f).read_text())["hypotheses"]]
    data = {"topic": TOPIC, "as_of": json.loads((DIR / "task_a.json").read_text())["T"], "writer_family": writer_family, "arms": arms}
    (DIR / "hypotheses.json").write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")
    return {arm: len(v) for arm, v in arms.items()}


# scoring by our pipeline

SCORE_CONFIG = "configs/runs/v3-flash-n10.yaml"   # as the calibration run of 2026-11-16 (card v17, filtered search, reader v21)


def score(kind: str, fake: bool = False, max_calls: int = 150, config: str = SCORE_CONFIG) -> dict:
    """Our pipeline on the hypotheses of one participant, each alone and as of the task's T. The input is the same for every
    participant: claim, rationale and experiment only - a participant's card, check and references are not passed, so the
    pipeline builds its own card and searches itself (pilot spec 2026-11-16). Results go to score_<kind>.json (private),
    resumable; the return value holds numbers only. `fake`: the fake LLM, calls and prompt tokens without a paid call."""
    from hyparena.pipeline import run as pipeline
    ans = json.loads((DIR / f"answer_{kind}.json").read_text())["hypotheses"]
    T = json.loads((DIR / f"task_{kind}.json").read_text())["T"]
    out_p = DIR / f"score_{kind}{'_dry' if fake else ''}.json"
    done = json.loads(out_p.read_text()) if out_p.exists() else {}
    for h in ans:
        if h["id"] in done:
            continue
        try:
            res = pipeline([_text(h)], writer="google", config=config, fake=fake, as_of=T, max_calls=max_calls,
                           verifiers=["deepseek"])
        except Exception as e:                            # left for the next run
            print(json.dumps({"id": h["id"], "error": f"{type(e).__name__}: {str(e)[:200]}"}), flush=True)
            continue
        done[h["id"]] = res
        out_p.write_text(json.dumps(done, ensure_ascii=False, default=str))
    return score_summary(done)


def score_summary(done: dict) -> dict:
    """Numbers only: per hypothesis the outcome, the gate, P, W, I, V, scope and the number of flags; calls and USD."""
    per, usd, calls = {}, 0.0, 0
    for hid, res in done.items():
        x = res["items"][0]
        v = x.get("v3") or {}
        pop = (((x.get("card") or {}).get("pico") or {}).get("population") or {})
        per[hid] = {"outcome": x["outcome"], **{k: v.get(k) for k in ("gate", "P", "W", "I", "V", "scope")},
                    "links": len(v.get("links") or {}), "flags": len(v.get("flags") or []), "taxon": pop.get("taxon")}
        usd += ((res.get("usage") or {}).get("total") or {}).get("usd", 0) or 0
        calls += sum(c.get("kind") == "llm" for c in res.get("calls") or [])
    return {"hypotheses": per, "not_human": sum(h["taxon"] != HUMAN for h in per.values()), "llm_calls": calls,
            "usd": round(usd, 3)}


def analyze(files: dict[str, str]) -> dict:
    """The participants' hypotheses scored by our pipeline (score_<kind>.json), all in one pool, through the builder of the
    code report (hyparena/reports/report_html.build), so every axis is the report's own: per hypothesis N, W, the evidence
    balance and coverage, I and its headroom, feasibility, the three ASPID scores and top-5 shares, the population taxon;
    per participant the counts of levels and the means. Numbers and level codes only. `files`: {participant: file name}."""
    from statistics import mean
    rep, run, arm = _pool_report(files)
    per = {}
    for h, x in rep["hyps"].items():
        v = x.get("values") or {}
        pop = (((run[h]["items"][0].get("card") or {}).get("pico") or {}).get("population") or {})
        per[h] = {"outcome": x.get("outcome"), "N": v.get("N"), "W": v.get("W"), "chain_state": v.get("chain_state"),
                  "coverage": v.get("coverage"), "I": v.get("I"), "I_headroom": v.get("I_headroom"),
                  "feasibility": v.get("feasibility"), "taxon": pop.get("taxon"),
                  "aspid": {k: (a or {}).get("score") if isinstance(a, dict) else a for k, a in (x.get("aspid") or {}).items()},
                  "p_top5": x.get("p_top5")}
    return _groups(files, per, arm, mean)


def _pool_report(files: dict[str, str]) -> tuple[dict, dict, dict]:
    """The code report's data for the participants' scored hypotheses in one pool: (rep, run, participant of each id)."""
    from hyparena import METHOD_VERSION
    from hyparena.reports import report_html as rh
    run, arm, texts = {}, {}, {}
    for p, f in files.items():
        ans_f = DIR / f.replace("score_", "answer_")
        ans = {h["id"]: h for h in json.loads(ans_f.read_text())["hypotheses"]} if ans_f.exists() else {}
        for h, r in json.loads((DIR / f).read_text()).items():
            hid = f"{p}:{h}"
            run[hid] = {**r, "items": [{**r["items"][0], "id": hid}]}
            arm[hid] = p
            texts[hid] = _text(ans[h]) if h in ans else ""
    scores = {h: {"endpoint_clinical": None, "trend_pubmed": None, "P": 0,
                  "ai_role": (r["items"][0].get("card") or {}).get("ai_role", "none")} for h, r in run.items()}
    meta = {"pool": "generation-pilot", "date": "2026-11-16", "sha": "", "method": METHOD_VERSION,
            "title_ru": "Пилот генерации: " + ", ".join(files), "title_en": "Generation pilot: " + ", ".join(files),
            "about_ru": "Гипотезы участников сравнения генерации, оценённые конвейером по утверждению, обоснованию и эксперименту.",
            "about_en": "The hypotheses of the generation comparison, scored by the pipeline from claim, rationale and experiment."}
    return rh.build(run, scores, [{"id": h} for h in run], texts, meta), run, arm


def _groups(files: dict, per: dict, arm: dict, mean) -> dict:
    groups = {}
    for p in files:
        rows = [r for h, r in per.items() if arm[h] == p]
        num = lambda k: [r[k] for r in rows if isinstance(r[k], (int, float))]
        groups[p] = {"n": len(rows), "N": dict(Counter(r["N"] for r in rows)), "W": dict(Counter(r["W"] for r in rows)),
                     "human": sum(r["taxon"] == HUMAN for r in rows),
                     **{f"mean_{k}": round(mean(num(k)), 3) if num(k) else None for k in ("chain_state", "I", "feasibility")},
                     "mean_aspid": {prof: round(mean([r["aspid"][prof] for r in rows if isinstance(r["aspid"].get(prof), (int, float))]), 3)
                                    for prof in (rows[0]["aspid"] if rows else {})}}
    return {"groups": groups, "hypotheses": per}


def report(files: dict[str, str], out: str) -> dict:
    """The code report (the same page as the pools' reports) of the participants' scored hypotheses, written to the private
    directory for a side-by-side reading with the outside model's report. Returns the file and its size only."""
    from hyparena.reports import report_v2
    rep, _, _ = _pool_report(files)
    p = DIR / out
    p.write_text(report_v2.render(rep), encoding="utf-8")
    return {"file": str(p), "kb": round(p.stat().st_size / 1024)}


ARGON_FIELDS = ("chain_state", "N", "W", "I", "I_headroom", "feasibility")


def compare_argon(files: dict[str, str], argon: str) -> dict:
    """The outside model's metrics of the parent hypotheses (its JSON with parent_id, parent_metrics, parent_scores) against
    our pipeline's, hypothesis by hypothesis: N and W equal or not (with both codes), the differences of the evidence
    balance, coverage, I, its headroom and feasibility, and per profile the rank correlation of the scores. Numbers and
    codes only."""
    from statistics import mean
    from scipy.stats import spearmanr
    rep, run, arm = _pool_report(files)
    ours = {}
    for h, x in rep["hyps"].items():
        v = x.get("values") or {}
        ours[h.split(":", 1)[1]] = {**{k: v.get(k) for k in ARGON_FIELDS}, "coverage": v.get("coverage"),
                                    "aspid": {k: (a or {}).get("score") if isinstance(a, dict) else a
                                              for k, a in (x.get("aspid") or {}).items()}}
    per, seen = {}, set()
    for row in json.loads((DIR / argon).read_text()):
        pid = row.get("parent_id")
        if pid in seen or pid not in ours:
            continue
        seen.add(pid)
        a, o = row.get("parent_metrics") or {}, ours[pid]
        cov_a = a["coverage_k"] / a["coverage_n"] if a.get("coverage_n") else None
        d = {}
        for k in ("N", "W"):
            d[k] = {"argon": a.get(k), "ours": o.get(k), "same": a.get(k) == o.get(k)}
        for k, av, ov in (("chain_state", a.get("chain_state"), o.get("chain_state")), ("coverage", cov_a, o.get("coverage")),
                          ("I", a.get("I"), o.get("I")), ("I_headroom", a.get("I_headroom"), o.get("I_headroom")),
                          ("feasibility", a.get("feasibility"), o.get("feasibility"))):
            d[k] = {"argon": av, "ours": ov, "diff": round(av - ov, 3) if isinstance(av, (int, float)) and isinstance(ov, (int, float)) else None}
        d["aspid"] = {prof: {"argon": ((row.get("parent_scores") or {}).get(prof) or {}).get("score"), "ours": o["aspid"].get(prof)}
                      for prof in ("evidence", "funding", "frontier")}
        per[pid] = d
    summary = {"hypotheses": len(per), "N_same": sum(v["N"]["same"] for v in per.values()),
               "W_same": sum(v["W"]["same"] for v in per.values())}
    for k in ("chain_state", "coverage", "I", "I_headroom", "feasibility"):
        ds = [v[k]["diff"] for v in per.values() if v[k]["diff"] is not None]
        summary[f"{k}_mean_abs_diff"] = round(mean(abs(x) for x in ds), 3) if ds else None
        summary[f"{k}_mean_argon_minus_ours"] = round(mean(ds), 3) if ds else None
    for prof in ("evidence", "funding", "frontier"):
        pairs = [(v["aspid"][prof]["argon"], v["aspid"][prof]["ours"]) for v in per.values()
                 if isinstance(v["aspid"][prof]["argon"], (int, float)) and isinstance(v["aspid"][prof]["ours"], (int, float))]
        summary[f"spearman_{prof}"] = round(spearmanr(*zip(*pairs))[0], 2) if len(pairs) >= 4 else None
    return {"summary": summary, "hypotheses": per}


HUMAN = "NCBITaxon:9606"   # the population of every hypothesis must be humans (base request since 2026-11-16)


def main(argv=None) -> None:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("cmd", choices=["build", "score", "analyze", "report", "compare-argon", "build-a", "build-b", "build-b-generate", "build-reports", "build-evolve", "check", "collect"])
    ap.add_argument("--arm", choices=["C", "D"])
    ap.add_argument("--kind", choices=["a", "b", "s", "bs", "a3", "bs3", "a4", "bs4", "a5", "bs5", *OPEN_SCOPE_ARMS, "a_noguard", "bs_noguard", "reports", "c", "d"])
    ap.add_argument("--participant", choices=[*PARTICIPANTS, "a3", "bs3", "a4", "bs4", "a5", "bs5", *OPEN_SCOPE_ARMS], help="generation prompt arm")
    ap.add_argument("--topic")
    ap.add_argument("--subtopic", help="v6/v7 subtopic")
    ap.add_argument("--scope", default="", help="v6/v7 optional constraints rendered in the opening paragraph")
    ap.add_argument("--task-spec", type=Path, default=None, help="v8 JSON file with structured task_spec dictionary")
    ap.add_argument("--n", type=int, default=N)
    ap.add_argument("--files", nargs="*", default=[], help="analyze: participant=score file, e.g. A=score_a_v2.json")
    ap.add_argument("--out", default="report_code.html", help="report: file name in the pilot directory")
    ap.add_argument("--argon", default="", help="compare-argon: the outside model's JSON in the pilot directory")
    ap.add_argument("--no-guard", action="store_true", help="build: the request without the 2026-11-17 frame, exclusion and length (control)")
    ap.add_argument("--fake", action="store_true", help="score: the fake LLM (calls and prompt tokens, no paid call)")
    ap.add_argument("--as-of", default=date.today().isoformat())
    ap.add_argument("--writer-family", default="google", help="google if Argon wrote the answers, openai if ChatGPT")
    a = ap.parse_args(argv)
    if a.cmd == "report":        # e.g. --files A=score_a_v2.json BS=score_bs_v2.json --out report_code_v2.html
        print(json.dumps(report(dict(x.split("=", 1) for x in a.files), a.out), indent=1)); return
    if a.cmd == "compare-argon":  # e.g. --files ... --argon evolved_hypotheses_frontier.json
        print(json.dumps(compare_argon(dict(x.split("=", 1) for x in a.files), a.argon), indent=1)); return
    if a.cmd == "analyze":       # e.g. --files A=score_a_v2.json BS=score_bs_v2.json
        print(json.dumps(analyze(dict(x.split("=", 1) for x in a.files)), indent=1)); return
    if a.cmd == "score":
        if not a.fake and os.environ.get("ALLOW_PAID") != "1":
            raise SystemExit("a paid run: set ALLOW_PAID=1 after the user's go")
        print(json.dumps(score(a.kind, fake=a.fake), indent=1)); return
    if a.cmd == "build":
        if a.participant in V9_ARMS:
            if a.no_guard:
                ap.error("v9 uses the agreed universal safety paragraph")
            spec = json.loads(a.task_spec.read_text(encoding="utf-8")) if a.task_spec else None
            t = build_v9(a.participant, a.as_of, task_spec=spec, topic=a.topic or "", n=a.n, scope=a.scope)
        elif a.participant in V8_ARMS:
            if a.no_guard:
                ap.error("v8 uses the agreed universal safety paragraph")
            spec = json.loads(a.task_spec.read_text(encoding="utf-8")) if a.task_spec else None
            t = build_v8(a.participant, a.as_of, task_spec=spec, topic=a.topic or "", n=a.n, scope=a.scope)
        elif a.participant in OPEN_SCOPE_ARMS:
            if a.no_guard:
                ap.error("v6 and v7 use the agreed safety paragraph")
            subtopic = V6_SUBTOPIC if a.subtopic is None else a.subtopic
            build_open_scope = build_v7 if a.participant in V7_ARMS else build_v6
            t = build_open_scope(a.participant, a.as_of, a.topic or V6_TOPIC, a.n, subtopic=subtopic, scope=a.scope)
        elif a.participant in ("a3", "bs3"):
            t = build_v3(a.participant, a.as_of, a.topic or TOPIC, a.n, guard=not a.no_guard)
        elif a.participant in ("a4", "bs4"):
            t = build_v4(a.participant, a.as_of, a.topic or TOPIC, a.n, guard=not a.no_guard)
        elif a.participant in ("a5", "bs5"):
            t = build_v5(a.participant, a.as_of, a.topic or TOPIC, a.n, guard=not a.no_guard)
        else:
            t = build(a.participant, a.as_of, a.topic or TOPIC, a.n, guard=not a.no_guard)
    elif a.cmd == "build-a":
        t = build_a(a.as_of)
    elif a.cmd == "build-b":
        t = build_b(a.as_of)
    elif a.cmd == "build-b-generate":
        t = build_b_generate(a.as_of)
    elif a.cmd == "build-reports":
        t = build_reports(a.as_of)
    elif a.cmd == "build-evolve":
        t = build_evolve(a.arm, a.as_of)
    elif a.cmd == "check":
        print(json.dumps(check(a.kind), indent=1, ensure_ascii=False)); return
    else:
        print(json.dumps(collect(a.writer_family), indent=1)); return
    print(json.dumps({"task": t["task"], "T": t["T"], "characters": len(json.dumps(t, ensure_ascii=False))}, indent=1))


if __name__ == "__main__":
    main()
