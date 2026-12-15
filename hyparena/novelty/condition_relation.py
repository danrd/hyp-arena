"""Condition relation decided by code: MeSH + ICD-10-CM under the owner's decisions of 2026-12-13.

Convention registry: specs/conventions/judgement-conventions-2026-12-13.yaml, `condition_relation`
(decisions_2026_12_13, decisions_2026_12_13_second, decisions_2026_12_15) and `lifespan_general_process`.

The reader only names the condition; code maps the claim condition and the source conditions (CT.gov condition
MeSH terms) to MeSH descriptors and decides:

  same      - the same descriptor;
            - a stage or subtype: the source lies below the claim in the MeSH tree and shares its ICD-10-CM block
              (ESRD for CKD); a complication filed in another block is NOT the same (diabetic nephropathy vs diabetes);
            - a close inclusion: the source is a MeSH ancestor of the claim and shares its 3-character ICD category
              (hyperlipidemia E78.5 for hypercholesterolemia E78.0);
            - the house same-groups (prediabetes = impaired glucose tolerance; diabetic retinopathy = diabetic macular
              edema);
            - lifespan / aging claims: healthy (non-disease) subjects are the same condition.
  adjacent  - an umbrella above the claim that is not a close inclusion (cardiovascular disease for heart failure);
            - the same ICD-10-CM block (not chapter); in the grab-bag blocks E20-E35, E70-E88 only with a shared
              3-character category;
            - one organ across blocks: heart I20-I25 + I30-I5A, kidney N00-N08 + N17-N19, and an organ joined with its
              symptom block (2026-12-15): urinary N30-N39 + R30-R39 (a MeSH subtype across these two blocks is same:
              urge incontinence N39.41 for urinary incontinence R32);
            - house adjacent pairs (prediabetes ~ type 2 diabetes; insulin resistance ~ both).
  unrelated - otherwise (comorbid conditions of other organ systems: type 2 diabetes vs heart failure), and healthy
              volunteers for a disease claim.
  open      - a pair with no owner decision yet (OPEN_PAIRS): code abstains, the caller keeps the reader's label.
  None      - not decidable (claim or source condition not mapped): the caller keeps the reader's label.

Source terms (2026-12-15): besides the CT.gov condition MeSH terms, the free-text conditions and the title of a source
are read through a narrow lexicon (bladder syndromes, glaucoma forms; SOURCE_LEXICON), because CT.gov often leaves
them unmapped (neurogenic detrusor overactivity), maps a cause only (Parkinson disease, the bladder syndrome is in the
title) or over-maps (childhood glaucoma -> Hydrophthalmos, i.e. congenital; MESH_NEEDS_TEXT). A neurogenic or
secondary detrusor overactivity is overactive bladder (same); a neurogenic bladder without overactivity stays
adjacent. A field that names only an endpoint (intraocular pressure, cognition) adds no condition: healthy -> unrelated.

Reference data: hyparena/novelty/data/condition_vocab.json (scripts/validation/build_novelty_vocab.py).
"""
from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Iterable, Optional

DATA = Path(__file__).resolve().parent / "data" / "condition_vocab.json"

SAME = "same_condition"
ADJACENT = "same_organ_adjacent"
UNRELATED = "healthy_or_unrelated"
OPEN = "open"
RANK = {SAME: 2, ADJACENT: 1, UNRELATED: 0}

# decisions_2026_12_13_second: one condition for the relation, whatever MeSH and ICD say
SAME_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"Prediabetic State", "Glucose Intolerance"}),
    frozenset({"Diabetic Retinopathy", "Macular Edema"}),
)
# decisions_2026_12_13_second: adjacent across ICD chapters
ADJACENT_PAIRS: tuple[tuple[frozenset[str], frozenset[str]], ...] = (
    (frozenset({"Prediabetic State", "Glucose Intolerance"}), frozenset({"Diabetes Mellitus, Type 2"})),
    (frozenset({"Insulin Resistance"}), frozenset({"Prediabetic State", "Glucose Intolerance", "Diabetes Mellitus, Type 2"})),
)
# decisions_2026_12_15: an organ's symptom block joins the organ (other symptom blocks only by an explicit list)
SYMPTOM_ORGAN_BLOCKS: tuple[frozenset[str], ...] = (frozenset({"N30-N39", "R30-R39"}),)   # urinary
ORGAN_BLOCKS: tuple[frozenset[str], ...] = (frozenset({"I20-I25", "I30-I5A"}),   # heart
                                            frozenset({"N00-N08", "N17-N19"}),   # kidney
                                            ) + SYMPTOM_ORGAN_BLOCKS
GRAB_BAG_BLOCKS = frozenset({"E20-E35", "E70-E88"})
MESH_NOT_BELOW = frozenset({("Macular Edema", "Macular Degeneration")})   # MeSH files macular edema under AMD
# MeSH files every glaucoma under Ocular Hypertension (C11.525); ocular hypertension is a precursor, not an umbrella
# (adjacent by its ICD block H40-H42, as prediabetes is to type 2 diabetes)
MESH_NO_DESCENDANTS = frozenset({"Ocular Hypertension"})

# condition_relation.sub_questions without an owner decision: code abstains (reader's label kept), the reference is
# not changed. The rule would say "adjacent" for both; the old D2 table said "same".
OPEN_PAIRS: tuple[tuple[frozenset[str], frozenset[str], str], ...] = (
    # the acute coronary event vs the chronic disease: MI, its STEMI/NSTEMI subtypes and acute coronary syndrome
    (frozenset({"Myocardial Infarction", "ST Elevation Myocardial Infarction", "Non-ST Elevated Myocardial Infarction",
                "Acute Coronary Syndrome", "Angina, Unstable"}), frozenset({"Coronary Artery Disease", "Coronary Disease"}),
     "acute coronary event (MI / ACS) vs coronary artery disease (I21-I24 vs I25)"),
    (frozenset({"Diabetic Nephropathies"}), frozenset({"Renal Insufficiency, Chronic", "Kidney Failure, Chronic"}),
     "diabetic nephropathy vs chronic kidney disease"),
)

# decisions_2026_12_15: source free text (condition field, title) -> descriptor; most specific first, one per text
SOURCE_LEXICON: tuple[tuple[str, str], ...] = (
    (r"detrusor (overactivity|hyperreflexia)|overactive detrusor|bladder overactivity|over-?active (urinary )?bladder"
     r"|\boab\b", "Urinary Bladder, Overactive"),
    (r"urge(ncy)? (urinary )?incontinence|urinary urge incontinence|incontinence,? urge", "Urinary Incontinence, Urge"),
    (r"urinary urgency|urgency of urination", "Lower Urinary Tract Symptoms"),
    (r"(urinary )?incontinence", "Urinary Incontinence"),
    (r"neurogenic (urinary )?bladder|bladder,? neurogenic", "Urinary Bladder, Neurogenic"),
    (r"congenital glaucoma|buphthalm|hydrophthalm", "Hydrophthalmos"),
    (r"(normal|low)[- ]tension glaucoma", "Low Tension Glaucoma"),
    (r"angle[- ]closure", "Glaucoma, Angle-Closure"),
    (r"open[- ]angle glaucoma|\bpoag\b|glaucoma,? (primary )?open[- ]angle", "Glaucoma, Open-Angle"),
    (r"glaucoma", "Glaucoma"),   # pediatric / childhood glaucoma: the umbrella, age only via age_class
)
# CT.gov MeSH terms kept only when the source's own text supports them (childhood glaucoma -> Hydrophthalmos)
MESH_NEEDS_TEXT: dict[str, str] = {"Hydrophthalmos": r"congenital|buphthalm|hydrophthalm"}

# claims about lifespan or aging as such (convention lifespan_general_process)
GENERAL_PROCESS = re.compile(r"\b(life ?span|longevity|aging|ageing|survival|healthspan|senescen\w*)\b", re.I)

# free-text claim condition -> MeSH descriptor (lay names and abbreviations; exact descriptor names match directly)
LEXICON: tuple[tuple[str, str], ...] = (
    (r"type ?(2|ii) diabet|\bt2d\b|\bt2dm\b|non-insulin-dependent diabet", "Diabetes Mellitus, Type 2"),
    (r"type ?(1|i) diabet|\bt1d\b|insulin-dependent diabet", "Diabetes Mellitus, Type 1"),
    (r"pre-?diabet", "Prediabetic State"),
    (r"impaired glucose tolerance|glucose intolerance|impaired fasting glucose", "Glucose Intolerance"),
    (r"insulin resistance", "Insulin Resistance"),
    (r"heart failure|cardiac failure", "Heart Failure"),
    (r"atrial fibrillation", "Atrial Fibrillation"),
    (r"coronary (artery|heart) disease|\bcad\b|\bchd\b", "Coronary Artery Disease"),
    (r"myocardial infarction|heart attack", "Myocardial Infarction"),
    (r"pulmonary (arterial )?hypertension|\bpah\b", "Hypertension, Pulmonary"),
    (r"\bhypertension\b|high blood pressure", "Hypertension"),
    (r"hypercholesterol|high (ldl )?cholesterol", "Hypercholesterolemia"),
    (r"hyperlipid", "Hyperlipidemias"),
    (r"dyslipid", "Dyslipidemias"),
    (r"diabetic nephropathy|diabetic kidney disease", "Diabetic Nephropathies"),
    (r"chronic kidney disease|\bckd\b|chronic renal (insufficiency|failure)", "Renal Insufficiency, Chronic"),
    (r"postmenopausal osteoporosis", "Osteoporosis, Postmenopausal"),
    (r"osteoporosis", "Osteoporosis"),
    (r"knee osteoarthritis|osteoarthritis of the knee", "Osteoarthritis, Knee"),
    (r"osteoarthritis", "Osteoarthritis"),
    (r"alzheimer", "Alzheimer Disease"),
    (r"mild cognitive impairment|\bmci\b|cognitive (dysfunction|impairment|decline)", "Cognitive Dysfunction"),
    (r"parkinson", "Parkinson Disease"),
    (r"geographic atrophy", "Geographic Atrophy"),
    (r"wet (age-related )?macular degeneration|neovascular (age-related )?macular", "Wet Macular Degeneration"),
    (r"macular degeneration|\bamd\b", "Macular Degeneration"),
    (r"diabetic macular (o)?edema|\bdme\b|macular (o)?edema", "Macular Edema"),
    (r"diabetic retinopathy", "Diabetic Retinopathy"),
    (r"retinal vein occlusion|\brvo\b", "Retinal Vein Occlusion"),
    (r"erectile dysfunction", "Erectile Dysfunction"),
    (r"benign prostatic hyperplasia|prostatic hyperplasia|\bbph\b", "Prostatic Hyperplasia"),
    (r"hypogonadism", "Hypogonadism"),
    (r"morbid obesity", "Obesity, Morbid"),
    (r"obesity|\bobese\b", "Obesity"),
    (r"overweight", "Overweight"),
    (r"sarcopenia", "Sarcopenia"),
    (r"vitamin d deficiency", "Vitamin D Deficiency"),
    (r"overactive bladder|\boab\b", "Urinary Bladder, Overactive"),
    (r"urge(ncy)? (urinary )?incontinence", "Urinary Incontinence, Urge"),
    (r"urinary incontinence", "Urinary Incontinence"),
    (r"open[- ]angle glaucoma|\bpoag\b", "Glaucoma, Open-Angle"),
    (r"glaucoma", "Glaucoma"),
)


class Vocab:
    """MeSH tree numbers and ICD-10-CM codes of disease descriptors (public reference tables)."""

    def __init__(self, data: Optional[dict] = None) -> None:
        d = data if data is not None else json.loads(DATA.read_text(encoding="utf-8"))
        self.terms: dict[str, dict] = d["terms"]
        self.blocks: list[list[str]] = d["blocks"]
        self._lower = {t.lower(): t for t in self.terms}

    def known(self, term: str) -> bool:
        return term in self.terms and bool(self.terms[term].get("tree") or self.terms[term].get("icd"))

    def tree(self, term: str) -> list[str]:
        return (self.terms.get(term) or {}).get("tree") or []

    def icd(self, term: str) -> list[str]:
        return (self.terms.get(term) or {}).get("icd") or []

    def below(self, a: str, b: str) -> bool:
        """a equals b or lies under b in the MeSH tree."""
        if a != b and b in MESH_NO_DESCENDANTS:
            return False
        return any(x == y or x.startswith(y + ".") for x in self.tree(a) for y in self.tree(b))

    def block(self, code: str) -> Optional[str]:
        c3 = code[:3]
        for lo, hi, sid, *_ in self.blocks:
            if lo <= c3 <= hi:
                return sid
        return None

    def blocks_of(self, term: str) -> set[str]:
        return {b for c in self.icd(term) for b in [self.block(c)] if b}

    def cats(self, term: str) -> set[str]:
        return {c[:3] for c in self.icd(term)}

    def specific(self, terms: Iterable[str]) -> list[str]:
        """Known source terms, without those that are ancestors of another listed term (keep the most specific).
        A MeSH placement overridden in MESH_NOT_BELOW does not make the upper term redundant (a trial listing both
        macular edema and macular degeneration studies macular degeneration too)."""
        ts = [t for t in dict.fromkeys(terms) if t in self.terms and self.tree(t)]
        return [t for t in ts if not any(o != t and (o, t) not in MESH_NOT_BELOW and self.below(o, t) for o in ts)]

    def map_text(self, text: str) -> Optional[str]:
        """Free-text claim condition -> MeSH descriptor (exact descriptor name, then the lexicon)."""
        s = re.sub(r"\s+", " ", str(text or "")).strip().lower()
        if not s:
            return None
        if s in self._lower:
            return self._lower[s]
        for rx, term in LEXICON:
            if re.search(rx, s) and term in self.terms:
                return term
        return None


@lru_cache(maxsize=1)
def default_vocab() -> Vocab:
    return Vocab()


def _list_relation(a: str, b: str) -> Optional[str]:
    if any({a, b} <= g for g in SAME_GROUPS):
        return SAME
    if any((a in x and b in y) or (b in x and a in y) for x, y in ADJACENT_PAIRS):
        return ADJACENT
    return None


def _open_pair(a: str, b: str) -> Optional[str]:
    for x, y, name in OPEN_PAIRS:
        if (a in x and b in y) or (b in x and a in y):
            return name
    return None


def pair_relation(v: Vocab, claim: str, t: str) -> tuple[str, str]:
    """Relation of one source descriptor `t` to the claim descriptor (both known to the vocabulary)."""
    if t == claim:
        return SAME, "same descriptor"
    lst = _list_relation(t, claim)
    if lst:
        return lst, "convention: " + ("same group" if lst == SAME else "adjacent pair")
    op = _open_pair(t, claim)
    if op:
        return OPEN, "open pair: " + op
    below = v.below(t, claim) and (t, claim) not in MESH_NOT_BELOW
    above = v.below(claim, t) and (claim, t) not in MESH_NOT_BELOW
    tb, cb = v.blocks_of(t), v.blocks_of(claim)
    sym = any(tb & o and cb & o for o in SYMPTOM_ORGAN_BLOCKS)
    if below and (tb & cb or not tb or not cb or sym):   # a known block elsewhere = a complication in another organ
        if sym and not tb & cb:
            return SAME, "subtype across an organ and its symptom block"
        return SAME, ("subtype/stage in " + sorted(tb & cb)[0]) if tb & cb else "subtype/stage (MeSH; no ICD code)"
    sub = sorted(c for c in v.icd(t) for k in v.icd(claim) if len(c) > len(k) and c.startswith(k))
    if sub:   # a narrower ICD-10-CM code of the claim's code (normal-tension glaucoma H40.12 under open-angle H40.1)
        return SAME, f"ICD subtype {sub[0]}"
    if above and v.cats(t) & v.cats(claim):
        return SAME, f"close inclusion {sorted(v.cats(t) & v.cats(claim))}"
    if above or below:
        return ADJACENT, "umbrella above the claim" if above else "below in MeSH, another ICD block"
    g = {b for b in tb & cb if b not in GRAB_BAG_BLOCKS or v.cats(t) & v.cats(claim)}
    if g:
        return ADJACENT, f"shared block {sorted(g)[0]}"
    for organ in ORGAN_BLOCKS:
        if tb & organ and cb & organ:
            return ADJACENT, "organ blocks " + "+".join(sorted(organ))
    return UNRELATED, "no shared block"


def text_terms(texts: Iterable[str], vocab: Optional[Vocab] = None) -> list[str]:
    """Descriptors named in source free text (condition field entries, title) by SOURCE_LEXICON; one per text."""
    v = vocab or default_vocab()
    out = []
    for s in texts or []:
        s = str(s or "").lower()
        for rx, term in SOURCE_LEXICON:
            if re.search(rx, s):
                if term in v.terms:
                    out.append(term)
                break
    return out


def source_terms_of(mesh: Iterable[str], condition_texts: Optional[Iterable[str]] = None, title: str = "",
                    vocab: Optional[Vocab] = None) -> list[str]:
    """CT.gov MeSH terms (without over-mapped ones the text does not support) + terms named in the condition field
    and the title (decisions_2026_12_15)."""
    texts = [str(x) for x in (condition_texts or [])]
    blob = " ".join(texts + [title or ""]).lower()
    terms = [t for t in (mesh or []) if t not in MESH_NEEDS_TEXT or not (texts or title)
             or re.search(MESH_NEEDS_TEXT[t], blob)]
    return list(dict.fromkeys(terms + text_terms(texts, vocab) + text_terms([title] if title else [], vocab)))


def relation(claim: Optional[str], source_terms: Iterable[str], healthy: bool = False, *,
             general_process: bool = False, vocab: Optional[Vocab] = None,
             condition_texts: Optional[Iterable[str]] = None, title: str = "") -> tuple[Optional[str], str]:
    """Relation of a source (its condition MeSH terms; `healthy` = accepts healthy volunteers / no disease) to the
    claim condition (a MeSH descriptor, or a general aging process). Returns (label or OPEN or None, reason).
    `condition_texts` / `title`: the source's own condition field and title, read by SOURCE_LEXICON; when the field
    names conditions that neither MeSH nor the lexicon maps, code abstains instead of calling the source healthy."""
    v = vocab or default_vocab()
    texts = [str(x) for x in (condition_texts or []) if str(x or "").strip()]
    terms = source_terms_of(source_terms, texts, title, v) if (texts or title) else list(source_terms or [])
    if not terms and texts and not healthy:
        return None, "source terms not mapped (condition text)"
    ts = v.specific(terms)
    if general_process:
        if not ts:
            return (SAME, "general process: healthy subjects") if healthy or not terms else (None, "source terms not mapped")
        return None, "general process vs disease source: not decided by code"
    if not claim or claim not in v.terms:
        return None, "claim condition not mapped"
    if not ts:
        if terms and not healthy:
            return None, "source terms not mapped"
        return UNRELATED, "healthy"
    best: tuple[str, str] = (UNRELATED, "no shared block")
    open_reason = None
    for t in ts:
        lab, why = pair_relation(v, claim, t)
        if lab == SAME:
            return lab, why
        if lab == OPEN:
            open_reason = why
            continue
        if RANK[lab] > RANK[best[0]]:
            best = (lab, why)
    if open_reason:   # an open pair could still make it "same": abstain
        return OPEN, open_reason
    return best


def claim_descriptor(condition_term: str, claim_text: str = "", vocab: Optional[Vocab] = None) -> tuple[Optional[str], bool]:
    """(MeSH descriptor of the claim condition or None, general aging process?). The reader's condition term first,
    then the claim text."""
    v = vocab or default_vocab()
    for s in (condition_term, claim_text):
        d = v.map_text(s)
        if d:
            return d, False
    general = bool(GENERAL_PROCESS.search(str(condition_term or "")) or GENERAL_PROCESS.search(str(claim_text or "")))
    return None, general
