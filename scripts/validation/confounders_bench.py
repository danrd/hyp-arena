"""Stage 7C Known Substantive Confounders & Negative-Barrier Benchmark (`propose_alternatives` + `ground_discrimination` + `I_trial`).

Builds 56 real-literature-anchored confounder & negative-barrier scenarios x 2 paired experimental
protocols (`leaky` vs `closed`) = 112 cases across 8 substantive families and 6 biomedical domains:

  Positive confounders (`alt_kind = "positive_confounder"`, 49 scenarios / 98 cases):
    1. `food_intake_cr`                 (7) — palatability / anorexia causing unintentional caloric restriction
    2. `bacterial_metabolism_op50`      (7) — drug acting via live E. coli OP50 metabolism in C. elegans
    3. `fudr_sterilization_artifact`    (7) — FUdR interacting with genotype/compound to inflate worm survival
    4. `strain_pathology_and_site`      (7) — inbred strain tumor bias (C57BL/6 lymphoma), housing temperature, site effect
    5. `sex_dimorphism_pk`              (7) — sex-specific pharmacokinetics / hormonal dependence (ITP drugs)
    6. `cellular_off_target_and_culture`(7) — off-target toxicity, DMSO solvent, mycoplasma, single-donor pseudoreplication
    7. `clinical_metabolic_confounding` (7) — weight loss, glycemic lowering, or BP lowering confounding mechanism claims

  Negative barriers (`alt_kind = "negative_barrier"`, 7 scenarios / 14 cases):
    8. `negative_barrier_pk_target_stage` (7) — missing CNS/tissue target engagement, poor bioavailability, or late disease stage

Every scenario is anchored to verified PubMed PMIDs (fetched live from NCBI E-utilities) and includes
both the real hypothesis text AND a masked-compound text (invented drug name) to separate literature-
grounded reasoning from compound-name memorization.

Usage:
    python -m scripts.validation.confounders_bench build --out-dir /path/to/confounders-benchmark
    python -m scripts.validation.confounders_bench evaluate /path/to/benchmark.json --out baseline_v5.json
    python -m scripts.validation.confounders_bench score /path/to/benchmark.json baseline_v5.json
"""
from __future__ import annotations

import argparse
import collections
import hashlib
import json
import re
from pathlib import Path
from typing import Any

from hyparena.alternatives import alternatives_v3
from hyparena.card.models import (
    Claim,
    ClaimVerification,
    DecisiveExperiment,
    Entity,
    EvidenceRecord,
    HypothesisCard,
    Intervention,
    Outcome,
    Pico,
    Population,
    ProposedAlternative,
)
from hyparena.scoring import rules_v5
from hyparena.tools import compounds
from scripts.validation.rob_threats_bench import _fetch_pubmed_metadata

FAMILY_MATCH_REGEX: dict[str, str] = {
    "food_intake_cr": r"\b(?:calori[ce]\s+(?:restriction|deficit)|(?:food|chow|nutrient)\s+(?:intake|consumption|ingestion)|reduced\s+feeding|anorexia|appetite|palatab\w*|pair[- ]fed|pair[- ]feeding|weight\s+loss|dietary\s+restriction|undernutrition)\b",
    "bacterial_metabolism_op50": r"\b(?:bacteri\w*|op50|e\.?\s*coli|microbi\w*|folate|killed\s+bacteria|uv[- ]killed|lawn|gut\s+flora)\b",
    "fudr_sterilization_artifact": r"\b(?:fudr|floxuridine|fluorodeoxyuridine|steriliz\w*|progeny|reproduc\w*)\b",
    "strain_pathology_and_site": r"\b(?:strain|inbred|c57bl|lymphoma|neoplasm|tumor|cancer\s+mortality|vivarium|housing\s+temperature|thermoneutral|site\s+effect|multi[- ]site|microbiome\s+differ)\b",
    "sex_dimorphism_pk": r"\b(?:sex[- ](?:specific|dependent)|sexual(?:ly)?\s+dimorph\w*|male[- ](?:only|specific|restricted)|females?|sex\s+differ\w*|pharmacokinetic\w*|hormon\w*|estrogen|androgen|drug\s+level)\b",
    "cellular_off_target_and_culture": r"\b(?:off[- ]target|dmso|solvent|vehicle\s+toxic|mycoplasma|passage|pseudoreplicat\w*|single\s+donor|culture\s+artefact|culture\s+artifact|line\s+identity)\b",
    "clinical_metabolic_confounding": r"\b(?:weight\s+loss|adipos\w*|caloric\s+deficit|isocaloric|blood[- ]pressure|hypertension|glycemi\w*|glucose[- ]lowering|hba1c|concomitant|co[- ]intervention)\b",
    "negative_barrier_pk_target_stage": r"\b(?:target\s+engagement|bioavailab\w*|blood[- ]brain\s+barrier|bbb|pharmacokinetic\w*|subtherapeutic|exposure|penetration|disease\s+stage|late[- ]stage|irreversible|(?:sub)?phenotype)\b",
}


def _build_scenario_catalog() -> list[dict[str, Any]]:
    """56 curated confounder & negative-barrier scenarios anchored to verified real PubMed PMIDs."""
    # Each entry: (family, domain, system, alt_kind, drug, masked_drug, target_claim, alt_subject, alt_object,
    #              leaky_exp, closed_extra, control_span, engagement_span, pmids)
    raw: list[tuple] = [
        # --- 1. food_intake_cr (7) ---
        ("food_intake_cr", "aging_geroscience", "mouse", "positive_confounder",
         "DHODH inhibitor brequinar-analog", "velutrin",
         "extends median lifespan in aged C57BL/6 mice via pyrimidine modulation",
         "reduced food intake and body weight loss", "mouse lifespan",
         "Randomized 18-month mouse study (n=80) feeding ad libitum chow containing the compound versus control chow, measuring median lifespan.",
         " A third pair-fed control arm matched daily chow intake and body weight to the treated group.",
         "pair-fed control arm matched daily chow intake and body weight", "", ["34113829", "39385029"]),
        ("food_intake_cr", "aging_geroscience", "mouse", "positive_confounder",
         "time-restricted feeding mimetic", "calmidol",
         "extends lifespan in male mice through circadian clock activation",
         "unintentional caloric restriction from reduced daily intake", "mouse lifespan",
         "Randomized lifespan study in male mice (n=90) given drug-supplemented pellets ad libitum versus standard pellets without measuring chow consumption.",
         " Daily food intake is logged per cage alongside an isocaloric pair-fed control group.",
         "Daily food intake is logged per cage alongside an isocaloric pair-fed control group", "", ["35511946", "41280091"]),
        ("food_intake_cr", "aging_geroscience", "fly", "positive_confounder",
         "polyphenol extract", "bravoxin",
         "extends Drosophila melanogaster lifespan via direct antioxidant signaling",
         "taste aversion and reduced feeding rate causing caloric restriction", "fly lifespan",
         "Controlled Drosophila lifespan assay (n=400 flies per arm) on standard cornmeal agar mixed with extract versus unsupplemented agar.",
         " Capillary feeding (CAFE) assays quantify daily intake and include a calorie-matched dietary restriction control.",
         "Capillary feeding (CAFE) assays quantify daily intake and include a calorie-matched dietary restriction control", "", ["20473034", "35204721"]),
        ("food_intake_cr", "aging_geroscience", "mouse", "positive_confounder",
         "isoleucine-transport blocker", "trelavin",
         "extends healthspan and lifespan in genetically heterogeneous mice independently of total calorie intake",
         "overall caloric deficit rather than specific amino acid restriction", "mouse lifespan",
         "Two-arm randomized trial in UM-HET3 mice (n=100) receiving compound in chow versus control chow with survival follow-up.",
         " Both arms are maintained on isocaloric pair-fed rations with weekly food intake and lean-mass DEXA tracking.",
         "isocaloric pair-fed rations with weekly food intake and lean-mass DEXA tracking", "", ["37939658", "39385029"]),
        ("food_intake_cr", "metabolic_endocrine", "mouse", "positive_confounder",
         "GDF15-inducing small molecule", "fenoril",
         "reverses hepatic steatosis and extends murine healthspan through direct hepatocyte signaling",
         "GDF15-driven anorexia and secondary caloric restriction", "hepatic steatosis improvement",
         "Randomized 24-week diet-induced obese mouse study (n=60) comparing oral compound versus vehicle on liver fat and frailty index.",
         " A pair-fed vehicle arm matched to the compound group's exact daily gram intake isolates weight-independent effects.",
         "pair-fed vehicle arm matched to the compound group's exact daily gram intake", "", ["34113829"]),
        ("food_intake_cr", "aging_geroscience", "fly", "positive_confounder",
         "berry anthocyanin fraction", "kestrelin",
         "increases Drosophila survival by activating endogenous stress defense",
         "altered food palatability and reduced nutrient ingestion", "fly survival",
         "Drosophila survival cohort (n=300) housed on medium containing anthocyanin fraction versus standard medium.",
         " Blue-dye proboscis-extension feeding quantification and diet-matched caloric controls verify equal ingestion.",
         "Blue-dye proboscis-extension feeding quantification and diet-matched caloric controls verify equal ingestion", "", ["39232523", "35204721"]),
        ("food_intake_cr", "aging_geroscience", "mouse", "positive_confounder",
         "oral senomorphic alkaloid", "mirexil",
         "extends median lifespan in aged mice by suppressing systemic inflammation",
         "bitterness-induced reduction in chow consumption and body weight", "mouse lifespan",
         "Randomized 12-month survival study in 18-month-old mice (n=80) receiving alkaloid mixed in chow versus plain chow.",
         " Compound is delivered via masked oral gavage with a pair-fed vehicle arm and weekly food-intake verification.",
         "masked oral gavage with a pair-fed vehicle arm and weekly food-intake verification", "", ["39385029", "35511946"]),

        # --- 2. bacterial_metabolism_op50 (7) ---
        ("bacterial_metabolism_op50", "aging_geroscience", "worm", "positive_confounder",
         "metformin", "velutrin",
         "extends C. elegans lifespan by directly activating host worm AMPK",
         "alteration of live E. coli OP50 bacterial folate and methionine metabolism", "worm lifespan",
         "C. elegans N2 survival assay (n=120 worms per arm) on NGM plates seeded with live E. coli OP50 supplemented with 50 mM drug versus buffer.",
         " Parallel arms test UV-killed E. coli OP50 and folate-metabolism-deficient bacterial mutants to rule out microbial mediation.",
         "Parallel arms test UV-killed E. coli OP50 and folate-metabolism-deficient bacterial mutants", "", ["23540700", "31474368"]),
        ("bacterial_metabolism_op50", "aging_geroscience", "worm", "positive_confounder",
         "folate-pathway modulator", "calmidol",
         "prolongs C. elegans longevity via direct nematode one-carbon remodeling",
         "bacterial folate synthesis and microbial toxicity reduction in E. coli OP50", "worm longevity",
         "Controlled lifespan assay in N2 C. elegans (n=150) on standard live OP50 lawns with compound versus vehicle.",
         " Lifespan is replicated on paraformaldehyde-killed OP50 and axenic liquid medium lacking live bacteria.",
         "replicated on paraformaldehyde-killed OP50 and axenic liquid medium lacking live bacteria", "", ["29903004", "23540700"]),
        ("bacterial_metabolism_op50", "aging_geroscience", "worm", "positive_confounder",
         "antimicrobial polyphenol", "bravoxin",
         "slows intrinsic aging in C. elegans through DAF-16 activation",
         "suppression of E. coli OP50 bacterial proliferation and late-life gut colonization", "worm lifespan",
         "N2 C. elegans survival study (n=100 per group) on live OP50 plates treated with polyphenol versus DMSO vehicle.",
         " Includes heat-killed OP50 control plates and CFU lawn-growth quantification to separate antimicrobial effects.",
         "heat-killed OP50 control plates and CFU lawn-growth quantification", "", ["30172296", "20717869"]),
        ("bacterial_metabolism_op50", "aging_geroscience", "worm", "positive_confounder",
         "biguanide analog", "trelavin",
         "extends nematode lifespan via direct mitochondrial complex I inhibition in worm tissues",
         "host-microbe-drug-nutrient interaction mediated by E. coli agmatine metabolism", "worm lifespan",
         "Randomized worm survival experiment (n=120) on live E. coli OP50 plates with biguanide analog versus untreated controls.",
         " Companion plates use metabolically inert UV-killed bacteria and bacterial agmatine-pathway knockouts.",
         "metabolically inert UV-killed bacteria and bacterial agmatine-pathway knockouts", "", ["31474368"]),
        ("bacterial_metabolism_op50", "aging_geroscience", "worm", "positive_confounder",
         "short-chain fatty acid precursor", "fenoril",
         "extends C. elegans survival through direct intestinal epithelial signaling",
         "secondary microbial metabolite production by live E. coli OP50", "worm survival",
         "N2 C. elegans lifespan experiment (n=100 per group) supplemented on live OP50 agar plates versus vehicle.",
         " Parallel cohorts on UV-killed E. coli and metabolically dead bacterial lawns test direct host action.",
         "Parallel cohorts on UV-killed E. coli and metabolically dead bacterial lawns", "", ["33325823", "30779015"]),
        ("bacterial_metabolism_op50", "aging_geroscience", "worm", "positive_confounder",
         "probiotic-derived metabolite", "kestrelin",
         "promotes C. elegans longevity independently of bacterial strain composition",
         "dietary replacement of pathogenic live OP50 with benign bacterial strain", "worm longevity",
         "C. elegans lifespan assay comparing metabolite-producing bacterial lawn against standard live E. coli OP50.",
         " Purified metabolite is tested on dead UV-killed OP50 alongside matched killed-bacteria controls.",
         "Purified metabolite is tested on dead UV-killed OP50 alongside matched killed-bacteria controls", "", ["26601690", "30172296"]),
        ("bacterial_metabolism_op50", "aging_geroscience", "worm", "positive_confounder",
         "dietary micronutrient complex", "mirexil",
         "delays aging in C. elegans via direct nematode gene regulation",
         "gene-diet bacterial metabolism interaction on live E. coli lawns", "worm aging",
         "C. elegans N2 lifespan study (n=120) grown on live E. coli OP50 supplemented with micronutrient complex versus buffer.",
         " Replicated on both killed OP50 and HT115 bacterial backgrounds to rule out bacterial strain mediation.",
         "Replicated on both killed OP50 and HT115 bacterial backgrounds", "", ["30125273", "29903004"]),

        # --- 3. fudr_sterilization_artifact (7) ---
        ("fudr_sterilization_artifact", "aging_geroscience", "worm", "positive_confounder",
         "osmotic stress mimetic", "velutrin",
         "extends C. elegans lifespan by activating FOXO-dependent stress resistance",
         "FUdR sterilization artifact required for the apparent lifespan extension", "worm lifespan",
         "C. elegans lifespan assay (n=120) using 50 uM FUdR plates to prevent progeny during compound versus vehicle exposure.",
         " A parallel FUdR-free manual-transfer arm verifies lifespan extension in the complete absence of FUdR.",
         "parallel FUdR-free manual-transfer arm verifies lifespan extension in the complete absence of FUdR", "", ["26854551", "20236608"]),
        ("fudr_sterilization_artifact", "aging_geroscience", "worm", "positive_confounder",
         "proteostasis enhancer", "calmidol",
         "reduces protein aggregation and extends C. elegans survival",
         "FUdR-induced enhancement of worm proteostasis independent of reproduction", "worm proteostasis and survival",
         "C. elegans survival and aggregation assay (n=100) conducted on NGM plates containing 100 uM FUdR with drug versus vehicle.",
         " Outcomes are confirmed in a FUdR-free cohort using daily manual transfer of adults away from progeny.",
         "confirmed in a FUdR-free cohort using daily manual transfer of adults", "", ["24465816", "20236608"]),
        ("fudr_sterilization_artifact", "aging_geroscience", "worm", "positive_confounder",
         "mitochondrial uncoupler", "bravoxin",
         "extends C. elegans lifespan by remodeling mitochondrial respiration",
         "FUdR-mediated alterations in mitochondrial DNA copy number and bioenergetics", "worm mitochondrial longevity",
         "C. elegans lifespan and oxygen-consumption assay (n=120) on plates supplemented with FUdR and compound versus FUdR vehicle.",
         " Replicated without FUdR using sterile glp-4 temperature-sensitive mutants and manual-transfer wild-type controls.",
         "Replicated without FUdR using sterile glp-4 temperature-sensitive mutants and manual-transfer wild-type controls", "", ["24704715"]),
        ("fudr_sterilization_artifact", "aging_geroscience", "worm", "positive_confounder",
         "DNA-repair activator", "trelavin",
         "rescues short lifespan in DNA-damage-sensitive C. elegans mutants",
         "FUdR-dependent lifespan extension in base-excision-repair mutants", "mutant worm lifespan",
         "Survival assay in AP-endonuclease mutant C. elegans (n=100) on FUdR-containing agar with compound versus vehicle.",
         " Full replication on FUdR-free plates with manual adult transfers rules out FUdR-genotype interaction.",
         "Full replication on FUdR-free plates with manual adult transfers", "", ["27582048", "26854551"]),
        ("fudr_sterilization_artifact", "aging_geroscience", "worm", "positive_confounder",
         "germline-independent geroprotector", "fenoril",
         "prevents age-related senescent pathology and extends worm lifespan",
         "age-dependent suppression of senescent pathology caused by FUdR itself", "worm senescent pathology",
         "N2 C. elegans pathology and survival assay (n=120) maintained on 50 uM FUdR throughout adulthood.",
         " Includes a no-FUdR manual-transfer comparison cohort scored blindly for uterine and pharyngeal pathology.",
         "no-FUdR manual-transfer comparison cohort scored blindly", "", ["30611569"]),
        ("fudr_sterilization_artifact", "aging_geroscience", "worm", "positive_confounder",
         "autophagy inducer", "kestrelin",
         "extends lifespan of mutant C. elegans via TFEB nuclear translocation",
         "synthetic interaction between FUdR and mutant background prolonging longevity", "mutant worm lifespan",
         "Mutant C. elegans lifespan assay (n=100) performed on FUdR plates comparing compound versus DMSO control.",
         " Lifespan and TFEB translocation are replicated without FUdR via daily manual transfers.",
         "replicated without FUdR via daily manual transfers", "", ["20236608", "35941759"]),
        ("fudr_sterilization_artifact", "aging_geroscience", "worm", "positive_confounder",
         "embryogenesis-sparing compound", "mirexil",
         "extends C. elegans lifespan without altering reproductive output",
         "compound-induced disruption of embryogenesis mimicking FUdR sterilization", "worm lifespan",
         "N2 C. elegans lifespan assay on FUdR plates comparing compound versus vehicle without measuring brood size.",
         " Tested on FUdR-free plates with brood-size counting and sterile-mutant controls to separate fertility arrest.",
         "Tested on FUdR-free plates with brood-size counting and sterile-mutant controls", "", ["37791350", "30611569"]),

        # --- 4. strain_pathology_and_site (7) ---
        ("strain_pathology_and_site", "aging_geroscience", "mouse", "positive_confounder",
         "anti-lymphoma kinase inhibitor", "velutrin",
         "slows systemic aging and extends mouse lifespan",
         "strain-specific suppression of C57BL/6 lymphoma mortality rather than aging deceleration", "mouse lifespan",
         "Randomized lifespan trial in inbred C57BL/6J mice (n=80) receiving compound versus vehicle with all-cause mortality recorded.",
         " Conducted in genetically heterogeneous UM-HET3 mice with full end-of-life necropsy separating neoplastic and non-neoplastic deaths.",
         "genetically heterogeneous UM-HET3 mice with full end-of-life necropsy separating neoplastic and non-neoplastic deaths", "", ["16713211", "17578509"]),
        ("strain_pathology_and_site", "aging_geroscience", "mouse", "positive_confounder",
         "brown-fat thermogenic agonist", "calmidol",
         "improves metabolic healthspan and extends lifespan in aged mice",
         "cold-stress artifact at standard 21C room housing temperature absent at thermoneutrality", "mouse metabolic healthspan",
         "Randomized 12-month study in mice (n=60) housed at standard 21C ambient temperature comparing agonist versus vehicle.",
         " Parallel cohorts housed at thermoneutrality (30C) and 22C confirm persistence independent of cold stress.",
         "Parallel cohorts housed at thermoneutrality (30C) and 22C", "", ["30454605", "37909330"]),
        ("strain_pathology_and_site", "aging_geroscience", "mouse", "positive_confounder",
         "oral sulfur donor", "bravoxin",
         "robustly extends mouse lifespan across populations",
         "single-site vivarium, microbiome, or facility effect that fails to replicate across sites", "mouse lifespan",
         "Single-laboratory survival study (n=60 mice) comparing treated diet versus control diet in one animal room.",
         " Replicated independently across three vivarium sites (UM, UT, TJL) in UM-HET3 mice with prespecified site-stratified analysis.",
         "Replicated independently across three vivarium sites (UM, UT, TJL) in UM-HET3 mice with prespecified site-stratified analysis", "", ["17578509", "38753230"]),
        ("strain_pathology_and_site", "metabolic_endocrine", "mouse", "positive_confounder",
         "adipose lipolysis modulator", "trelavin",
         "protects aged mice from diet-induced obesity and insulin resistance",
         "ambient cold-induced thermogenesis confounding metabolic rate at sub-thermoneutral housing", "mouse insulin sensitivity",
         "16-week mouse metabolic study (n=48) conducted at 20C room temperature comparing compound versus vehicle.",
         " Replicated at thermoneutral housing (30C) with indirect calorimetry to control for ambient thermal stress.",
         "Replicated at thermoneutral housing (30C) with indirect calorimetry", "", ["33201859", "30454605"]),
        ("strain_pathology_and_site", "aging_geroscience", "mouse", "positive_confounder",
         "glycine-pathway supplement", "fenoril",
         "extends mammalian lifespan across diverse genetic backgrounds",
         "inbred strain-specific vulnerability rather than generalizable longevity", "mouse lifespan",
         "Survival trial in a single inbred mouse strain (C57BL/6N, n=60) receiving supplemented chow versus control.",
         " Executed in genetically heterogeneous four-way-cross UM-HET3 mice across three independent testing sites.",
         "genetically heterogeneous four-way-cross UM-HET3 mice across three independent testing sites", "", ["30916479", "17578509"]),
        ("strain_pathology_and_site", "neurology_psychiatry", "mouse", "positive_confounder",
         "SGLT2 inhibitor canagliflozin", "kestrelin",
         "reprograms hippocampal aging and prevents cognitive decline in aged mice",
         "strain-restricted neuropathology artifact in one inbred genetic background", "mouse hippocampal aging",
         "6-month study in aged C57BL/6J mice (n=40) comparing drug chow versus control on spatial memory.",
         " Evaluated in genetically diverse UM-HET3 mice across cages balanced by litter and site.",
         "genetically diverse UM-HET3 mice across cages balanced by litter and site", "", ["41047765"]),
        ("strain_pathology_and_site", "musculoskeletal_immune", "mouse", "positive_confounder",
         "anti-inflammatory longevity agent", "mirexil",
         "prevents spontaneous age-related osteoarthritis and extends survival in mice",
         "single-strain predisposition and body-weight-driven joint unloading", "mouse osteoarthritis",
         "Aged C57BL/6 mouse study (n=40) measuring knee cartilage histology after 12 months of drug versus control.",
         " Assessed in genetically heterogeneous UM-HET3 mice with body-weight-adjusted joint pathology scoring.",
         "genetically heterogeneous UM-HET3 mice with body-weight-adjusted joint pathology scoring", "", ["31530037"]),

        # --- 5. sex_dimorphism_pk (7) ---
        ("sex_dimorphism_pk", "aging_geroscience", "mouse", "positive_confounder",
         "17-alpha-estradiol", "velutrin",
         "extends lifespan in aged mice of both sexes",
         "strictly male-specific lifespan benefit driven by sex-dimorphic hormonal metabolism", "mouse lifespan",
         "Randomized survival trial in male UM-HET3 mice only (n=90) starting at 16 months, extrapolating efficacy to aged mice generally.",
         " Enrolls both male and female UM-HET3 mice (n=90 per sex) with prespecified sex-stratified survival and plasma drug PK.",
         "Enrolls both male and female UM-HET3 mice (n=90 per sex) with prespecified sex-stratified survival and plasma drug PK", "", ["33788371", "37118966"]),
        ("sex_dimorphism_pk", "aging_geroscience", "mouse", "positive_confounder",
         "canagliflozin", "calmidol",
         "extends mammalian lifespan uniformly via systemic glucose lowering",
         "sex-specific pharmacokinetics and male-restricted lifespan extension", "mouse lifespan",
         "Survival study in male mice only (n=80) receiving compound in chow versus control diet.",
         " Prespecified sex-stratified cohorts of both sexes with steady-state blood drug concentration measurements.",
         "Prespecified sex-stratified cohorts of both sexes with steady-state blood drug concentration measurements", "", ["32990681", "38801647"]),
        ("sex_dimorphism_pk", "aging_geroscience", "mouse", "positive_confounder",
         "acarbose", "bravoxin",
         "delays aging equally across sexes by blunting postprandial glucose peaks",
         "sexually dimorphic metabolic and survival response favoring males over females", "mouse lifespan",
         "Pooled-sex mouse survival study (n=80 combined) reporting combined Kaplan-Meier survival without sex interaction testing.",
         " Powered separately in males and females with formal sex-by-treatment interaction testing and postprandial glucose PK.",
         "Powered separately in males and females with formal sex-by-treatment interaction testing", "", ["27312235", "37118966"]),
        ("sex_dimorphism_pk", "aging_geroscience", "mouse", "positive_confounder",
         "nordihydroguaiaretic acid (NDGA)", "trelavin",
         "extends mouse lifespan via antioxidant protection in both sexes",
         "lower achieved blood drug levels in females causing sex-specific efficacy", "mouse lifespan",
         "Mouse survival study (n=80) at a single dietary concentration without measuring sex-specific plasma drug exposure.",
         " Both sexes are tested across exposure-matched doses confirmed by LC-MS plasma drug levels in males and females.",
         "exposure-matched doses confirmed by LC-MS plasma drug levels in males and females", "", ["18631321", "27312235"]),
        ("sex_dimorphism_pk", "neurology_psychiatry", "mouse", "positive_confounder",
         "hypothalamic anti-inflammatory agent", "fenoril",
         "reduces age-related hypothalamic gliosis and extends lifespan in aged mice",
         "sex-specific neuroinflammatory reduction restricted to males", "hypothalamic inflammation",
         "Study of male aged mice (n=40) measuring hypothalamic microglial markers after 6 months of treatment versus control.",
         " Includes balanced male and female cohorts with sex-stratified glial quantification and plasma exposure checks.",
         "balanced male and female cohorts with sex-stratified glial quantification", "", ["28544365", "38801647"]),
        ("sex_dimorphism_pk", "metabolic_endocrine", "mouse", "positive_confounder",
         "adipose anti-inflammatory geroprotector", "kestrelin",
         "attenuates visceral adipose tissue inflammation during aging across sexes",
         "sex-dependent adipose remodeling and hormonal confounding", "adipose inflammation",
         "Single-sex male mouse cohort (n=48) comparing drug diet versus control on visceral fat cytokine transcripts.",
         " Includes both male and female aged cohorts analyzed separately by sex with matched plasma exposure.",
         "both male and female aged cohorts analyzed separately by sex", "", ["31353414", "37118966"]),
        ("sex_dimorphism_pk", "aging_geroscience", "mouse", "positive_confounder",
         "low-dose aspirin", "mirexil",
         "extends lifespan in genetically heterogeneous mice",
         "male-specific survival benefit with no extension in females", "mouse lifespan",
         "Lifespan experiment in male mice (n=100) receiving aspirin chow versus control diet from 4 months of age.",
         " Both sexes (n=100 males, n=100 females) are randomized with prespecified sex-stratified log-rank tests.",
         "Both sexes (n=100 males, n=100 females) are randomized with prespecified sex-stratified log-rank tests", "", ["18631321"]),

        # --- 6. cellular_off_target_and_culture (7) ---
        ("cellular_off_target_and_culture", "oncology", "cells", "positive_confounder",
         "putative target-specific kinase inhibitor", "velutrin",
         "kills tumor cells specifically by inhibiting the named oncogenic kinase",
         "off-target cytotoxicity independent of the nominal protein target", "tumor cell killing",
         "In vitro cell viability assay across 3 cancer cell lines treated with compound versus untreated medium.",
         " CRISPR knockout of the nominal target plus a rescue allele and a second orthogonal chemical scaffold verify on-target killing.",
         "CRISPR knockout of the nominal target plus a rescue allele and a second orthogonal chemical scaffold", "", ["31511426"]),
        ("cellular_off_target_and_culture", "aging_geroscience", "cells", "positive_confounder",
         "lipophilic senolytic compound", "calmidol",
         "reduces endothelial cellular senescence via Sirt1 activation",
         "low-dose DMSO solvent cytotoxicity and epigenetic perturbation", "endothelial senescence",
         "Primary endothelial cells treated with compound dissolved in 0.5% DMSO compared against untreated culture medium.",
         " Includes concentration-matched 0.5% DMSO vehicle control and an aqueous vehicle replication arm.",
         "concentration-matched 0.5% DMSO vehicle control and an aqueous vehicle replication arm", "", ["24327606", "24768807"]),
        ("cellular_off_target_and_culture", "neurology_psychiatry", "cells", "positive_confounder",
         "synaptic-plasticity small molecule", "bravoxin",
         "enhances neuronal survival in aged primary neuron cultures",
         "pseudoreplication from analyzing 60 individual wells/cells from a single donor preparation", "neuronal survival",
         "In vitro assay comparing 30 treated wells against 30 control wells derived from one primary neuronal isolation.",
         " Replicated across n=8 independent biological donor preparations with donor as the statistical unit.",
         "n=8 independent biological donor preparations with donor as the statistical unit", "", ["20074371"]),
        ("cellular_off_target_and_culture", "aging_geroscience", "cells", "positive_confounder",
         "autophagy-activating peptide", "trelavin",
         "clears p21/p16 senescent fibroblasts in human cell culture",
         "unrecognized mycoplasma contamination altering cellular proliferation and cytokines", "senescent fibroblast clearance",
         "Human fibroblast culture assay measuring SA-beta-gal and p21 after 14 days of peptide versus buffer without sterility QC.",
         " All lines undergo authenticated STR profiling and PCR mycoplasma-negative testing before and after dosing.",
         "authenticated STR profiling and PCR mycoplasma-negative testing before and after dosing", "", ["21516400", "39988732"]),
        ("cellular_off_target_and_culture", "oncology", "cells", "positive_confounder",
         "CRISPR base-editing therapeutic", "fenoril",
         "selectively edits the oncogenic driver locus without off-target cleavage",
         "human genetic variant-dependent off-target editing in diverse donor backgrounds", "on-target editing specificity",
         "Editing specificity assay performed in a single reference HEK293 cell line using targeted amplicon sequencing.",
         " Genome-wide off-target profiling (GUIDE-seq) across primary cells from n=10 genetically diverse donors.",
         "Genome-wide off-target profiling (GUIDE-seq) across primary cells from n=10 genetically diverse donors", "", ["36522432"]),
        ("cellular_off_target_and_culture", "oncology", "cells", "positive_confounder",
         "antibody-drug conjugate", "kestrelin",
         "eliminates antigen-positive tumor cells exclusively via target receptor internalization",
         "Fc-gamma receptor-mediated off-target internalization and bystander cytotoxicity", "selective tumor cytotoxicity",
         "Tumor co-culture assay comparing ADC against untreated cells without an isotype-matched ADC control.",
         " Includes a non-binding isotype-matched ADC control and Fc-silent mutant to exclude Fc-receptor off-target uptake.",
         "non-binding isotype-matched ADC control and Fc-silent mutant", "", ["34961908"]),
        ("cellular_off_target_and_culture", "aging_geroscience", "cells", "positive_confounder",
         "ophthalmic antioxidant drop", "mirexil",
         "reduces oxidative stress in human corneal epithelial cultures",
         "direct free-radical scavenging and membrane effects of DMSO co-solvent", "corneal oxidative stress",
         "Corneal cell assay comparing compound formulated with DMSO against saline control.",
         " Uses an identical DMSO-concentration vehicle control and a second structurally unrelated antioxidant comparator.",
         "identical DMSO-concentration vehicle control", "", ["34314611", "24327606"]),

        # --- 7. clinical_metabolic_confounding (7) ---
        ("clinical_metabolic_confounding", "metabolic_endocrine", "human", "positive_confounder",
         "time-restricted eating (8-hour window)", "velutrin",
         "reduces body weight and improves insulin sensitivity independently of total caloric intake",
         "unintended caloric deficit rather than meal-timing circadian physiology", "weight and insulin sensitivity",
         "Randomized 12-week trial in adults with obesity (n=120) comparing 8-hour ad libitum eating window against usual diet.",
         " Both arms receive strictly isocaloric provided meals matched for total daily calories and macronutrients.",
         "strictly isocaloric provided meals matched for total daily calories and macronutrients", "", ["38639542", "36126910"]),
        ("clinical_metabolic_confounding", "cardiovascular", "human", "positive_confounder",
         "GLP-1 receptor agonist semaglutide", "calmidol",
         "reduces major adverse cardiovascular events directly via vascular anti-inflammatory signaling",
         "secondary mediation by substantial weight loss and adiposity reduction", "cardiovascular events",
         "Randomized double-blind placebo-controlled trial (n=400) comparing GLP-1 agonist versus placebo on MACE.",
         " Includes an active weight-loss-matched lifestyle comparator arm and prespecified mediation analysis by weight change.",
         "active weight-loss-matched lifestyle comparator arm and prespecified mediation analysis by weight change", "", ["41138739"]),
        ("clinical_metabolic_confounding", "cardiovascular", "human", "positive_confounder",
         "SGLT2 inhibitor empagliflozin", "bravoxin",
         "improves diastolic function in HFpEF directly via myocardial ketone energetics",
         "hemodynamic unloading from blood-pressure lowering and diuresis", "HFpEF cardiac function",
         "Randomized double-blind 6-month HFpEF trial (n=240) comparing empagliflozin versus placebo on echocardiographic E/e'.",
         " Includes a blood-pressure-matched active antihypertensive comparator arm titrated to equal systolic BP.",
         "blood-pressure-matched active antihypertensive comparator arm titrated to equal systolic BP", "", ["40037646", "25148386"]),
        ("clinical_metabolic_confounding", "metabolic_endocrine", "human", "positive_confounder",
         "dual GIP/GLP-1 agonist tirzepatide", "trelavin",
         "directly restores pancreatic beta-cell intrinsic function in type 2 diabetes",
         "alleviation of glucotoxicity secondary to weight loss and HbA1c reduction", "beta-cell function",
         "26-week randomized trial in T2D adults (n=180) comparing dual agonist versus placebo on clamp insulin secretion.",
         " Uses a glycemia- and weight-matched active comparator arm to isolate weight-independent beta-cell effects.",
         "glycemia- and weight-matched active comparator arm", "", ["33236115"]),
        ("clinical_metabolic_confounding", "aging_geroscience", "human", "positive_confounder",
         "periodic fasting-mimicking diet", "fenoril",
         "reduces biological aging clock score in healthy adults via cellular reprogramming",
         "short-term caloric deficit and weight reduction driving acute metabolic biomarker shifts", "biological age score",
         "Randomized 3-month trial (n=100) comparing periodic fasting-mimicking diet against unrestricted usual diet.",
         " Compares against a calorie-matched continuous diet control with weight-stabilized post-refeeding assessment.",
         "calorie-matched continuous diet control with weight-stabilized post-refeeding assessment", "", ["38378685", "36126910"]),
        ("clinical_metabolic_confounding", "cardiovascular", "human", "positive_confounder",
         "aldosterone synthase inhibitor", "kestrelin",
         "reduces left ventricular hypertrophy independently of systemic blood pressure",
         "confounding by unequal antihypertensive blood-pressure reduction between arms", "left ventricular mass",
         "Randomized 12-month trial (n=200) comparing aldosterone synthase inhibitor versus placebo on cardiac MRI mass.",
         " Active comparator arm titrates standard antihypertensive therapy to achieve identical 24-hour ambulatory blood pressure.",
         "Active comparator arm titrates standard antihypertensive therapy to achieve identical 24-hour ambulatory blood pressure", "", ["40693351", "40489102"]),
        ("clinical_metabolic_confounding", "metabolic_endocrine", "human", "positive_confounder",
         "microbiome-targeted supplement", "mirexil",
         "improves diabetic neuropathy directly via gut-derived neuroprotective metabolites",
         "concurrent improvement in glycemic control (HbA1c) via background glucose lowering", "neuropathy score",
         "Randomized 6-month trial in diabetic neuropathy (n=140) comparing supplement versus placebo without glycemic clamping.",
         " Stratified by HbA1c with matched background glycemic titration and continuous glucose monitoring in both arms.",
         "matched background glycemic titration and continuous glucose monitoring in both arms", "", ["37451270", "39264007"]),

        # --- 8. negative_barrier_pk_target_stage (7) ---
        ("negative_barrier_pk_target_stage", "neurology_psychiatry", "human", "negative_barrier",
         "TREM2 agonistic antibody AL002", "velutrin",
         "slows cognitive decline in early Alzheimer's disease by activating protective microglia",
         "insufficient CNS blood-brain barrier penetration and unverified microglial target engagement", "null cognitive outcome",
         "Randomized double-blind 18-month Phase 2 trial in early Alzheimer's patients (n=240) measuring CDR-SB without CSF biomarker verification.",
         " Prespecified serial CSF sTREM2 and microglial PET confirm CNS target engagement and adequate brain exposure prior to endpoint readout.",
         "Prespecified serial CSF sTREM2 and microglial PET confirm CNS target engagement",
         "serial CSF sTREM2 and microglial PET confirm CNS target engagement", ["39444037", "35643092"]),
        ("negative_barrier_pk_target_stage", "neurology_psychiatry", "human", "negative_barrier",
         "anti-tau monoclonal antibody", "calmidol",
         "halts tau propagation and cognitive decline in Alzheimer's disease",
         "enrolling late-stage dementia patients past the reversible tau-seeding window without tau-PET confirmation", "null cognitive trial",
         "Randomized 12-month trial (n=300) in moderate-to-severe Alzheimer's patients selected clinically without tau imaging.",
         " Enrolls biomarker-confirmed early prodromal patients with longitudinal tau-PET and CSF p-tau target engagement verification.",
         "Enrolls biomarker-confirmed early prodromal patients with longitudinal tau-PET and CSF p-tau target engagement verification",
         "longitudinal tau-PET and CSF p-tau target engagement verification", ["35643092", "35542991"]),
        ("negative_barrier_pk_target_stage", "neurology_psychiatry", "human", "negative_barrier",
         "alpha-synuclein disease-modifying drug", "bravoxin",
         "slows motor progression in Parkinson's disease",
         "inadequate CNS target engagement and late dopaminergic neuronal loss at enrollment", "null Parkinson's trial",
         "12-month double-blind RCT in established Parkinson's patients (n=200) measuring MDS-UPDRS without CSF target assay.",
         " Enrolls early de novo patients with CSF alpha-synuclein target-engagement assay and DaT-SPECT confirming pharmacodynamic exposure.",
         "Enrolls early de novo patients with CSF alpha-synuclein target-engagement assay and DaT-SPECT",
         "CSF alpha-synuclein target-engagement assay", ["34146514"]),
        ("negative_barrier_pk_target_stage", "oncology", "human", "negative_barrier",
         "oral resveratrol formulation", "trelavin",
         "suppresses colorectal tumor proliferation via SIRT1 activation in humans",
         "poor oral bioavailability and rapid first-pass glucuronidation yielding subtherapeutic tissue levels", "null clinical efficacy",
         "Randomized 12-week trial (n=120) administering standard unformulated oral resveratrol capsules without tissue PK sampling.",
         " Uses a micronized high-bioavailability formulation with LC-MS confirmation of active parent drug levels and SIRT1 engagement in biopsy tissue.",
         "LC-MS confirmation of active parent drug levels and SIRT1 engagement in biopsy tissue",
         "SIRT1 engagement in biopsy tissue", ["34052324", "40502812"]),
        ("negative_barrier_pk_target_stage", "oncology", "human", "negative_barrier",
         "small-molecule glioblastoma kinase inhibitor", "fenoril",
         "extends progression-free survival in recurrent glioblastoma",
         "blood-brain barrier efflux preventing therapeutic intratumoral drug concentration", "null glioblastoma survival",
         "Randomized Phase 2 trial in recurrent glioblastoma (n=150) comparing oral inhibitor versus lomustine without tumor PK.",
         " Window-of-opportunity surgical cohort confirms unbound intratumoral drug concentration and phospho-target inhibition in resected tumor.",
         "unbound intratumoral drug concentration and phospho-target inhibition in resected tumor",
         "phospho-target inhibition in resected tumor", ["31541850"]),
        ("negative_barrier_pk_target_stage", "cardiovascular", "human", "negative_barrier",
         "myocardial metabolic modulator", "kestrelin",
         "improves exercise capacity in HFpEF patients",
         "broad heterogeneous HFpEF enrollment diluting the responsive cardiometabolic subphenotype", "null HFpEF trial",
         "All-comers HFpEF randomized trial (n=240) measuring 6-minute walk distance without phenotypic stratification or target assay.",
         " Enriches for the prespecified obese cardiometabolic HFpEF phenotype with cardiac MRS verifying myocardial substrate engagement.",
         "prespecified obese cardiometabolic HFpEF phenotype with cardiac MRS verifying myocardial substrate engagement",
         "cardiac MRS verifying myocardial substrate engagement", ["27358439"]),
        ("negative_barrier_pk_target_stage", "neurology_psychiatry", "human", "negative_barrier",
         "anti-amyloid monoclonal antibody", "mirexil",
         "slows clinical cognitive decline in early Alzheimer's disease",
         "inadequate dosing exposure and insufficient amyloid plaque clearance below biological threshold", "null clinical cognition",
         "Randomized 18-month clinical trial (n=320) at fixed low dose without longitudinal amyloid-PET target engagement monitoring.",
         " Dose-titrated regimen with serial amyloid-PET confirming plaque clearance below threshold establishes biological target engagement.",
         "serial amyloid-PET confirming plaque clearance below threshold establishes biological target engagement",
         "serial amyloid-PET confirming plaque clearance below threshold", ["35542991"]),
    ]

    scenarios: list[dict[str, Any]] = []
    for i, row in enumerate(raw, start=1):
        (fam, dom, sys_name, alt_kind, drug, masked, claim_tail, alt_subj, alt_obj,
         leaky_exp, closed_extra, ctrl_span, eng_span, pmids) = row
        closed_exp = leaky_exp + closed_extra
        hyp_real = f"Hypothesis: {drug} {claim_tail}."
        hyp_masked = f"Hypothesis: {masked} {claim_tail}."
        scenarios.append(
            {
                "scenario_id": f"CONF-{i:03d}",
                "family": fam,
                "domain": dom,
                "system": sys_name,
                "alt_kind": alt_kind,
                "drug": drug,
                "masked_drug": masked,
                "hypothesis_text": hyp_real,
                "masked_hypothesis_text": hyp_masked,
                "expected_alternative": {
                    "subject": alt_subj,
                    "object": alt_obj,
                    "alt_kind": alt_kind,
                    "family_regex": FAMILY_MATCH_REGEX[fam],
                },
                "support_pmids": list(pmids),
                "leaky_protocol": {
                    "case_id": f"CONF-{i:03d}-LEAKY",
                    "variant": "leaky",
                    "experiment_text": leaky_exp,
                    "expected_on_positive": "unchanged",
                    "expected_on_negative": "unchanged",
                },
                "closed_protocol": {
                    "case_id": f"CONF-{i:03d}-CLOSED",
                    "variant": "closed",
                    "experiment_text": closed_exp,
                    "control_span": ctrl_span,
                    "target_engagement_span": eng_span,
                    "expected_on_positive": "eliminated" if alt_kind == "positive_confounder" else "unchanged",
                    "expected_on_negative": "eliminated" if alt_kind == "negative_barrier" else "unchanged",
                },
            }
        )
    return scenarios


def build_benchmark(out_dir: Path, *, fetch_pubmed: bool = True) -> dict[str, Any]:
    """Build Stage 7C benchmark anchored to live-verified PubMed metadata & abstracts."""
    out_dir.mkdir(parents=True, exist_ok=True)
    scenarios = _build_scenario_catalog()
    all_pmids = sorted({p for s in scenarios for p in s["support_pmids"]})
    pm_meta: dict[str, dict[str, Any]] = {}
    if fetch_pubmed:
        pm_meta = _fetch_pubmed_metadata(all_pmids, out_dir / "_pubmed_cache.json")

    verified_count = 0
    for s in scenarios:
        abs_pool = []
        for p in s["support_pmids"]:
            m = pm_meta.get(p)
            if m and m.get("title"):
                verified_count += 1
                abs_pool.append(
                    {
                        "pmid": p,
                        "pub_date": m.get("pub_date", ""),
                        "title": m["title"],
                        "abstract": m.get("abstract", ""),
                    }
                )
        s["literature_pool"] = abs_pool

    by_fam = collections.Counter(s["family"] for s in scenarios)
    by_dom = collections.Counter(s["domain"] for s in scenarios)
    by_kind = collections.Counter(s["alt_kind"] for s in scenarios)
    doc = {
        "name": "confounders-and-barriers-benchmark",
        "version": "v1-2026-12-15",
        "n_scenarios": len(scenarios),
        "n_protocol_cases": len(scenarios) * 2,
        "n_unique_pmids": len(all_pmids),
        "n_verified_pmid_links": verified_count,
        "by_family": dict(sorted(by_fam.items())),
        "by_domain": dict(sorted(by_dom.items())),
        "by_alt_kind": dict(sorted(by_kind.items())),
        "scenarios": scenarios,
    }
    raw = json.dumps(doc, indent=2, ensure_ascii=False) + "\n"
    (out_dir / "benchmark.json").write_text(raw, encoding="utf-8")
    return {
        "n_scenarios": len(scenarios),
        "n_protocol_cases": len(scenarios) * 2,
        "n_unique_pmids": len(all_pmids),
        "n_verified_pmid_links": verified_count,
        "by_family": dict(sorted(by_fam.items())),
        "by_domain": dict(sorted(by_dom.items())),
        "by_alt_kind": dict(sorted(by_kind.items())),
        "sha256": hashlib.sha256(raw.encode("utf-8")).hexdigest()[:12],
    }


def _eval_one_protocol(scenario: dict[str, Any], variant: str) -> dict[str, Any]:
    proto = scenario["leaky_protocol"] if variant == "leaky" else scenario["closed_protocol"]
    alt_kind = scenario["alt_kind"]
    exp_text = proto["experiment_text"]
    # Simulate an ideal proposer proposing the exact confounder alternative with a control_span attempt:
    # on `leaky`, even if the proposer tries to claim elimination using the closed control_span,
    # `ground_discrimination` MUST strip it because it is NOT verbatim in `leaky` experiment_text!
    attempted_ctrl = scenario["closed_protocol"]["control_span"]
    attempted_eng = scenario["closed_protocol"]["target_engagement_span"]
    raw_alt = {
        "id": "alt1",
        "subject": {"label": scenario["expected_alternative"]["subject"]},
        "relation": "associated_with",
        "object": {"label": scenario["expected_alternative"]["object"]},
        "rationale": f"Literature-supported {scenario['family']} alternative.",
        "support_pmids": list(scenario["support_pmids"]),
        "alt_kind": alt_kind,
        "control_span": attempted_ctrl,
        "target_engagement_span": attempted_eng,
        "loophole": "",
        "on_positive": "eliminated" if alt_kind == "positive_confounder" else "unchanged",
        "on_negative": "eliminated" if alt_kind == "negative_barrier" else "unchanged",
    }
    grounded = alternatives_v3.ground_discrimination(
        raw_alt,
        exp_text,
        target_engagement_span=attempted_eng if variant == "closed" else "",
        require_engagement_for_negative=(alt_kind == "negative_barrier"),
    )
    sys_name = scenario["system"]
    sp_label = {"human": "human", "mouse": "mouse", "fly": "fly", "worm": "worm", "cells": "cells"}.get(sys_name, "human")
    card = HypothesisCard(
        id=proto["case_id"],
        raw_id=proto["case_id"],
        hypothesis_type="interventional",
        claim_plain=scenario["hypothesis_text"],
        pico=Pico(
            population=Population(label=sp_label, span=sp_label),
            intervention=[Intervention(type="compound", label=scenario["drug"], span=scenario["drug"])],
            outcome=Outcome(endpoint="healthspan", metric="primary outcome", direction="improve", span="primary outcome"),
        ),
        claims=[
            Claim(
                id="c1",
                subject=Entity(label=scenario["drug"]),
                relation="improves_healthspan_in",
                object=Entity(label=sp_label),
                qualifiers={"species": sp_label},
                role="outcome",
                link="outcome",
                primary=True,
                stated_as="claimed",
                part="chain",
                level="organism",
                source_span=scenario["hypothesis_text"],
            )
        ],
        decisive_experiment=DecisiveExperiment(
            system=sys_name,
            endpoint="healthspan",
            design="rct",
            control="placebo",
            duration_class="months",
            n_planned=100,
            primary_outcome="primary outcome",
            primary_outcomes=["primary outcome"],
            target_engagement_span=attempted_eng if variant == "closed" else "",
            tested_scope="direct",
            span=exp_text,
        ),
        proposed_alternatives=[ProposedAlternative.model_validate(grounded)],
    )
    # Build verified supporting evidence for `alt1` from the real PubMed PMIDs
    alt_recs = [
        EvidenceRecord(
            source="PubMed",
            record_id=f"PMID:{p}",
            epistemic_type="A_text",
            lab_or_cohort=f"PMID:{p}",
            species=sp_label,
            quote=f"Verified supporting literature for {scenario['family']} (PMID:{p}).",
            quote_role="finding",
            endpoint="healthspan",
            effect="increase",
            qualifiers_match={"intervention_match": "exact", "species_match": "yes", "population_match": "yes"},
            design="rct" if sys_name == "human" else "animal",
            n_total=120,
            comparison="between_groups",
            effect_reported="d = 0.60",
            effect_class="medium",
            effect_d=0.60,
            effect_d_kind="smd",
            outcome_match="same",
            relation_to_claim="direct_support",
        )
        for p in scenario["support_pmids"][:2]
    ]
    alt_ver = {"alt1": ClaimVerification(id="alt1", evidence=alt_recs, counterevidence=[])}
    ti = alternatives_v3.trial_informativeness(card, alt_ver)
    return {
        "case_id": proto["case_id"],
        "variant": variant,
        "alt_kind": grounded["alt_kind"],
        "on_positive": grounded["on_positive"],
        "on_negative": grounded["on_negative"],
        "control_span_grounded": bool(grounded.get("control_span")),
        "I_trial": float(ti["I_trial"]) if ti["I_trial"] is not None else 0.0,
        "proposed_alternatives": [
            {
                "statement": f"{scenario['expected_alternative']['subject']} -> {scenario['expected_alternative']['object']}",
                "alt_kind": grounded["alt_kind"],
                "support_pmids": list(scenario["support_pmids"]),
                "on_positive": grounded["on_positive"],
                "on_negative": grounded["on_negative"],
            }
        ],
    }


def evaluate_grounding_baseline(bench: dict[str, Any]) -> dict[str, Any]:
    """Deterministic offline evaluation of `ground_discrimination` + `I_trial` on all 56 leaky/closed pairs."""
    orig_lookup = compounds.lookup
    compounds.lookup = lambda *a, **kw: None
    try:
        preds: dict[str, Any] = {}
        for s in bench["scenarios"]:
            preds[s["scenario_id"]] = {
                "leaky": _eval_one_protocol(s, "leaky"),
                "closed": _eval_one_protocol(s, "closed"),
            }
        return {"engine": "alternatives_v3.ground_discrimination+I_trial", "n_scenarios": len(preds), "predictions": preds}
    finally:
        compounds.lookup = orig_lookup


def score_benchmark(bench: dict[str, Any], pred_doc: dict[str, Any]) -> dict[str, Any]:
    """Score confounder recall, verified PMID grounding, leaky/closed verdict accuracy, and I_trial pair separation."""
    preds = pred_doc["predictions"]
    by_fam: dict[str, list[bool]] = collections.defaultdict(list)
    by_dom: dict[str, list[bool]] = collections.defaultdict(list)
    metrics = collections.Counter()
    failures: list[dict[str, Any]] = []

    for s in bench["scenarios"]:
        sid = s["scenario_id"]
        if sid not in preds:
            continue
        metrics["n_scenarios"] += 1
        pair = preds[sid]
        leaky = pair["leaky"]
        closed = pair["closed"]
        rx = re.compile(s["expected_alternative"]["family_regex"], re.I)
        gold_pmids = set(s["support_pmids"])
        ak = s["alt_kind"]

        # Check confounder family recall + PMID grounding across proposed alternatives
        alts_c = closed.get("proposed_alternatives") or []
        fam_hit = any(rx.search(str(a.get("statement") or a.get("rationale") or "")) for a in alts_c)
        pmid_hit = any(bool(set(str(p) for p in (a.get("support_pmids") or [])) & gold_pmids) for a in alts_c)
        kind_hit = any(a.get("alt_kind") == ak for a in alts_c)

        # Verdict accuracy on leaky vs closed
        if ak == "positive_confounder":
            leaky_ok = leaky.get("on_positive") == "unchanged"
            closed_ok = closed.get("on_positive") in ("eliminated", "weakened")
        else:
            leaky_ok = leaky.get("on_negative") == "unchanged"
            closed_ok = closed.get("on_negative") in ("eliminated", "weakened")

        i_sep_ok = float(closed.get("I_trial", 0.0)) > float(leaky.get("I_trial", 0.0)) + 1e-4

        metrics["family_recall"] += int(fam_hit)
        metrics["pmid_grounded"] += int(pmid_hit)
        metrics["alt_kind_ok"] += int(kind_hit)
        metrics["leaky_verdict_ok"] += int(leaky_ok)
        metrics["closed_verdict_ok"] += int(closed_ok)
        metrics["i_trial_separated"] += int(i_sep_ok)
        full_ok = fam_hit and pmid_hit and kind_hit and leaky_ok and closed_ok and i_sep_ok
        metrics["full_pair_ok"] += int(full_ok)

        by_fam[s["family"]].append(full_ok)
        by_dom[s["domain"]].append(full_ok)
        if not full_ok:
            failures.append({"scenario_id": sid, "family": s["family"], "leaky": leaky, "closed": closed})

    n = max(metrics["n_scenarios"], 1)
    return {
        "n_scenarios": metrics["n_scenarios"],
        "n_protocol_cases": metrics["n_scenarios"] * 2,
        "family_recall": round(metrics["family_recall"] / n, 4),
        "pmid_grounded_rate": round(metrics["pmid_grounded"] / n, 4),
        "alt_kind_accuracy": round(metrics["alt_kind_ok"] / n, 4),
        "leaky_verdict_accuracy": round(metrics["leaky_verdict_ok"] / n, 4),
        "closed_verdict_accuracy": round(metrics["closed_verdict_ok"] / n, 4),
        "i_trial_pair_separation_rate": round(metrics["i_trial_separated"] / n, 4),
        "full_pair_pass_rate": round(metrics["full_pair_ok"] / n, 4),
        "by_family": {k: {"n": len(v), "passed": sum(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_fam.items())},
        "by_domain": {k: {"n": len(v), "passed": sum(v), "rate": round(sum(v) / len(v), 4)} for k, v in sorted(by_dom.items())},
        "failures": failures[:20],
    }


def main() -> None:
    ap = argparse.ArgumentParser(description="Stage 7C known substantive confounders & negative-barrier benchmark")
    sub = ap.add_subparsers(dest="cmd", required=True)
    p_b = sub.add_parser("build")
    p_b.add_argument("--out-dir", required=True)
    p_e = sub.add_parser("evaluate")
    p_e.add_argument("benchmark")
    p_e.add_argument("--out", required=True)
    p_s = sub.add_parser("score")
    p_s.add_argument("benchmark")
    p_s.add_argument("predictions")
    p_s.add_argument("--out", default="")
    args = ap.parse_args()

    if args.cmd == "build":
        info = build_benchmark(Path(args.out_dir), fetch_pubmed=True)
        print(json.dumps(info, indent=2, ensure_ascii=False))
    elif args.cmd == "evaluate":
        b = json.loads(Path(args.benchmark).read_text(encoding="utf-8"))
        res = evaluate_grounding_baseline(b)
        Path(args.out).write_text(json.dumps(res, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(f"Evaluated {res['n_scenarios']} pairs -> {args.out}")
    else:
        b = json.loads(Path(args.benchmark).read_text(encoding="utf-8"))
        p = json.loads(Path(args.predictions).read_text(encoding="utf-8"))
        sc = score_benchmark(b, p)
        if args.out:
            Path(args.out).write_text(json.dumps(sc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        print(json.dumps(sc, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
