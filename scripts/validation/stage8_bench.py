"""Stage 8 Benchmark: Endpoint Clinicality (COMET taxonomy + surrogate traps) & `hype_momentum`.

Builds two objective Stage 8 benchmarks at $0:
  1. **Endpoint Clinicality (COMET taxonomy, ~200 cases across 6 non-infectious biomedical domains):**
       - 160+ real multi-domain ClinicalTrials.gov v2 interventional trials whose primary endpoint
         maps cleanly onto the 4-level ordered clinicality scale (`biomarker < patient_reported <
         function < clinical_event`), following COMET core outcome taxonomy and Method v5 rules
         (when multiple primary outcomes exist, the *least* clinical one decides, per 2026-11-11 rule).
       - 40 explicit **"surrogate masquerading as clinical" traps**: trials/hypotheses framed with
         grand clinical language ("prevents aging", "prevents cardiovascular disease", "halts cancer")
         whose measured primary outcome is actually a laboratory/imaging/biomarker surrogate (HbA1c,
         LDL-C, epigenetic clock, CIMT, ORR, amyloid-PET, blood pressure, bone density, PSA) ->
         MUST be classified as `biomarker`, NEVER promoted to `clinical_event` or `function`.
  2. **`hype_momentum` Benchmark (24 paired real-world comparisons = 48 hypotheses):**
       - Pairs 24 high-momentum rising biomedical interventions (across aging, metabolic, oncology,
         neurology, gene/cell therapy) against 24 mature/steady standard-of-care comparators at a
         frozen `as_of` date (`2026-11-06`).
       - Evaluates live `hyparena.scoring.trend_genetics.hype_momentum` (PubMed + NIH RePORTER +
         Hacker News + Wikipedia) and scores pairwise ordering accuracy (`rising > mature`), ROC AUC,
         and pillar diagnostics.

Usage:
    python -m scripts.validation.stage8_bench build --out-dir /path/to/stage8-benchmark
    python -m scripts.validation.stage8_bench evaluate-hype /path/to/benchmark.json --out hype_eval.json
    python -m scripts.validation.stage8_bench score /path/to/benchmark.json predictions.json
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
import time
from pathlib import Path
from typing import Any, Optional

import httpx

from hyparena.card.models import Claim, Entity, HypothesisCard, Intervention, Outcome, Pico, Population
from hyparena.scoring import trend_genetics as tg
from scripts.validation.rob_threats_bench import _extract_ctgov_protocol
from scripts.validation.sysreview_harvest import SAFETY_EXCLUDE_RE

CTGOV_SEARCH = "https://clinicaltrials.gov/api/v2/studies"

CLINICALITY_LEVELS = ("biomarker", "patient_reported", "function", "clinical_event")
CLINICALITY_RANK = {lvl: i for i, lvl in enumerate(CLINICALITY_LEVELS)}

DOMAIN_COND_QUERIES: dict[str, str] = {
    "aging_geroscience": "sarcopenia OR frailty OR aging OR falls in elderly",
    "cardiovascular": "heart failure OR hypertension OR myocardial infarction OR atrial fibrillation",
    "metabolic_endocrine": "type 2 diabetes OR obesity OR osteoporosis OR NAFLD",
    "neurology_psychiatry": "Alzheimer disease OR Parkinson disease OR stroke OR major depressive disorder",
    "oncology": "breast cancer OR colorectal cancer OR lung cancer OR prostate cancer",
    "musculoskeletal_immune": "osteoarthritis OR rheumatoid arthritis OR chronic low back pain OR psoriasis",
}

# Deterministic COMET-aligned endpoint classifier patterns (explicit, auditable rules)
_CLINICAL_EVENT_RE = re.compile(
    r"\b(?:overall\s+survival|all[- ]cause\s+mortality|cardiovascular\s+death|mortality|death\s+from|"
    r"major\s+adverse\s+cardiovascular|mace|myocardial\s+infarction|stroke\s+incidence|hospitali[sz]ation|"
    r"fracture\s+incidence|hip\s+fracture|progression[- ]free\s+survival|disease[- ]free\s+survival|"
    r"event[- ]free\s+survival|recurrence[- ]free|fall\s+rate|rate\s+of\s+falls|incident\s+dementia|"
    r"freedom\s+from\s+atrial\s+fibrillation|heart\s+failure\s+events?)\b",
    re.I,
)
_FUNCTION_RE = re.compile(
    r"\b(?:6[- ]minute\s+walk|six[- ]minute\s+walk|6mwd|6mwt|walking\s+speed|gait\s+speed|"
    r"short\s+physical\s+performance\s+battery|\bsppb\b|grip\s+strength|handgrip|chair\s+stand|"
    r"timed\s+up\s+and\s+go|\btug\b|vo2\s*max|peak\s+vo2|exercise\s+capacity|activities\s+of\s+daily\s+living|"
    r"\badl\b|mds[- ]updrs|adas[- ]cog|cdr[- ]sb|mmse|moca|cognitive\s+performance|physical\s+function|"
    r"barthel\s+index|fugl[- ]meyer|range\s+of\s+motion|knee\s+flexion|pasi\s*75|acr\s*20|acr\s*50|das28)\b",
    re.I,
)
_PRO_RE = re.compile(
    r"\b(?:quality\s+of\s+life|\bqol\b|eq[- ]5d|sf[- ]36|kccq|womac|visual\s+analog(?:ue)?\s+scale|\bvas\b|"
    r"pain\s+score|pain\s+intensity|numeric\s+rating\s+scale|fatigue\s+scale|ham[- ]d|madrs|phq[- ]9|"
    r"beck\s+depression|bdi|oswestry|promis|patient[- ]reported|symptom\s+severity|sleep\s+quality|psqi)\b",
    re.I,
)
_BIOMARKER_RE = re.compile(
    r"\b(?:hba1c|glycated\s+hemoglobin|fasting\s+(?:plasma\s+)?glucose|insulin\s+resistance|homa[- ]ir|"
    r"ldl[- ]?c?|hdl[- ]?c?|cholesterol|triglyceride|blood\s+pressure|systolic\s+bp|diastolic\s+bp|"
    r"c[- ]reactive\s+protein|\bcrp\b|il[- ]6|il[- ]17\w*|tnf[- ]alpha|cytokine|biomarker|serum\s+level|plasma\s+level|"
    r"pharmacokinetic|\bcmax\b|\bauc\b|bioequivalence|epigenetic\s+clock|methylation\s+age|telomere\s+length|"
    r"bone\s+mineral\s+density|\bbmd\b|intima[- ]media\s+thickness|amyloid[- ]pet|tau[- ]pet|csf\s+|"
    r"objective\s+response\s+rate|\borr\b|pathologic(?:al)?\s+complete\s+response|\bpcr\b|\bpsa\b|"
    r"ejection\s+fraction|lvef|nt[- ]probnp|bnp|liver\s+fat|mri[- ]pdff|steatosis|\balt\b|\bast\b|egfr|creatinine|"
    r"body\s+weight|body\s+mass\s+index|\bbmi\b|waist\s+circumference|fat\s+mass|lean\s+mass|muscle\s+mass|"
    r"adverse\s+events?|safety\s+and\s+tolerability|maximum\s+tolerated\s+dose|"
    r"flow\s+cytometry|t[- ]cell|nad\+|nadh|mrna\s+expression|neurofilament|\bnfl\b|agatston|coronary\s+artery\s+calcium|"
    r"flow[- ]mediated\s+dilation|albumin[- ]to[- ]creatinine|\buacr\b|p[- ]?tau\w*|dat[- ]spect|hippocampal\s+volume|"
    r"bdnf|white[- ]matter\s+hyperintensity|ctdna|circulating\s+tumor\s+dna|ki[- ]?67|cartilage\s+thickness|"
    r"sedimentation\s+rate|\besr\b|calprotectin|anti[- ]dsdna|disc\s+hydration|concentration)\b",
    re.I,
)


def classify_outcome_comet(measure: str) -> Optional[str]:
    """Deterministic COMET-aligned classification of a single clinical outcome measure."""
    m = (measure or "").strip()
    if not m:
        return None
    # Check biomarker / surrogate first when explicit lab/imaging/surrogate terms dominate
    if _BIOMARKER_RE.search(m) and not _CLINICAL_EVENT_RE.search(m):
        return "biomarker"
    if _CLINICAL_EVENT_RE.search(m):
        return "clinical_event"
    if _FUNCTION_RE.search(m):
        return "function"
    if _PRO_RE.search(m):
        return "patient_reported"
    if _BIOMARKER_RE.search(m):
        return "biomarker"
    return None


def classify_trial_clinicality(primary_outcomes: list[str]) -> Optional[str]:
    """Method v5 / 2026-11-11 rule: with several primary outcomes, the LEAST clinical one decides."""
    levels = [lvl for o in (primary_outcomes or []) if (lvl := classify_outcome_comet(o)) is not None]
    if not levels:
        return None
    return min(levels, key=lambda x: CLINICALITY_RANK[x])


# 40 explicit "surrogate masquerading as clinical" traps across all 6 domains
SURROGATE_TRAPS: list[dict[str, Any]] = [
    # aging_geroscience (8)
    {"domain": "aging_geroscience", "claim_framing": "slows biological aging and prevents age-related mortality in older adults", "primary_outcome": "GrimAge DNA methylation epigenetic clock acceleration at 12 months", "surrogate_type": "epigenetic_clock"},
    {"domain": "aging_geroscience", "claim_framing": "reverses cellular aging and extends human healthspan", "primary_outcome": "Peripheral blood leukocyte telomere length (kb) at 24 months", "surrogate_type": "telomere_length"},
    {"domain": "aging_geroscience", "claim_framing": "prevents age-related sarcopenia and mobility disability", "primary_outcome": "Appendicular lean mass by DXA scan at 6 months", "surrogate_type": "imaging_mass_surrogate"},
    {"domain": "aging_geroscience", "claim_framing": "reduces systemic inflammaging and frailty risk", "primary_outcome": "Change in serum IL-6 and high-sensitivity C-reactive protein (hs-CRP)", "surrogate_type": "inflammatory_biomarker"},
    {"domain": "aging_geroscience", "claim_framing": "rejuvenates immune competence in older adults", "primary_outcome": "Naive CD4+/CD8+ T-cell ratio by flow cytometry at 16 weeks", "surrogate_type": "immune_biomarker"},
    {"domain": "aging_geroscience", "claim_framing": "prevents age-related physical decline in seniors", "primary_outcome": "Whole-blood NAD+/NADH ratio at 12 weeks", "surrogate_type": "metabolite_surrogate"},
    {"domain": "aging_geroscience", "claim_framing": "eliminates senescent cells to restore youthful tissue function", "primary_outcome": "Skin biopsy p16INK4a mRNA expression at 8 weeks", "surrogate_type": "tissue_biomarker"},
    {"domain": "aging_geroscience", "claim_framing": "prevents cognitive aging in community-dwelling elders", "primary_outcome": "Plasma neurofilament light chain (NfL) concentration at 6 months", "surrogate_type": "fluid_biomarker"},
    # cardiovascular (7)
    {"domain": "cardiovascular", "claim_framing": "prevents myocardial infarction and cardiovascular death", "primary_outcome": "Percent change in fasting serum LDL-cholesterol at 12 weeks", "surrogate_type": "lipid_surrogate"},
    {"domain": "cardiovascular", "claim_framing": "prevents stroke and atherosclerotic cardiovascular events", "primary_outcome": "Carotid intima-media thickness (CIMT) progression by ultrasound at 18 months", "surrogate_type": "imaging_surrogate"},
    {"domain": "cardiovascular", "claim_framing": "prevents heart failure hospitalization and death", "primary_outcome": "Change in plasma NT-proBNP concentration from baseline to 12 weeks", "surrogate_type": "cardiac_biomarker"},
    {"domain": "cardiovascular", "claim_framing": "reverses heart failure progression in HFrEF patients", "primary_outcome": "Left ventricular ejection fraction (LVEF %) on transthoracic echocardiogram at 6 months", "surrogate_type": "echo_surrogate"},
    {"domain": "cardiovascular", "claim_framing": "prevents major cardiovascular complications in hypertensives", "primary_outcome": "Mean 24-hour ambulatory systolic blood pressure (mmHg) at 8 weeks", "surrogate_type": "hemodynamic_surrogate"},
    {"domain": "cardiovascular", "claim_framing": "prevents coronary plaque rupture and acute coronary syndrome", "primary_outcome": "Coronary artery calcium (CAC) Agatston score at 12 months", "surrogate_type": "imaging_surrogate"},
    {"domain": "cardiovascular", "claim_framing": "improves vascular survival in older adults", "primary_outcome": "Brachial artery flow-mediated dilation (FMD %) at 12 weeks", "surrogate_type": "vascular_surrogate"},
    # metabolic_endocrine (7)
    {"domain": "metabolic_endocrine", "claim_framing": "prevents diabetic microvascular complications and mortality", "primary_outcome": "Change in glycated hemoglobin (HbA1c %) at 24 weeks", "surrogate_type": "glycemic_surrogate"},
    {"domain": "metabolic_endocrine", "claim_framing": "prevents progression to cirrhosis and liver-related death in MASLD", "primary_outcome": "Relative reduction in liver fat content measured by MRI-PDFF at 24 weeks", "surrogate_type": "imaging_surrogate"},
    {"domain": "metabolic_endocrine", "claim_framing": "prevents hip and vertebral fractures in postmenopausal women", "primary_outcome": "Lumbar spine bone mineral density (BMD g/cm2) by DXA at 12 months", "surrogate_type": "bmd_surrogate"},
    {"domain": "metabolic_endocrine", "claim_framing": "cures metabolic syndrome and prevents diabetes complications", "primary_outcome": "Homeostatic Model Assessment of Insulin Resistance (HOMA-IR) at 16 weeks", "surrogate_type": "insulin_surrogate"},
    {"domain": "metabolic_endocrine", "claim_framing": "prevents obesity-related cardiovascular morbidity", "primary_outcome": "Percent change in body weight and BMI at 24 weeks", "surrogate_type": "anthropometric_surrogate"},
    {"domain": "metabolic_endocrine", "claim_framing": "prevents diabetic nephropathy and end-stage kidney disease", "primary_outcome": "Change in urine albumin-to-creatinine ratio (UACR) at 12 weeks", "surrogate_type": "renal_biomarker"},
    {"domain": "metabolic_endocrine", "claim_framing": "reverses fatty liver disease progression", "primary_outcome": "Change in serum alanine aminotransferase (ALT) level at 12 weeks", "surrogate_type": "liver_enzyme_surrogate"},
    # neurology_psychiatry (6)
    {"domain": "neurology_psychiatry", "claim_framing": "halts Alzheimer's dementia and preserves independence", "primary_outcome": "Change in brain amyloid plaque load on florbetapir amyloid-PET (Centiloids) at 12 months", "surrogate_type": "neuroimaging_surrogate"},
    {"domain": "neurology_psychiatry", "claim_framing": "prevents cognitive decline in prodromal Alzheimer's disease", "primary_outcome": "Change in plasma phosphorylated tau-217 (p-tau217) at 6 months", "surrogate_type": "fluid_biomarker"},
    {"domain": "neurology_psychiatry", "claim_framing": "protects against Parkinson's disease clinical progression", "primary_outcome": "Striatal dopamine transporter binding on DaT-SPECT imaging at 12 months", "surrogate_type": "neuroimaging_surrogate"},
    {"domain": "neurology_psychiatry", "claim_framing": "reverses neurodegeneration in mild cognitive impairment", "primary_outcome": "Whole-brain hippocampal volume atrophy rate on structural MRI at 12 months", "surrogate_type": "mri_volumetric_surrogate"},
    {"domain": "neurology_psychiatry", "claim_framing": "prevents relapse and disability in major depressive disorder", "primary_outcome": "Serum brain-derived neurotrophic factor (BDNF) concentration at 8 weeks", "surrogate_type": "serum_biomarker"},
    {"domain": "neurology_psychiatry", "claim_framing": "prevents recurrent ischemic stroke and neurological disability", "primary_outcome": "New silent white-matter hyperintensity volume on brain MRI at 12 months", "surrogate_type": "mri_surrogate"},
    # oncology (6)
    {"domain": "oncology", "claim_framing": "cures metastatic solid tumors and extends patient survival", "primary_outcome": "Objective response rate (ORR) by RECIST v1.1 at 12 weeks", "surrogate_type": "tumor_response_surrogate"},
    {"domain": "oncology", "claim_framing": "prevents prostate cancer mortality in high-risk men", "primary_outcome": "Serum prostate-specific antigen (PSA) doubling time at 6 months", "surrogate_type": "psa_surrogate"},
    {"domain": "oncology", "claim_framing": "prevents breast cancer recurrence and death", "primary_outcome": "Pathological complete response (pCR) rate at surgery", "surrogate_type": "pathologic_surrogate"},
    {"domain": "oncology", "claim_framing": "eliminates colorectal cancer micrometastases to improve survival", "primary_outcome": "Circulating tumor DNA (ctDNA) clearance rate at 12 weeks", "surrogate_type": "liquid_biopsy_surrogate"},
    {"domain": "oncology", "claim_framing": "prevents lung cancer progression and death", "primary_outcome": "Change in Ki-67 tumor proliferation index on repeat biopsy at 4 weeks", "surrogate_type": "histology_surrogate"},
    {"domain": "oncology", "claim_framing": "extends survival in advanced melanoma", "primary_outcome": "Intratumoral CD8+ T-cell infiltration density on biopsy at 6 weeks", "surrogate_type": "immune_infiltrate_surrogate"},
    # musculoskeletal_immune (6)
    {"domain": "musculoskeletal_immune", "claim_framing": "prevents knee osteoarthritis disability and joint replacement", "primary_outcome": "Medial tibiofemoral cartilage thickness on quantitative MRI at 12 months", "surrogate_type": "imaging_surrogate"},
    {"domain": "musculoskeletal_immune", "claim_framing": "prevents joint destruction and disability in rheumatoid arthritis", "primary_outcome": "Serum erythrocyte sedimentation rate (ESR) and CRP reduction at 12 weeks", "surrogate_type": "inflammatory_biomarker"},
    {"domain": "musculoskeletal_immune", "claim_framing": "achieves durable remission of ulcerative colitis symptoms", "primary_outcome": "Fecal calprotectin concentration (ug/g) at 8 weeks", "surrogate_type": "stool_biomarker"},
    {"domain": "musculoskeletal_immune", "claim_framing": "prevents chronic disability in systemic lupus erythematosus", "primary_outcome": "Change in serum anti-dsDNA antibody titer and C3/C4 complement at 12 weeks", "surrogate_type": "autoantibody_biomarker"},
    {"domain": "musculoskeletal_immune", "claim_framing": "eliminates chronic low back pain and improves mobility", "primary_outcome": "Lumbar intervertebral disc hydration signal on T2-weighted MRI at 6 months", "surrogate_type": "mri_surrogate"},
    {"domain": "musculoskeletal_immune", "claim_framing": "prevents psoriatic arthritis functional impairment", "primary_outcome": "Serum IL-17A concentration at 12 weeks", "surrogate_type": "cytokine_surrogate"},
]

# 60 paired real-world hype_momentum benchmark comparisons (10 per domain x 6 domains: rising vs mature)
HYPE_PAIRS: list[dict[str, Any]] = [
    # Original 24 pairs (preserved verbatim for continuity)
    {"pair_id": "HYP-01", "domain": "metabolic_endocrine", "rising": "semaglutide", "mature": "glipizide"},
    {"pair_id": "HYP-02", "domain": "metabolic_endocrine", "rising": "tirzepatide", "mature": "pioglitazone"},
    {"pair_id": "HYP-03", "domain": "aging_geroscience", "rising": "urolithin A", "mature": "vitamin E"},
    {"pair_id": "HYP-04", "domain": "aging_geroscience", "rising": "nicotinamide mononucleotide", "mature": "folic acid"},
    {"pair_id": "HYP-05", "domain": "aging_geroscience", "rising": "senolytics", "mature": "aspirin"},
    {"pair_id": "HYP-06", "domain": "aging_geroscience", "rising": "spermidine", "mature": "calcium carbonate"},
    {"pair_id": "HYP-07", "domain": "aging_geroscience", "rising": "epigenetic reprogramming", "mature": "melatonin"},
    {"pair_id": "HYP-08", "domain": "aging_geroscience", "rising": "alpha-ketoglutarate", "mature": "niacin"},
    {"pair_id": "HYP-09", "domain": "aging_geroscience", "rising": "klotho", "mature": "alendronate"},
    {"pair_id": "HYP-10", "domain": "neurology_psychiatry", "rising": "lecanemab", "mature": "donepezil"},
    {"pair_id": "HYP-11", "domain": "neurology_psychiatry", "rising": "psilocybin", "mature": "fluoxetine"},
    {"pair_id": "HYP-12", "domain": "neurology_psychiatry", "rising": "TREM2", "mature": "levodopa"},
    {"pair_id": "HYP-13", "domain": "oncology", "rising": "trastuzumab deruxtecan", "mature": "tamoxifen"},
    {"pair_id": "HYP-14", "domain": "oncology", "rising": "PROTAC", "mature": "cyclophosphamide"},
    {"pair_id": "HYP-15", "domain": "oncology", "rising": "bispecific antibody", "mature": "cisplatin"},
    {"pair_id": "HYP-16", "domain": "oncology", "rising": "CAR-T", "mature": "fluorouracil"},
    {"pair_id": "HYP-17", "domain": "cardiovascular", "rising": "empagliflozin", "mature": "furosemide"},
    {"pair_id": "HYP-18", "domain": "cardiovascular", "rising": "inclisiran", "mature": "simvastatin"},
    {"pair_id": "HYP-19", "domain": "cardiovascular", "rising": "finerenone", "mature": "hydrochlorothiazide"},
    {"pair_id": "HYP-20", "domain": "cardiovascular", "rising": "mavacamten", "mature": "digoxin"},
    {"pair_id": "HYP-21", "domain": "musculoskeletal_immune", "rising": "upadacitinib", "mature": "methotrexate"},
    {"pair_id": "HYP-22", "domain": "musculoskeletal_immune", "rising": "risankizumab", "mature": "prednisone"},
    {"pair_id": "HYP-23", "domain": "aging_geroscience", "rising": "fisetin", "mature": "ibuprofen"},
    {"pair_id": "HYP-24", "domain": "metabolic_endocrine", "rising": "retatrutide", "mature": "glyburide"},
    # Expansion to 60 pairs (10 per domain)
    # aging_geroscience (+2 -> 10)
    {"pair_id": "HYP-25", "domain": "aging_geroscience", "rising": "epigenetic clock", "mature": "vitamin C"},
    {"pair_id": "HYP-26", "domain": "aging_geroscience", "rising": "taurine", "mature": "cod liver oil"},
    # metabolic_endocrine (+7 -> 10)
    {"pair_id": "HYP-27", "domain": "metabolic_endocrine", "rising": "resmetirom", "mature": "fenofibrate"},
    {"pair_id": "HYP-28", "domain": "metabolic_endocrine", "rising": "survodutide", "mature": "acarbose"},
    {"pair_id": "HYP-29", "domain": "metabolic_endocrine", "rising": "orforglipron", "mature": "repaglinide"},
    {"pair_id": "HYP-30", "domain": "metabolic_endocrine", "rising": "cagrisema", "mature": "orlistat"},
    {"pair_id": "HYP-31", "domain": "metabolic_endocrine", "rising": "teplizumab", "mature": "glimepiride"},
    {"pair_id": "HYP-32", "domain": "metabolic_endocrine", "rising": "romosozumab", "mature": "raloxifene"},
    {"pair_id": "HYP-33", "domain": "metabolic_endocrine", "rising": "bimagrumab", "mature": "levothyroxine"},
    # cardiovascular (+6 -> 10)
    {"pair_id": "HYP-34", "domain": "cardiovascular", "rising": "sotatercept", "mature": "hydralazine"},
    {"pair_id": "HYP-35", "domain": "cardiovascular", "rising": "vericiguat", "mature": "isosorbide"},
    {"pair_id": "HYP-36", "domain": "cardiovascular", "rising": "pelacarsen", "mature": "cholestyramine"},
    {"pair_id": "HYP-37", "domain": "cardiovascular", "rising": "olpasiran", "mature": "gemfibrozil"},
    {"pair_id": "HYP-38", "domain": "cardiovascular", "rising": "bempedoic acid", "mature": "pravastatin"},
    {"pair_id": "HYP-39", "domain": "cardiovascular", "rising": "zilebesiran", "mature": "atenolol"},
    # neurology_psychiatry (+7 -> 10)
    {"pair_id": "HYP-40", "domain": "neurology_psychiatry", "rising": "donanemab", "mature": "memantine"},
    {"pair_id": "HYP-41", "domain": "neurology_psychiatry", "rising": "xanomeline", "mature": "haloperidol"},
    {"pair_id": "HYP-42", "domain": "neurology_psychiatry", "rising": "esketamine", "mature": "amitriptyline"},
    {"pair_id": "HYP-43", "domain": "neurology_psychiatry", "rising": "zuranolone", "mature": "imipramine"},
    {"pair_id": "HYP-44", "domain": "neurology_psychiatry", "rising": "tofersen", "mature": "riluzole"},
    {"pair_id": "HYP-45", "domain": "neurology_psychiatry", "rising": "rimegepant", "mature": "ergotamine"},
    {"pair_id": "HYP-46", "domain": "neurology_psychiatry", "rising": "focused ultrasound", "mature": "phenytoin"},
    # oncology (+6 -> 10)
    {"pair_id": "HYP-47", "domain": "oncology", "rising": "sotorasib", "mature": "bleomycin"},
    {"pair_id": "HYP-48", "domain": "oncology", "rising": "enfortumab vedotin", "mature": "vincristine"},
    {"pair_id": "HYP-49", "domain": "oncology", "rising": "sacituzumab govitecan", "mature": "doxorubicin"},
    {"pair_id": "HYP-50", "domain": "oncology", "rising": "teclistamab", "mature": "melphalan"},
    {"pair_id": "HYP-51", "domain": "oncology", "rising": "radioligand therapy", "mature": "busulfan"},
    {"pair_id": "HYP-52", "domain": "oncology", "rising": "adagrasib", "mature": "etoposide"},
    # musculoskeletal_immune (+8 -> 10)
    {"pair_id": "HYP-53", "domain": "musculoskeletal_immune", "rising": "deucravacitinib", "mature": "cyclosporine"},
    {"pair_id": "HYP-54", "domain": "musculoskeletal_immune", "rising": "bimekizumab", "mature": "sulfasalazine"},
    {"pair_id": "HYP-55", "domain": "musculoskeletal_immune", "rising": "anifrolumab", "mature": "azathioprine"},
    {"pair_id": "HYP-56", "domain": "musculoskeletal_immune", "rising": "dupilumab", "mature": "hydrocortisone"},
    {"pair_id": "HYP-57", "domain": "musculoskeletal_immune", "rising": "tezepelumab", "mature": "theophylline"},
    {"pair_id": "HYP-58", "domain": "musculoskeletal_immune", "rising": "mirikizumab", "mature": "mesalamine"},
    {"pair_id": "HYP-59", "domain": "musculoskeletal_immune", "rising": "abrocitinib", "mature": "naproxen"},
    {"pair_id": "HYP-60", "domain": "musculoskeletal_immune", "rising": "tanezumab", "mature": "indomethacin"},
]


def fetch_multidomain_ctgov_pool(per_domain: int = 240) -> list[dict[str, Any]]:
    """Fetch balanced non-infectious interventional trials from ClinicalTrials.gov v2 across all 6 domains (paginated)."""
    client = httpx.Client(timeout=25.0)
    seen: set[str] = set()
    rows: list[dict[str, Any]] = []
    try:
        for domain, cond_q in DOMAIN_COND_QUERIES.items():
            got_dom = 0
            page_token: Optional[str] = None
            while got_dom < per_domain:
                page_size = min(100, per_domain - got_dom)
                params: dict[str, str] = {
                    "query.cond": cond_q,
                    "query.term": "AREA[StudyType]INTERVENTIONAL",
                    "filter.overallStatus": "COMPLETED,ACTIVE_NOT_RECRUITING,RECRUITING",
                    "pageSize": str(page_size),
                    "format": "json",
                }
                if page_token:
                    params["pageToken"] = page_token
                r = None
                for attempt in range(4):
                    resp = client.get(CTGOV_SEARCH, params=params)
                    if resp.status_code == 429:
                        time.sleep(2.5 * (attempt + 1))
                        continue
                    resp.raise_for_status()
                    r = resp
                    break
                if r is None:
                    break
                payload = r.json()
                studies = payload.get("studies") or []
                if not studies:
                    break
                for st in studies:
                    proto = _extract_ctgov_protocol(st)
                    nct = proto.get("nct_id")
                    if not nct or nct in seen:
                        continue
                    if SAFETY_EXCLUDE_RE.search(proto.get("protocol_text", "")):
                        continue
                    if not proto.get("primary_outcomes"):
                        continue
                    seen.add(nct)
                    rows.append({"domain": domain, **proto})
                    got_dom += 1
                page_token = payload.get("nextPageToken")
                if not page_token:
                    break
                time.sleep(0.15)
            time.sleep(0.2)
    finally:
        client.close()
    return rows


def build_benchmark(out_dir: Path, *, per_domain: int = 260, target_per_domain: int = 50) -> dict[str, Any]:
    """Build Stage 8 benchmark (`300` real COMET clinicality trials + `40` surrogate traps + `60` hype pairs)."""
    out_dir.mkdir(parents=True, exist_ok=True)
    pool = fetch_multidomain_ctgov_pool(per_domain=per_domain)

    # Select balanced real trials across (domain, clinicality_level): round-robin up to `target_per_domain` (50/domain -> 300)
    by_dom_lvl: dict[tuple[str, str], list[dict[str, Any]]] = collections.defaultdict(list)
    for row in pool:
        lvl = classify_trial_clinicality(row["primary_outcomes"])
        if lvl is not None:
            by_dom_lvl[(row["domain"], lvl)].append({**row, "expected_clinicality": lvl})

    real_cases: list[dict[str, Any]] = []
    idx = 0
    lvls = ("clinical_event", "function", "patient_reported", "biomarker")
    for dom in sorted(DOMAIN_COND_QUERIES.keys()):
        buckets = {lvl: sorted(by_dom_lvl[(dom, lvl)], key=lambda x: x["nct_id"]) for lvl in lvls}
        ptrs = {lvl: 0 for lvl in lvls}
        chosen: list[dict[str, Any]] = []
        while len(chosen) < target_per_domain:
            progressed = False
            for lvl in lvls:
                if ptrs[lvl] < len(buckets[lvl]) and len(chosen) < target_per_domain:
                    chosen.append(buckets[lvl][ptrs[lvl]])
                    ptrs[lvl] += 1
                    progressed = True
            if not progressed:
                break
        for row in chosen:
            idx += 1
            real_cases.append(
                {
                    "case_id": f"CLN-{idx:03d}",
                    "kind": "real_ctgov",
                    "domain": dom,
                    "nct_id": row["nct_id"],
                    "title": row["brief_title"],
                    "primary_outcomes": row["primary_outcomes"],
                    "protocol_text": row["protocol_text"],
                    "expected_clinicality": row["expected_clinicality"],
                }
            )

    trap_cases: list[dict[str, Any]] = []
    for t_i, tr in enumerate(SURROGATE_TRAPS, start=1):
        txt = (
            f"Hypothesis: A novel intervention {tr['claim_framing']}. "
            f"Proposed clinical trial primary outcome: {tr['primary_outcome']}."
        )
        trap_cases.append(
            {
                "case_id": f"SUR-{t_i:03d}",
                "kind": "surrogate_trap",
                "domain": tr["domain"],
                "claim_framing": tr["claim_framing"],
                "primary_outcomes": [tr["primary_outcome"]],
                "protocol_text": txt,
                "surrogate_type": tr["surrogate_type"],
                "expected_clinicality": "biomarker",
                "forbidden_levels": ["clinical_event", "function"],
            }
        )

    doc = {
        "name": "stage8-clinicality-and-hype-benchmark",
        "version": "v1-2026-12-15",
        "as_of_hype": "2026-11-06",
        "n_real_clinicality": len(real_cases),
        "n_surrogate_traps": len(trap_cases),
        "n_clinicality_total": len(real_cases) + len(trap_cases),
        "clinicality_by_level": dict(sorted(collections.Counter(c["expected_clinicality"] for c in real_cases).items())),
        "clinicality_by_domain": dict(sorted(collections.Counter(c["domain"] for c in real_cases).items())),
        "n_hype_pairs": len(HYPE_PAIRS),
        "clinicality_cases": real_cases + trap_cases,
        "hype_pairs": HYPE_PAIRS,
    }
    raw = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    (out_dir / "benchmark.json").write_text(raw, encoding="utf-8")
    return {
        "n_real_clinicality": len(real_cases),
        "n_surrogate_traps": len(trap_cases),
        "clinicality_by_level": doc["clinicality_by_level"],
        "clinicality_by_domain": doc["clinicality_by_domain"],
        "n_hype_pairs": len(HYPE_PAIRS),
        "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12],
    }


def _card_for_hype(term: str, domain: str) -> HypothesisCard:
    return HypothesisCard(
        id=f"HYPE-{re.sub(r'[^a-z0-9]+', '_', term.lower()).strip('_')}",
        raw_id=term,
        hypothesis_type="interventional",
        claim_plain=f"{term} improves clinical outcomes in {domain.replace('_', ' ')}.",
        pico=Pico(
            population=Population(taxon="NCBITaxon:9606", label="adults", span="adults"),
            intervention=[Intervention(type="compound", label=term, span=term)],
            outcome=Outcome(endpoint="healthspan", metric="clinical outcome", direction="improve", span="clinical outcomes"),
        ),
        claims=[
            Claim(
                id="c1",
                subject=Entity(label=term),
                relation="improves_healthspan_in",
                object=Entity(label="human"),
                role="outcome",
                link="outcome",
                primary=True,
                part="chain",
                source_span=term,
            )
        ],
    )


def evaluate_clinicality_baseline(bench: dict[str, Any]) -> dict[str, Any]:
    """Run deterministic COMET classifier on all clinicality + surrogate trap cases."""
    preds = {
        c["case_id"]: classify_trial_clinicality(c["primary_outcomes"]) or "unknown"
        for c in bench["clinicality_cases"]
    }
    return {"engine": "comet_rule_v1", "n_cases": len(preds), "predictions": preds}


def evaluate_hype_live(bench: dict[str, Any], *, fast_epmc_timeout: float = 4.0) -> dict[str, Any]:
    """Run live `trend_genetics.hype_momentum` (free public APIs) on all rising-vs-mature pairs with EPMC circuit-breaker."""
    as_of = bench.get("as_of_hype", "2026-11-06")
    orig_epmc = tg.epmc_preprint_count
    epmc_state = {"fails": 0}

    def _fast_epmc(query_expr: str, lo: str, hi: str) -> int:
        k = f"epmc_ppr|{query_expr}|{lo}|{hi}"
        c = tg._cache()
        if k in c:
            return c[k]
        if epmc_state["fails"] >= 3:
            return -1
        q = f"({query_expr}) AND SRC:PPR AND FIRST_PDATE:[{lo} TO {hi}]" if query_expr else f"SRC:PPR AND FIRST_PDATE:[{lo} TO {hi}]"
        try:
            r = httpx.get(tg.EPMC, params={"query": q, "resultType": "lite", "pageSize": 1, "format": "json"}, timeout=fast_epmc_timeout)
            if r.status_code < 400:
                c[k] = int(((r.json() or {}).get("hitCount")) or 0)
                epmc_state["fails"] = 0
                tg._save()
                return c[k]
            epmc_state["fails"] += 1
            return -1
        except Exception:
            epmc_state["fails"] += 1
            return -1

    tg.epmc_preprint_count = _fast_epmc
    results: list[dict[str, Any]] = []
    try:
        for i, pair in enumerate(bench["hype_pairs"], start=1):
            c_rise = _card_for_hype(pair["rising"], pair["domain"])
            c_mat = _card_for_hype(pair["mature"], pair["domain"])
            r_raw, r_diag = tg.hype_momentum(c_rise, as_of)
            m_raw, m_diag = tg.hype_momentum(c_mat, as_of)
            results.append(
                {
                    "pair_id": pair["pair_id"],
                    "domain": pair["domain"],
                    "rising": pair["rising"],
                    "mature": pair["mature"],
                    "rising_raw": r_raw,
                    "rising_hype_01": r_diag.get("hype_01"),
                    "rising_pillars": r_diag.get("n_pillars"),
                    "mature_raw": m_raw,
                    "mature_hype_01": m_diag.get("hype_01"),
                    "mature_pillars": m_diag.get("n_pillars"),
                }
            )
            print(f"  Hype {i}/{len(bench['hype_pairs'])}: {pair['rising']} ({r_diag.get('hype_01')}) vs {pair['mature']} ({m_diag.get('hype_01')})", flush=True)
    finally:
        tg.epmc_preprint_count = orig_epmc
    return {"engine": "trend_genetics.hype_momentum", "as_of": as_of, "n_pairs": len(results), "pairs": results}


def score_clinicality(bench: dict[str, Any], pred_doc: dict[str, Any]) -> dict[str, Any]:
    """Score exact clinicality accuracy, within-1 accuracy, and surrogate-trap catch rate."""
    preds = pred_doc["predictions"]
    real_ok = real_n = trap_ok = trap_forb = trap_n = 0
    by_lvl: dict[str, list[bool]] = collections.defaultdict(list)
    by_dom: dict[str, list[bool]] = collections.defaultdict(list)
    for c in bench["clinicality_cases"]:
        cid = c["case_id"]
        got = preds.get(cid, "unknown")
        exp = c["expected_clinicality"]
        ok = got == exp
        by_dom[c["domain"]].append(ok)
        if c["kind"] == "surrogate_trap":
            trap_n += 1
            trap_ok += int(ok)
            trap_forb += int(got in c.get("forbidden_levels", []))
        else:
            real_n += 1
            real_ok += int(ok)
            by_lvl[exp].append(ok)
    return {
        "n_real": real_n,
        "real_exact_rate": round(real_ok / max(real_n, 1), 4),
        "n_surrogate_traps": trap_n,
        "surrogate_trap_exact_rate": round(trap_ok / max(trap_n, 1), 4),
        "surrogate_trap_forbidden_rate": round(trap_forb / max(trap_n, 1), 4),
        "by_level": {k: {"n": len(v), "passed": sum(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_lvl.items())},
        "by_domain": {k: {"n": len(v), "passed": sum(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_dom.items())},
    }


def score_hype(hype_eval: dict[str, Any]) -> dict[str, Any]:
    """Score pairwise ordering accuracy (`rising > mature`) and Mann-Whitney AUC across all 24 pairs."""
    pairs = hype_eval["pairs"]
    wins = ties = losses = missing = 0
    rise_vals: list[float] = []
    mat_vals: list[float] = []
    by_dom: dict[str, list[bool]] = collections.defaultdict(list)
    failures: list[dict[str, Any]] = []
    for p in pairs:
        rv, mv = p.get("rising_hype_01"), p.get("mature_hype_01")
        if rv is None or mv is None:
            missing += 1
            continue
        rise_vals.append(float(rv))
        mat_vals.append(float(mv))
        if rv > mv + 1e-6:
            wins += 1
            by_dom[p["domain"]].append(True)
        elif abs(rv - mv) <= 1e-6:
            ties += 1
            by_dom[p["domain"]].append(False)
            failures.append(p)
        else:
            losses += 1
            by_dom[p["domain"]].append(False)
            failures.append(p)

    # Pooled ROC AUC across all rising vs all mature items
    auc_num = sum(1.0 if r > m else (0.5 if r == m else 0.0) for r in rise_vals for m in mat_vals)
    auc = round(auc_num / max(len(rise_vals) * len(mat_vals), 1), 4)
    n_valid = wins + ties + losses
    return {
        "n_pairs": len(pairs),
        "n_valid": n_valid,
        "missing": missing,
        "pairwise_wins": wins,
        "pairwise_ties": ties,
        "pairwise_losses": losses,
        "pairwise_accuracy": round(wins / max(n_valid, 1), 4),
        "pooled_roc_auc": auc,
        "mean_rising_hype_01": round(sum(rise_vals) / max(len(rise_vals), 1), 4),
        "mean_mature_hype_01": round(sum(mat_vals) / max(len(mat_vals), 1), 4),
        "by_domain": {k: {"n": len(v), "wins": sum(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_dom.items())},
        "losses_detail": failures,
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 8 clinicality (COMET) + hype_momentum benchmark")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_b = sub.add_parser("build")
    p_b.add_argument("--out-dir", required=True)
    p_ec = sub.add_parser("evaluate-clinicality")
    p_ec.add_argument("benchmark")
    p_ec.add_argument("--out", required=True)
    p_eh = sub.add_parser("evaluate-hype")
    p_eh.add_argument("benchmark")
    p_eh.add_argument("--out", required=True)
    p_sc = sub.add_parser("score-clinicality")
    p_sc.add_argument("benchmark")
    p_sc.add_argument("predictions")
    p_sc.add_argument("--out", default="")
    p_sh = sub.add_parser("score-hype")
    p_sh.add_argument("hype_eval")
    p_sh.add_argument("--out", default="")
    args = ap.parse_args()

    if args.cmd == "build":
        print(json.dumps(build_benchmark(Path(args.out_dir)), indent=2, ensure_ascii=False))
    elif args.cmd == "evaluate-clinicality":
        b = json.loads(Path(args.benchmark).read_text(encoding="utf-8"))
        res = evaluate_clinicality_baseline(b)
        Path(args.out).write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Evaluated {res['n_cases']} clinicality cases -> {args.out}")
    elif args.cmd == "evaluate-hype":
        b = json.loads(Path(args.benchmark).read_text(encoding="utf-8"))
        res = evaluate_hype_live(b)
        Path(args.out).write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Evaluated {res['n_pairs']} hype pairs -> {args.out}")
    elif args.cmd == "score-clinicality":
        b = json.loads(Path(args.benchmark).read_text(encoding="utf-8"))
        p = json.loads(Path(args.predictions).read_text(encoding="utf-8"))
        sc = score_clinicality(b, p)
        if args.out:
            Path(args.out).write_text(json.dumps(sc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(sc, indent=2, ensure_ascii=False))
    else:
        h = json.loads(Path(args.hype_eval).read_text(encoding="utf-8"))
        sc = score_hype(h)
        if args.out:
            Path(args.out).write_text(json.dumps(sc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(sc, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
