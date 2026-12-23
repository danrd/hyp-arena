# Method v6.0 manual

This is the consolidated reference for **Method v6.0** (built on the v5 adequacy-axis architecture, frozen spec [`specs/scoring/v60-method-revision-2026-12-17.yaml`](../../specs/scoring/v60-method-revision-2026-12-17.yaml)), with legacy v3/v4 constants and worked examples preserved where needed for regression checks in [`tests/scoring/test_manual.py`](../../tests/scoring/test_manual.py). Each stage has its own detailed manual in
[`docs/method/`](./) ([the card](card.md), [the search](search.md), [the reading](reading.md), [from a record to the evidence balance](evidence.md), [novelty](novelty.md), [indicators and ranking](ranking.md), [experiment and alternatives](alternatives.md), [improvements and versions](versions.md), [judge v4.1 instructions](judge-instructions-v4.1.md)); this manual is their compressed aggregate. How the rules
came to be what they are is in the [change log](changelog.md) and [method evolution spec (v5→v6)](../spec/method-evolution.md) (previous release notes: [v4.4](../../archive/docs/method/changelog-v4.4.md), [v4.3](../../archive/docs/method/changelog-v4.3.md), [v4.2](../../archive/docs/method/changelog-v4.2.md), [v4.1](../../archive/docs/method/changelog-v4.1.md), [v4.0](../../archive/docs/method/changelog-v4.0.md), [v3.13](../../archive/docs/method/changelog-v3.13.md)).

Where the code is: working configuration [`configs/runs/v5-flash.yaml`](../../configs/runs/v5-flash.yaml) (`method: v5`, `method_version: "v6.0"`), scorer [`hyparena/scoring/rules_v5.py`](../../hyparena/scoring/rules_v5.py) (with legacy v4 in [`hyparena/scoring/rules_v4.py`](../../hyparena/scoring/rules_v4.py)), strict biomedical normalization [`hyparena/normalization/`](../../hyparena/normalization/) ([contract](../spec/normalization.md)), novelty [`hyparena/novelty/novelty_v52.py`](../../hyparena/novelty/novelty_v52.py) + [`hyparena/novelty/bibliometric.py`](../../hyparena/novelty/bibliometric.py) (with legacy [`hyparena/novelty/novelty_v34.py`](../../hyparena/novelty/novelty_v34.py)), ranking [`hyparena/scoring/aspid_v3.py`](../../hyparena/scoring/aspid_v3.py) with the active profiles in [`configs/profiles/profiles_v5.yaml`](../../configs/profiles/profiles_v5.yaml) (and legacy v3/v4 profiles in [`configs/profiles/profiles_v3.yaml`](../../configs/profiles/profiles_v3.yaml)). The constants (section 14), the worked example
(section 13) and the names table (section 10a) are checked against the code by [`tests/scoring/test_manual.py`](../../tests/scoring/test_manual.py):
when the code changes, the test fails until this manual is updated.

**Letters and terms used throughout.**

| Letter or term | Meaning |
|---|---|
| T | the cut-off date: only papers public on or before T count |
| card | the hypothesis split into checkable parts (section 3, [card manual](card.md)) |
| link | the place of a claim on the way from the intervention to the outcome: delivery, engagement, pathway, effect, outcome |
| record | one finding of one paper on one claim, with a verbatim quote (section 4) |
| w | the weight of a record (section 5) |
| F, A | the folded weights of the records for and against a link (section 5) |
| S | the strength of a link, from 0 (refuted) to 1 (supported), 0.5 when there is no data (section 6) |
| evidence balance | how strongly the literature before T supports the chain, from −1 to +1 (section 7) |
| coverage | how many places of the chain have any data (section 7) |
| N | novelty: how far the scientific claim is from the closest pre-T interventional precedent (section 7) |
| I | informativeness of the stated experiment: smoothed deduplicated discrimination over supported competing explanations (`I_trial`), 0 to 1 (section 7) |
| adequacy | 5-level ordinal experimental adequacy to the stated claim: `flawed < indirect_animal < indirect_human_proxy < direct_partial < direct_rigorous` (section 7) |
| hype_momentum | 3-pillar pre-cutoff attention momentum (science + NIH RePORTER grants + community/Wikimedia), −1.5 to +1.5 (section 8) |
| a | the support of a competing explanation (alternative), from its records (section 7) |
| d | what the stated experiment does to an alternative: cuts it off 1, weakens it 0.5, does not tell apart 0 (section 7) |
| W | scope of the mechanism: local, organ or system, hallmark of ageing (section 7) |
| ASPID | the ranking method: weights drawn at random under a profile's order of importance (section 8) |
| profile | an order of importance of the indicators: Evidence, Funding, Frontier (section 8) |
| GRADE | the accepted scheme for rating the certainty of evidence; the record weight follows its domains |
| κ (kappa) | Cohen's kappa, agreement of two raters beyond chance: 0 chance, 1 full; about 0.4 moderate, above 0.6 good |
| AUC | the probability that a positive trial scores above a null one; 0.5 is chance |

## 0. Using this manual as context

Attach this manual to a hypothesis (and, if available, the literature found for it) and ask for a report in the template of
section 10. Rules for a model writing such a report:

- Score only what the literature you were given says; every record needs a PMID and a verbatim quote. A record you cannot
  quote does not exist.
- Use the scales and formulas of sections 5-7 exactly; show the arithmetic for each link's strength S, the evidence balance
  and the informativeness I, and the record that sets the novelty level.
- Do not predict the outcome of the trial; the evidence balance is the state of the literature before T, not a forecast.
- **The hypothesis is the object, the experiment is its test**: score the experiment as it is stated and never invent one,
  nor links the text does not state; proposals for a better experiment belong only to the improvement list and to versions,
  which are labelled as such.
- When you evolve or improve a hypothesis, keep the rules of section 11 ("Rules every improved version keeps"): no record
  copied, edited, moved or dropped by hand, supported links kept, novelty by absence counted on the link's own subject and
  object.
- When in doubt between two levels, take the lower one and say why. For novelty, take the level nearer the known: a paper you
  were not given may exist, and missing data are never novelty.
- Use the names and the help section of section 10a: no code shown alone, no new names for existing terms.
- **Methodological threats are not alternatives to propose or search**: list the threats of the experiment's system and judge them by the rules of section 7 (in humans from the stated design; elsewhere "does not tell apart" with what would rule each out).
- **What the experiment does to an alternative (d) comes only from the registry text as it stood at T** (section 7): never
  from the trial's own publications or anything published after T, and never from a design label alone ("randomised",
  "placebo-controlled", "factorial"): name the arm and the result that would rule the alternative out, or give at most
  "weakened".
- **Numbers only code computes** are written "не вычислено" unless you ran the count yourself and show the query, the date
  and the number: rising attention in the literature, every PubMed count (novelty by absence, rule 6 of section 11, and the
  level "new mechanism of a known effect"), literature density. Feasibility is computed by the formula of section 8, not
  estimated.
- **A version is scored on its own links**: every indicator of a version (balance, coverage, support share, I, scope W,
  novelty N) is recomputed from the version's chain; nothing is copied from the parent.
- **Use the short ids you are given** (section 10, the hypothesis database); do not number hypotheses yourself.
- **Do not report your own resources** (calls, tokens, cost, time): a model cannot count them. Write "не вычислено"; the
  code counts them from its log, and work done outside the code is estimated from the size of its texts (section 15).
- A report written this way is an approximation. The authoritative report is the one the code builds
  (`python -m hyparena.reports.analyze RUN.json`), from the same rules and the records the reader extracted.

### Recording the publications used in an evaluation

For each claim or alternative, record the finding and the supporting passage used in the evaluation. The current Method v6.0
reader (`verify_claim/v24`; legacy v4 used `v23`) scores the abstracts supplied for the run, subject to cutoff T, extracting the paper's actual comparison, system and outcome before classifying `relation_to_claim` and verifying entity/context identity via [`hyparena/normalization/`](../../hyparena/normalization/). Label any separate full-text analysis and identify
the material actually read.

Deliver the report with one `dossier.json` for the run. In its `sources` array, include the publications used for evidence,
prior work or feasibility. Record the available PMID, DOI or stable URL and the material read in `source.accessed_material`.
Include the observations needed for the evaluation. Reuse the same `source_id` wherever a study informs more than one
claim or hypothesis. Studies from the same paper can have separate entries with the same publication identifier.
See the [dossier instructions and JSON template](../../archive/docs/method/dossier-instructions-draft.md).

After the run, the project team uses the dossier to update the cumulative publication list. Match papers by PMID, then DOI,
then stable publication URL. Add each new paper once and retain the dossier references for papers already listed.

## 1. What is evaluated

A hypothesis is valued for its **mechanism**: a chain of links from the intervention to the outcome. A hypothesis is
promising when the key links are not refuted by current data and the mechanism, if true, would change the question a lot.

The method computes **axes** (what can be checked against the literature) and then ranks hypotheses by **ASPID** under
several **profiles** (whose order of importance says what matters to whoever ranks):

| Axis | Question | Range |
|---|---|---|
| evidence balance | How strongly does the literature before T support the chain's links (for minus against), over the links that have data? | −1 … +1 |
| coverage | How many links of the chain have any data at all? | k of n links |
| novelty N | How far is the scientific claim from the closest pre-T interventional precedent? | 0 … 1 (6 disjoint `total_gap` bands; legacy ordinal ladder retained for v3/v4) |
| informativeness I | Which supported competing explanations does the stated experiment cleanly cut off (`I_trial`)? | 0-1 |
| adequacy | Does the stated experiment test the claim directly and rigorously (system fit, precision, blinding/randomization/specificity, threats)? | `flawed` < `indirect_animal` < `indirect_human_proxy` < `direct_partial` < `direct_rigorous` |
| scope W | How far does the supported mechanism reach: one condition, an organ or system, a hallmark of ageing? | local, organ, hallmark |
| feasibility | Can the stated experiment be run (`feasibility_v5`: system tier, duration, modality, arms, readiness)? | 0-1 |

**ASPID** (section 8) is the aggregation: each profile orders the indicators by importance, weights are drawn at random
under that order, and a hypothesis gets an expected value and the probability of being in the top. A chain refuted by
strong data is filtered by the gate (section 6) and not ranked.

Only the evidence balance is meant to track trial outcomes; informativeness I, scope W and feasibility describe what a
result would teach and what it costs, whatever the result; novelty N says how far the question is from what was already
asked. Validation status is in section 12.

## 2. Inputs

- The hypothesis text as written (a registry entry, a grant proposal, a pitch).
- The date T: only papers public on or before T count (the evaluation is "as of T").
- For a registry trial, the registry fields written into the text as "Name: value" lines: title, conditions, interventions,
  summary, description, design (allocation, model, masking and who is masked, purpose), arms with their type and
  description, the planned enrollment (only while the registry gives it as planned: an actual count is written after
  recruitment and would carry information from after T), primary outcomes. The text builder is
  [`../../scripts/whole_system/benchmark_run.py`](../../scripts/whole_system/benchmark_run.py) (`build_texts`); the lines and what each becomes in the card are
  listed in the [card manual](card.md#4-как-поля-реестра-попадают-в-карточку).

## 3. The card

A model (the normaliser) turns the text into a **card**: the hypothesis split into parts that can be checked one by one.
The card holds only what the text says; everything found later (papers, weights, alternatives, scores) is kept apart.
The detailed rules, every field with its origin and what reads it, and a worked example are in the
[card manual](card.md). Template `normalize_card/v20` (config `normalize_version: v20`, adding structured `blinding`, `randomization`, and `specificity_control` for the Method v5/v6 adequacy axis and 3-state threat checklist; legacy v4 runs used `v19`, legacy v3 `v17`). Downstream entity, disease, intervention, endpoint, and context comparisons run through the strict frozen-vocabulary normalization layer [`hyparena/normalization/`](../../hyparena/normalization/) ([specification](../spec/normalization.md)). In short:

- **Explicit chain roles (`v4.0`):** every claim carries `chain_roles` from `{background, mechanism, novel_contribution, outcome}` (plus `is_implicit` when an essential bridge is left unstated and optional `mechanism_facets` naming canonical class, target, physical action or load). Pure `background` claims are folded into one `background_gate`: a strongly refuted foundation filters the hypothesis (`refuted_background`), while adding or splitting background claims never adds positive balance slots (`M2` invariance). Non-background `novel_contribution` claims automatically occupy required balance slots (`required_for_balance = true`), with empty slots labelled `searched_empty` or `unchecked` (never a free `1.0`).
- **Decisive contrast and adequacy fields (`v4.0`):** `decisive_experiment` extracts a verbatim `decisive_contrast_span` (never from `Prediction:` prose; deterministically backed up by `extract_decisive_contrast_v19`), `experimental_unit`, `n_per_contrast`, `precision_basis`, `precision_status` (`stated_for_contrast | general_principle_only | missing`), `target_engagement_span`, and `tested_scope` (`direct | prerequisite | unclear`).

- **Core (the hypothesis itself):** population; interventions; background (what every group receives alike, which is not
  the intervention); the hypothesis's outcome and direction; the expected effect when the text names one; and the
  **claims**. A claim is one checkable statement "subject — relation — object" (relation from a closed list), with the
  qualifiers the text states, the verbatim phrase it comes from, its **link**, whether it is the **main outcome**, and how
  the text states it (**claimed** as its own hypothesis, **known**, or an **analogy** from another species or a related
  intervention). Every core field carries the shortest verbatim phrase of the text that states it, checked by code; a field
  without one is shown as "from the text, not anchored".
- **Link types:** a claim of the chain is the **outcome** (what the hypothesis promises to change; defined by its role in the
  text, not by its level) or a **mechanism step** (`step`: anything on the way from the main factor to the outcome — the
  intervention carried out and reaching its site, its action on a named molecule, a process inside cells, a state of a
  tissue or organ). The level of a step (molecule, cell, tissue, organ) is kept as a reference field. At most 4 steps. A
  claim whose subject is not the main factor nor an earlier step is a **premise** about the problem (a state of the
  population or a mechanism of the problem): it has no link, is not searched and does not score. The chain follows the
  adverse outcome pathway idea (initiating event, key events, adverse outcome, weight of evidence per relationship;
  [Ankley et al., Environ Toxicol Chem 2010](https://pubmed.ncbi.nlm.nih.gov/20821501/)); cards made before normaliser v16
  keep the finer step types (delivery, engagement, pathway, effect), which count as steps. An engagement of one approved
  drug with its target is recognised by code (section 6). If the text argues a mechanism, the chain is written; a missing
  step is a flag ("build mechanism"), not an error.
- **Main outcome:** one claim with link outcome: the trial's primary outcome, else the first named. Other outcomes are
  parallel: they stand beside the main one and do not continue the chain.
- **A value link has a direction:** "changes a value" is used only when the text gives no direction anywhere; otherwise the
  link says which way ("promotes", "suppresses", "improves healthspan" with the measure).
- **The stated experiment (not the core):** comparator (one vocabulary: placebo, sham, active, usual care, no intervention,
  unknown) and the experiment's control derived from it by code; design and system; planned n; duration and its class by
  code (under 90 days weeks, under 2 years months, under 10 years years, else decades); primary outcomes (several are equal,
  section 7); the registry design fields parsed by code from the Design, Arms and Planned enrollment lines.
- **Reference fields (do not score the idea itself):** level of each claim (molecule, cell, tissue, organ, organism);
  hallmark of ageing on engagement, pathway and effect links when the link concerns one (it feeds scope W); references the
  text names (PMID, DOI) by code; AI role (none / AI analyses the data / AI in the experiment loop / AI is the intervention,
  with a verbatim phrase; without one the code sets "none"; an indicator of the funding profile only); hypothesis type and
  one-sentence gist; what the author declares (alternatives, novelty, decision criteria, risks); the card's stability.
- **One parse by default** (config `normalize_runs: 1`); with `normalize_runs: 2` the text is parsed twice, independently, and the card is the union: a claim of either parse counts
  if its phrase is verbatim; claims are matched by subject, relation and object (and the measure, where the object is the
  organism); the first parse keeps its ids and its main outcome; a field unknown in the first parse is taken from the
  second; a conflict keeps the first and is recorded; near-duplicates the union adds are removed. The share of claims the
  two parses share is kept as the card's **stability**.
- **What the normaliser is given:** the text only, the closed lists of relations and hallmarks, the rules for every field,
  two worked examples of other hypotheses and an empty JSON skeleton. Not the date T, not the literature, not other
  hypotheses. The code checks the schema and the verbatim phrases and sends problems back for up to three rounds (a claim
  without a verbatim phrase is dropped).
- **Alternatives (added after the search, not part of the card)** are of two kinds. **Methodological threats** (artefacts of
  how the experiment is run: practice on the test, regression to the mean, the assessor's or the participant's knowledge of
  the arm, unequal attention, selection and attrition, co-interventions, multiplicity) are a fixed checklist per system of
  the stated experiment, judged from the design without a literature search, as risk-of-bias tools do (section 7).
  **Substantive alternatives** (another cause in the world: another part of the intervention, a shared route, natural
  course, another biological route) are proposed by a second model call from up to 25 abstracts found for the hypothesis
  (prompt `propose_alternatives/v4` in Method v4.0, up to 5; legacy v3 used `v3`); a proposed alternative whose words name a methodological threat is dropped by
  code, since the checklist covers it. In Method v4.0, `screen_contradicting_pmids` also checks `support_pmids`: a paper that already directly refutes a required chain link is routed to counterevidence and never boosts `I`. Substantive alternatives are then searched and read like claims: their support comes from the records found (the model's PMIDs only seed the search), and a finding counts for an
  alternative only when it shows the part that differs from the hypothesis (for "attention and supervision", an effect of
  attention itself, not that the exercise works). The proposal call judges what the experiment does to each alternative
  from the author's text (`ground_discrimination_v4`). The code checks that any positive credit quotes a verbatim `control_span`.
  Any non-empty `loophole` (or missing `loophole_ruled_out_why`) caps `on_positive` at `weakened` (`eliminated` requires distinct predictions, verbatim `control_span`, empty `loophole` and explicit `loophole_ruled_out_why`). Unconditional `on_negative` credit requires **both** a verbatim `target_engagement_span` and `precision_status = "stated_for_contrast"`; when precision is missing or general only, conditional weakening is stored diagnostically in `conditional_on_negative` and per-contrast `null_outcomes[]` while unconditional `on_negative` stays `unchanged`.
  The mechanism is taken strictly from the text, while competitors are looked for more widely than the author
  named them; their weight still comes only from literature found before T.

## 4. Evidence records

A reader model (template `verify_claim/v24` in Method v6.0, in batches of 10 abstracts; legacy v4 used `v23`, v3 `v22`) reads each abstract found for a claim and returns
records. Before assigning `relation_to_claim` (`direct_support`, `direct_contradiction`, `related`, `irrelevant`, `insufficient`), the reader extracts the study's factual `actual_contrast`, `actual_system`, `actual_outcome`, `study_mode` (`confirmatory | exploratory`) and `worst_domain_risk`, and checks disease/intervention/endpoint/context identity through the strict normalization layer [`hyparena/normalization/`](../../hyparena/normalization/); `verifier.enforce_relation_to_claim()` forbids `direct_contradiction` whenever species, intervention or outcome mismatches or when a model-read record omits `actual_contrast`, while preserving `direct_contradiction` on prepared `between_groups` records carrying a verbatim `quote` (`M6` guard). In Method v6.0 (`rules_v5.deduplicate_reviews_with_primary`), narrative/systematic `review` records are dropped whenever any primary study exists on the link, while `meta_analysis` records are dropped only when a primary `rct` exists on the link (so animal/cell studies never erase an RCT meta-analysis). In Method v4.2–v6.0, `novel_contribution` claims count only `direct_support` on `evidence`, `counterevidence` counts only guarded `direct_contradiction` across all claims, intermediate `mechanism` claims admit verified `related` supporting records at adjacent context (`0.5×`, without demoting `N`), and `outcome` claims additionally admit verified intact-organism `related` prior trials (excluding cell/slice/review records, upstream-duplicated papers, and AE-only safety quotes) at adjacent context (`0.5×`) while passing them to novelty. In `configs/runs/v5-flash.yaml`, `search: unified_medcpt` (`medcpt_top_k: 45`, `cross_link: true`, `external_sources: true` across PubMed, Europe PMC, OpenAlex, ClinicalTrials.gov, ChEMBL, OpenFDA, and PubTator3) reranks candidates locally with MedCPT without extra LLM triage calls; legacy `search: two_stage` (`retrieve_two_stage`, `CAP = 20`) and `search: filtered` ([`docs/method/search.md`](search.md)) remain supported: the queries a
model writes and a query on the exact population, up to 200 PubMed papers each, date-cut at T; ordered by the match of the
query words with title and abstract (BM25); the references and citing papers of the first 5 added (also before T) and the
list ordered again; a cheap model rates the first 100 from 0 to 3 for the claim; every paper rated 3 is read, filled up to
10 with papers rated 2, at most 20 per search. The records:

- a verbatim quote (checked by code; a quote not in the abstract is dropped);
- optional `weight_quotes` for design, precision, effect, comparison and context. For each factor supported by the
  accessible source, retain a short verbatim fragment and its location, reusing a part of the main quote where possible.
  The automated reader checks the fragments against the supplied abstract. For prepared records, store each fragment as
  `{"text": "...", "location": "..."}` under its factor key. Omit a factor when there is no supporting fragment in the
  accessible text. The report shows these fragments with the factor values from the calculation in section 5;
- stance: supports / refutes / neither (only supports and refutes are scored);
- from the whole abstract: `design` (rct, non_randomised, observational, animal, cells, review, meta_analysis, other).
  PubMed's own publication types decide where they are decisive: "Meta-Analysis" is a meta-analysis, "Systematic Review"
  and "Review" are reviews with their kind kept (systematic / narrative), a "Randomized Controlled Trial" the reader called a
  review is an RCT. A meta-analysis also gets its GRADE certainty from the abstract by code. Then `n_total` (only when
  stated as one number; group sizes are not summed; checked verbatim), `comparison` (between groups, within group, none),
  `effect_reported` (the verbatim phrase with the effect size);
- the numbers of the effect as separate fields, each as the abstract writes it (the value in each group or before and
  after, standard deviations, the difference, its 95% interval, p, a ratio, a standardised difference): a number that is
  not in the abstract is dropped by code. From them code computes a standardised difference when they allow it (a stated
  one; a ratio; a difference with its interval and n), and it counts where the effect phrase alone gave no size. A
  difference computed from two means with their spread is kept on the record and not weighed;
- where the result sits relative to the claim's outcome (the same, a narrower measure, a broader outcome, another) with
  the abstract's own words for the measure; a record the reader itself marks as broader or another is not counted. The
  reader's mark does not agree with an outside reader (κ about 0), so it is not a check of reading rule 0;
- `effect_class`, computed by code from the effect phrase:

| Phrase | Small | Medium | Large |
|---|---|---|---|
| risk, hazard or rate ratio (RR, HR, IRR) | 0.75-1.33 | 1.33-2 or 0.5-0.75 | ≥ 2 or ≤ 0.5 |
| odds ratio (OR), n-fold change | 0.53-1.89 | 1.89-3 or 0.33-0.53 | ≥ 3 or ≤ 0.33 |
| standardised difference (d, g, SMD) | < 0.35 | 0.35-0.7 | ≥ 0.7 |
| the authors' word | small, modest, slight | moderate | large, substantial, marked |

  Raw units ("+2.4 kg"), a percent change without its variability ("+12%", "reduced by 35%": the same percent is a large
  or a negligible effect depending on how much the measure varies), test statistics and p values alone are "unclear". A null result for the outcome closest to the claim
  is "none". A raw difference with its 95% interval is converted when n is known: SE = (hi − lo) / 3.92, SD = SE·√n / 2
  between two groups (SE·√n before-after), standardised difference d = |difference| / SD. The interval is read in the forms
  abstracts use: with the unit words between the number and the interval ("0.86 points on the SPPB scale (95% CI 0.32,
  1.41)"), "CI = 62-123", "95% C.I. = 1.2-3.6", in braces ("46 m {20;72}"). Under 60 participants the interval is read with
  Student's t in place of 1.96 and d is multiplied by Hedges' correction 1 − 3 / (4·df − 1).
- A risk, hazard or rate ratio is medium from 1.33 (0.75): GRADE's threshold of an appreciable benefit or harm; large
  from 2 (0.5). The conversion to a standardised difference holds for odds ratios, so only they and n-fold changes go
  through it: for a rare event a risk cut by a third is a small d and a real clinical effect.
- The line of "medium" for a standardised difference is 0.35: the median effect of trials in gerontology, rehabilitation
  and physiotherapy is 0.3-0.4 (0.2 across Cochrane trials), so Cohen's 0.5 would call most real effects small.
- A raw difference without its variability counts as medium when it reaches the published minimal clinically important
  difference of its measure in older adults: SPPB 0.5 points, usual gait speed 0.05 m/s, 6-minute walk 20 m, 400-metre walk
  20 s, timed up and go 1 s, chair rise 1.7 s, handgrip 5 kg, MMSE 2 points, MoCA 1.5 points. Other measures stay "unclear".
- A review restating one trial counts as that trial (an RCT of unknown size until the trial's own paper is found).
- **Independence group**: a paper whose abstract names exactly one trial id (NCT, ISRCTN) belongs to that trial; else the
  paper is its own group. Several records of one group count once (section 5).
- Retracted papers weigh nothing, also when PubMed itself marks them retracted.

**Reading rules** (the reader's prompt follows them; a report written by a model from this manual must too):

0. **The outcome is the claim's own or a narrower measure of it.** A claim whose object is the organism ("improves
   healthspan in — human") names its outcome in its measure ("quality of life"): the reader is given that measure as the
   outcome, and a result on another health measure in the same people is not a record for the claim.
1. **Same intervention or not** (intervention match). *Exact*: the intervention the claim names (the same programme, the
   same compound); a different dose or schedule of it is exact with dose or regimen "no", which makes the record adjacent.
   *Class*: another intervention of the same kind on the claim's outcome (another resistance programme for a squat
   programme; another drug of the same class); it counts at full weight. *Category*: only the same broad category (another
   single nutrient for a multi-component formula, another diet for "nutritional supplements", another exercise modality for
   a specific programme); it counts as adjacent, 1/2. The match is judged at the level at which the claim names the
   intervention: when the claim names a kind ("resistance training", "adequate protein intake"), any study of that kind is
   exact; class only when the claim names a specific product, compound or programme and the study used another member of
   its kind. A programme that merely includes the named intervention among several components is *class*, and only when its
   result can be read for that arm; otherwise it is not a record for this claim. The reverse holds too: when the claim's
   intervention combines several parts (a stimulation with an exercise, a supplement with training) and a study tests one
   of those parts alone on the claim's outcome, it is *class*. *Another intervention altogether* (aerobic
   training for a resistance claim) weighs 0.
2. **Against means null or opposite, not small.** A record is *against* when the result for the claim's own measure is no
   effect (not significant against control, or no change in a before-after design) or the opposite direction. A significant
   effect judged clinically small is a record *for* with a small effect (effect weight 1/2), not a record against. A null on
   another measure of the same study is not against this claim (it may be against another link of the chain).
3. **Comparison is read from the analysis behind the sentence, not from the number of arms.** "X did not change in either
   group over 12 weeks" is a within-group (before-after) result, 1/2, even in a two-arm trial; "no difference between groups"
   is between groups, 1.
4. **A null primary outcome with positive secondary ones** gives two records: the null primary against, the secondary for
   with the flag "subgroup only" or as a separate measure.
5. **Only what the claim fixes:** a record is adjacent only on a qualifier the claim itself states (population, disease or
   age; sex; dose; comparator; species, which a claim about humans always fixes). A study in women for a claim that says
   nothing about sex is exact.
6. **Population.** A record in the exact population of the trial (pre-sarcopenia for a pre-sarcopenia trial) is exact even
   when it is small; a record in a neighbouring population (sarcopenia, healthy older adults) is adjacent. Search for the
   exact population first.
7. **Numbers a reader cannot compute are left unknown**, not estimated: the trend of attention and the literature counts are
   computed by code (section 8); a model-written report marks them "not computed".

## 5. Weight of a record

`w = design × precision × effect × comparison × context`. Each factor is one GRADE domain.

| Factor (GRADE domain) | Levels |
|---|---|
| design (starting level), outcome link of a claim about humans | RCT 1; meta-analysis by its GRADE certainty: high or moderate 1, low 1/2, very low 1/4, not reported 1 (as a trial); non-randomised and observational 1/2; review (systematic or narrative), animal, cells, other 1/4 |
| design, links before the outcome or a claim about animals | cells 1/3, review 1/3 (it adds no data of its own), primary study 1 |
| precision (imprecision) | record for: min(1, ln n / ln 300), at least 1/4, n unknown 1/4; before the outcome 1/2. Record against (a null): the power of its study to detect d = 0.4 |
| effect (rating up for a large effect) | record for: a stated effect of at least medium size (d ≥ 0.35; a risk, hazard or rate ratio ≥ 1.33 or ≤ 0.75; an odds ratio or n-fold change converted to d by ln(ratio)·√3/π, so about 1.9 or 0.53; a raw difference that reaches the measure's minimal clinically important difference; the authors' "moderate") 1; small, none or not stated 1/2. Record against: 1 |
| comparison (part of risk of bias) | between groups 1; within group or none 1/2 |
| context (indirectness) | adjacent 1/2 (another population, age, sex, dose, comparator or species, only on qualifiers the claim states; or an intervention of the same broad category only, reading rule 1); class (another intervention of the same class) 3/4; exact 1 |

Precision is measured against a sufficient size, not in proportion to n: 300 participants is the lower end of GRADE's
optimal information size, so a record of 300 or more counts fully. The scale is logarithmic because the value of more
participants grows ever more slowly (the precision of an estimate grows as √n): a trial of 30 weighs 0.6 (n/300 would give
0.1 and drop small trials in practice; √(n/300) 0.32). The size at which small trials overstate effects in
meta-epidemiological studies (a ratio of odds ratios about 0.5 under 50 participants) is in line with this curve.

A record against (a null or opposite result from a comparison) is weighed by the power of its study to detect a
standardised difference of 0.4 in place of precision and effect (two-sided 5%; between groups Φ(0.4·√(n/4) − 1.96),
before-after Φ(0.4·√n − 1.96), n unknown → 40): a null of 20 people weighs little, a null of 300 fully. A record about another
intervention altogether weighs 0. Retracted papers weigh 0.

**Folding by independence group.** On each side (for, against) the records of one group (one trial, or one paper) are
folded: the heaviest counts, every further record of the group adds nothing (several outcomes or publications of one trial
are one result, not several). F (for) and A (against) are the folded sums. The fold runs per link, so one paper can count
on several links of a chain.

**The distance to the clinic is charged once.** Links before the outcome use the preclinical design scale (cells 1/3,
review 1/3, primary study 1) with precision 1/2 (replicates of cells or animals are not comparable with trial
participants), and the context factor charges another species there; on the outcome link of a human claim another species
is charged by the design scale only.

## 6. Strength of a link and the gate

F = folded weight of the records for, A = against.

**Strength** S = 1 / (1 + exp(−λ(F − A))), λ = ln 5 ≈ 1.61: every record is evidence with log likelihood
ratio λw for the link (for) or −λw (against), and S is the probability after them from even odds. One record of full
weight (F = 1) with nothing against gives 5/6, the level called supported; a weaker record alone stays below it. F = A gives
0.5 whatever their size. S depends on the difference F − A, not on the ratio: three units for and one against (S 0.962)
count more than one for and none against (0.833). The 90% interval shown with S is that of a Beta
distribution with F and A as counts: it shows how much data there are, not where the point lies.

Reference points (the worked example of section 13): one RCT of 120 with a medium effect, between groups, in the exact
population weighs 0.839 on the outcome link (S 0.794 alone); one mouse study of 40 with a large effect, between groups, on a
link before the outcome weighs 0.5 (S 0.691); a mouse null of 40 weighs 0.24 by its power. A link without records has
S 0.5. Its effect on the evidence balance depends on whether it is required for the stated conclusion (section 7).

**Approved action.** A step (or an engagement link of an older card) whose subject is one approved drug (ChEMBL phase 4) with one of its ChEMBL targets
named in the link is taken as at least 5/6 without search.

  **Gate (the only filter).** A key link is refuted when there is a record against of the top design (RCT or meta-analysis),
between groups, in the hypothesis's population (exact context), and no record for of that level, between groups, in the exact
context or about the same class of intervention: an RCT or meta-analysis of the same kind of intervention is a
counterweight too (one null trial against several trials of the same kind of intervention is a conflict, not a refutation).
A trial in an adjacent population is not: a small trial elsewhere does not cancel a large null in the claim's own population.
In Method v4.2, two additional deterministic checks trigger the gate: a directly refuted pure `background` claim (`gate_reason = "refuted_background"`), and an in vivo living-human protocol carrying `safety_flags = ["irreversible_no_ltfu"]` (`gate_reason = "unsafe_protocol"`). Then the hypothesis is filtered (not ranked). Nothing else filters: missing data or unverified readiness (`insufficient`, `searched_empty`) NEVER triggers the gate, incurring localized uncertainty fees on `I`, `feasibility` and `N` instead so stronger aspects of a hypothesis still differentiate it.

**Admission** is not a filter of ideas, only of texts that cannot be scored: a hypothesis about an intervention is scored
when its card names the intervention, the population and an outcome (an outcome claim of the chain, or the measure); a
text without one of them is returned as "needs refinement" with the missing part named.

## 7. Axes

- **Evidence balance** (`chain_state` in the code), the main axis of every profile = the mean of 2S − 1 over the chain's
  **places that have at least one counting record**, from −1 (the data are against the links) through 0 (for and against
  balanced) to +1 (supported). There are two places: **the steps** before the outcome (every step of the chain, valued by
  its weakest step that has a counting record, so that an added well-supported step cannot raise the balance and a weak or
  refuted one lowers it) and **the outcome**. Parallel outcomes are one place: the primary one when there is a single primary outcome, else the mean over the outcomes that have
  a counting record. The primary is the outcome matching the registry's primary outcome by its words; when the registry
  lists several primary outcomes they are equal and there is no single primary; with one primary outcome and no word match,
  the card's main outcome claim is primary. An ordinary place without records is left out. A first modest record
  on a link that had none can lower the balance (worked example, section 13).
- **Required links in the pilot.** During card assessment, mark a necessary transfer between the actual experimental
  system and the system of the claimed conclusion, or a distinct claim necessary to the stated new effect or causal
  explanation. Write out a necessary bridge even if the author left it implicit. Record it as a chain claim with
  `required_for_balance: true` in scored data and search for evidence specifically relevant to it. Count the designated
  link separately and count a shared outcome once. A mouse experiment supports its mouse-stage premise and outcome.
  Assess the relevance of records to the human bridge separately.
  For a claimed new contribution, state what prior work establishes and identify the additional claim. It can be the
  new outcome itself, an incremental outcome against an active baseline, or a causal step explaining an established
  effect. For an intervention refinement, identify the comparison with the original intervention or an equivalent
  active control that isolates the change. Evidence for the established effect supports that part of the chain.
  The incremental effect or causal step needs its own evidence. Record a context or protocol change if the comparison
  does not isolate an incremental effect. This annotation affects the evidence balance. The automated novelty ladder
  continues to use its existing rules.
  Sum the positive and negative values of `2S − 1` separately. Divide the positive sum by the number of places with
  data plus the number of empty required places. Divide the negative sum by the number of places with data.
  Add the results for the single signed balance. With no data anywhere the balance is zero. Keep feasibility tied
  to the proposed experiment. The calculator uses explicitly marked links; in Method v4.1, whenever the hypothesis claims a human population (`claim_is_human`) while proposing a non-human experiment (`mouse`, `rat`, `cells`, etc.), the code also enforces `required_for_balance: true` on all non-background `outcome` claims so splitting an animal modifier from the human clinical outcome never hides the untested animal-to-human gap.
- **Coverage**: the share of the chain's places with at least one counting record. It says how much is known; the balance
  says how strong it is. The report shows it under the balance ("покрыто 3 из 4") and the chain with its empty links.
- **Non-refutation P** and the **support share** are still computed by the code for older reports but are in no profile;
  definitions in [`archive/method-history.md`](../../archive/docs/method-history.md).
- **Scope W**, from supported links only: a hallmark of ageing (needs a link at least moderate), an organ or system, else
  local. A scope that is claimed but not supported counts as local. A hallmark is the link's own object (a measured hallmark
  process: senescent cells, proteostasis markers, mitochondrial function), not something inferred from the kind of
  intervention: "protein after exercise → muscle protein synthesis" is an organ link, not the hallmark "loss of
  proteostasis".
- **Informativeness I** = min(1, (Σ a·d + 0.5·k) / 1.5), from 0 to 1. The sum runs over the substantive alternatives:
  a = support of the alternative, max(0, 2 (S − 0.5)) with S its strength; d = what the stated experiment does to it at
  either outcome (cuts it off 1, weakens it 0.5, does not tell apart 0). An alternative without support adds nothing.
  k is the share of the **methodological threats** of the experiment's system that the stated design rules out (cut off 1,
  weakened 1/2); the checklist counts as one alternative of support 1/2, so a design that rules out every threat adds
  1/3 to I and the rest comes from the substantive alternatives. Without a stated experiment (system unknown) there is no
  checklist.
  **The checklist per system** (RoB 2, [Sterne 2019, PMID 31462531](https://pubmed.ncbi.nlm.nih.gov/31462531/); ROBINS-I,
  [Sterne 2016, PMID 27733354](https://pubmed.ncbi.nlm.nih.gov/27733354/); SYRCLE,
  [Hooijmans 2014, PMID 24667063](https://pubmed.ncbi.nlm.nih.gov/24667063/)): humans — practice on the test, regression to
  the mean and natural course, the assessor knows the arm, the participant's expectation, unequal attention, selection and
  attrition, co-interventions, multiplicity; animals — allocation across cages and litters, the assessor, attrition,
  handling and vehicle, housing, one sex, strain or age, multiplicity; cells — batch, passage or donor, off-target action of
  the tool, vehicle, culture artefact, line identity, multiplicity; data analysis — confounding, reverse causation,
  selection, measurement, multiplicity.
  **The verdict on a threat in humans is set by code** from the registry design fields (allocation, who is masked, arm
  types), else from the card's stated experiment (masking not stated = not masked): practice and regression — cut off by a
  randomised concurrent control, weakened by a non-randomised one; the assessor — cut off when the outcome assessor is
  masked; expectation — cut off when the participant is masked and the control is a placebo or sham, weakened when one of
  the two; attention — cut off by a placebo or sham control, weakened by an active comparator; selection and
  co-interventions — weakened by randomisation (randomisation balances the groups at entry, not what happens after it);
  multiplicity — not told apart. **In animals, cells and data analysis** a threat is "does not tell apart" (d = 0): there the
  verdict depends on what the control is (a matched vehicle, independent donors, a second tool), which the card does not
  carry. Every threat not cut off is listed in the report with the design feature that would rule it out
  (flag `threats_open`).
  **How d is set:** d = 1 only when the experiment has a named arm, control or measurement for which the hypothesis and the
  alternative predict different results, and one of the possible results contradicts the alternative (an active control
  matched for attention rules out "any attention helps"); d = 0.5 when the experiment only measures the variable the
  alternative depends on, without an arm that separates them; d = 0 otherwise. A design label alone ("factorial 2×2",
  "double-blind") gives nothing until each alternative is named with the arm and the result that would rule it out. d is
  judged in the existing `propose_alternatives/v3` call from the author's experiment or the registry text current at T
  (for a retrospective trial, the version registered before T). A verdict of "cuts off" requires a traceable quote
  naming the relevant comparison or measurement. If code cannot find the quote in the supplied text, the verdict becomes
  "does not tell apart". Before judging a positive result, describe how the alternative could still explain it.
  If it can, or if the assessment is missing, cap the positive verdict at "weakens".
  A null leaves an alternative that explains success unchanged unless it contradicts a specific positive outcome
  that this alternative requires in the quoted comparison. The model judges that logical distinction and the code
  checks the quote. Older saved assessments may use `judge_alternatives/v2` from the calibration runs.
  **Smoothed deduplicated informativeness (Method v4.3–v4.4).** In `rules_v4` (`use_i_trial=True` by default; pass `v42_compat=True` for the Method v4.2 additive formula), substantive alternatives are first grounded (`alternatives_v3.ground_discrimination_v4`, requiring verbatim `control_span`, empty `loophole`, non-empty `loophole_ruled_out_why`, no unperformed pilot-placeholder deferral via `PILOT_PLACEHOLDER_RE`, and distinct `prediction_hypothesis` vs `prediction_alternative` whenever `discrimination_version == "v4"` or prediction fields are supplied; non-`v4` prepared cards that omit both prediction fields keep `eliminated` with `predictions_omitted_legacy=True` instead of silently collapsing the pool to `weakened`) and deduplicated (`alternatives_v3.deduplicate_alternatives`, merging identical/paraphrased explanations and folding records by unique paper/trial ID with conservative $\min d$). For preclinical, cellular, and `human ex vivo` experiments (`mechanistic_context=True`), competing alternatives use the consistent mechanistic/preclinical design scale (`link="pathway"`) rather than the living-human clinical RCT ladder so human primary-cell and ex vivo alternatives are not penalized 3–6× relative to mouse alternatives; living-human clinical trials retain the clinical GRADE scale. `I` is then computed as $I_{\text{trial}} = \frac{\sum a_g d_g}{\sum a_g + A_{\text{ref}}}$ with $A_{\text{ref}} = 0.50$ (`I_TRIAL_A_REF`) over the Top-3 highest-support discriminated groups ($d_g > 0$, `I_TRIAL_TOP_K = 3`) plus **all** open competing groups ($d_g = 0$). In Method v6.0, when substantive competing alternatives were proposed (`len(groups) > 0`) yet none has direct supporting literature records (`sum(a) == 0`), each unique group receives a weak fallback prior `I_TRIAL_PROPOSED_FALLBACK_A = 0.025` with a strict ceiling `I_TRIAL_PROPOSED_FALLBACK_MAX = 0.15` (`i_basis = "proposed_prior_fallback"`, always below even a single weakly supported study); only when literally zero non-methodological alternatives exist does `trial_informativeness.status = "unassessed"` (`I_trial = None`, `i_unassessed = True`). `strongest_open_competitor` is surfaced explicitly, and the methodological threat checklist remains diagnostic (`V4Result.checklist`) without an additive credit to `I`.
  **Translational and readiness alignment (Method v5/v6 vs legacy v4).** In **Method v5/v6 (`rules_v5`)**, `I` is kept as pure smoothed deduplicated `I_trial` with **zero manual translational or readiness multipliers**: claim-vs-system fit, statistical precision, blinding/randomization/specificity, and 3-state methodological threats (`threats.checklist_v5`: `addressed | unreported | violated`) are separated cleanly into the ordinal **`adequacy`** axis below, while execution readiness sits in **`feasibility_v5`**. In legacy **Method v4 (`rules_v4._align_informativeness_v42`)**, raw `I` carried localized uncertainty fees (`0.5×` for non-human proxy on a human organismal claim, `0.75×` for `human ex vivo` prerequisite, `0.5×` for `unclear` scope, `0.25×` for `insufficient` model/population readiness, `0.5×` for `min_readiness_score = 0.0`).
- **Experimental adequacy (`adequacy`, Method v5/v6; [`rules_v5.py`](../../hyparena/scoring/rules_v5.py), [method evolution spec](../spec/method-evolution.md)):** 5-level ordinal axis measuring whether the stated experiment actually tests the stated claim rigorously (`flawed < indirect_animal < indirect_human_proxy < direct_partial < direct_rigorous`). Computed deterministically from claim-vs-system alignment (`claim_is_human_organismal` vs `system` and `is_human_ex_vivo`, with ex vivo blood-assay guard so living-human clinical trials drawing blood biomarkers are not misclassified as ex vivo), `implementation_readiness` (`insufficient` / unverified models or delivery), `precision_diagnostic` (pseudoreplication risk, MDE), and 3-state methodological threats (`threats.checklist_v5` using structured `blinding`, `randomization`, and `specificity_control` from `normalize_card/v20`). Every downgrade records explicit `adequacy_reasons`.
- **Headroom I** = I if the experiment cut off every supported alternative and every threat of the checklist (d = 1, k = 1): what improving the experiment could add;
  an input of the room to improve (section 11).
- **Novelty N** (Method v5.2 / v6.0: [`novelty_v52.py`](../../hyparena/novelty/novelty_v52.py), [`bibliometric.py`](../../hyparena/novelty/bibliometric.py), `prompts/novelty_signals/v6_rel_pm.j2`; see full stage manual [`docs/method/novelty.md`](novelty.md)): measures how far the scientific **claim itself** stands from the closest pre-`T` interventional precedent across all verified links (`c1+`, `c2+`, `alternatives`) plus ClinicalTrials.gov `posted_trials` and `unposted_trials` (registered/completed silent trials before `T`), **strictly blind to `experiment_text` and control arms** so `N` remains orthogonal to `adequacy` and `I`. Code verifies the cited `pmid`, verbatim quote, and paper design metadata, then computes a transparent 4-axis integer gap vector `(gap_system ∈ {0,1,2}, gap_condition ∈ {0,1,2}, gap_factor ∈ {0,1}, gap_maturity ∈ {0,1})`, where `gap_system` is the **relative** translational gap between `claim_system` and `prior_system` (so primitive cell or mouse repeats score `gap = 0`, while human claims backed only by cell studies get `system +2`). All 24 precedent-bearing combinations fold into `total_gap = min(4, sys + cond + fac + mat)` (`0..4`), and `total_gap = 5` is reserved strictly for `no_precedent` (`pmid = null`), mapping to 4 human labels (`0: new_context`, `1: analog`, `2–3: new_combination`, `4–5: new_link`) and 6 strictly disjoint bands in `[0.0, 1.0]`. Within each band, pre-`T` PubMed rarity (`n_xy`, `n_xy_rct`) applies a bounded shift that breaks ties across thousands of hypotheses and guarantees temporal monotonicity without ever crossing an integer `total_gap` boundary. For legacy `v4`/`v5.0` records without `novelty_v52` and for per-link evolution drift, [`novelty_v34.py`](../../hyparena/novelty/novelty_v34.py) remains active as the backward-compatible fallback.
- **Leverage** (defined, in no profile): how much the support share would rise if the weakest place (the bottleneck) reached
  S = 5/6, times the mean support of the other places, so a chain of guesses or one link alone has none. **W potential**: the
  scope with the bottleneck confirmed.

Protections against inflated hypotheses, by construction: the gate (section 6); alternatives without support weigh 0; the threat
checklist is judged by code from the stated design and adds at most 1/3 to I;
scope only from supported links; records of one trial or paper count once; novelty is unknown, not high, without data.

## 8. ASPID: indicators and profiles

ASPID (a method for aggregating indicators under incomplete information on their weights) draws the weights of the
indicators at random, many times, under the order of importance a profile sets, and gives each hypothesis the expected
score and the share of draws in which it is in the top. Values sit on fixed scales, so a hypothesis's expected value does
not depend on the rest of the pool. An unknown value is drawn over its whole range in every draw.

| Indicator | What it says | Scale |
|---|---|---|
| I | informativeness of the stated experiment (`I_trial`, pure smoothed deduplicated discrimination in Method v5/v6; headroom I feeds the room to improve, section 11) | linear, 0-1 |
| adequacy | 5-level ordinal experimental adequacy to the stated claim (Method v5/v6, section 7) | flawed < indirect_animal < indirect_human_proxy < direct_partial < direct_rigorous |
| W | scope of the mechanism | local < organ < hallmark |
| feasibility | in **Method v5/v6 (`v3_extra.feasibility_v5`, default in `rules_v5`)**: single strictly monotone 0.25-step operational score over all 5 components in the denominator — resource tier (`TIER_COST_V5`: `1_in_vitro` 1.0, `2_animal` 0.75, `3_human_ex_vivo_or_pilot` 0.5, `4_clinical_in_vivo` 0.25), duration (`DUR_COST_V5`: `weeks` 1.0, `months` 0.75, `years` 0.5, `decades` 0.25), modality (`MODALITY_COST`: `non_invasive` 1.0, `oral_or_device` 0.75, `invasive_procedure` 0.5, `gene_or_cell` 0.25), multi-arm burden (`2` arms 1.0, `3` 0.75, `4+` 0.5), and weak-link `readiness` (`1.0 / 0.5 / 0.0` from `implementation_readiness/v2`, with `×0.5` floor penalty only when `readiness == 0.0`); statistical precision and MDE are reported separately via `precision_diagnostic`. Legacy Method v4.3–v4.4 (`v3_extra.operational_feasibility`) and v3 (`v3_extra.feasibility`) remain in code for older runs | 0-1; reports `resource_tier`, `execution_readiness`, and `precision_diagnostic` |
| best_design_outcome | best design among the records of the outcome link | cells … RCT |
| independent_outcome | independent sources for the outcome link | 0-5 |
| against_share | share of the chain's weight against (in no profile) | 0-1, lower better |
| endpoint_clinical | how close the stated experiment's primary endpoint is to a clinical outcome, on the BEST glossary of the FDA-NIH Biomarker Working Group (two model families agree, else unknown); clinical levels (`patient_reported`, `function`, `clinical_event`) apply only to in vivo human experiments (`system = "human"` and not ex vivo donor tissue/cell preparations `is_human_ex_vivo`), else capped at `biomarker`; with several primary outcomes the least clinical of them; when in doubt, the lower level | biomarker < patient-reported < function < clinical event |
| support_share | how much of the mechanism chain is supported: mean of max(0, 2 (S − 0.5)) over its places | 0-1 |
| hype_momentum | 3-pillar pre-cutoff Hype Momentum in Method v6.0 (`trend_genetics.hype_momentum`): equal-weighted `1/3` Science (`attention_momentum`: PubMed + EuropePMC preprints + CT.gov) + `1/3` NIH RePORTER funding growth (`MIN_NIH_BASE = 6`) + `1/3` Community/Wikimedia/HN (`MIN_WIKI_BASELINE = 1000`, `MIN_WIKI_TOTAL = 5000`, `MIN_HN_BASE = 6`), clamped to `[−1.5, +1.5]`; falls back gracefully to legacy `trend_pubmed` on saved pre-v6 runs | −1.5 … +1.5 |
| trend_pubmed | legacy rising attention before T (`trend_genetics.attention_momentum` in Method v4.2, feeds Science pillar of `hype_momentum` in v6.0): context-anchored PubMed primary-weighted growth (`a + b ≥ 15`, discounted when `Review[pt]` share exceeds 50%, blocking bare generic umbrellas) + EuropePMC preprints (`≥ 10`) + CT.gov starts (`≥ 6`); `None` below minimum base | -0.5 … 1.5 |
| ai_role | bottleneck-bound AI leverage (`ai_leverage`, [`hyparena/reading/ai_leverage.py`](../../hyparena/reading/ai_leverage.py) in Method v4.2+): deterministic code pre-filter blocks decorative AI on standard compound + scalar endpoint trials, followed by single-model bottleneck check (`prompts/ai_leverage/v1.j2`) requiring a verbatim `bottleneck_span` and falsifiable `validation_metric` | none < analysis < in the loop < AI is the intervention |
| N | novelty (section 7): Method v5.2/v6.0 cardinal `N_score` in `[0, 1]` across 6 disjoint `total_gap` bands (legacy ordinal ladder `new context < translation < analog < new mechanism < new combination < new link` for pre-v5.2 runs) | 0 … 1 (or ordinal ladder) |
| leverage, W_potential, literature_density | defined in code, not admitted (rule below) | |

Active **Method v5/v6 profiles** ([`configs/profiles/profiles_v5.yaml`](../../configs/profiles/profiles_v5.yaml); legacy v3/v4 profiles kept in [`configs/profiles/profiles_v3.yaml`](../../configs/profiles/profiles_v3.yaml)). The number is the rank of importance (1 = most
important; a "tier" in the code); within a rank the indicators are equal and ASPID draws their weights under the order;
"—" = not in the profile. The same table is in the report's help (built from the config).

| Indicator | Evidence | Funding | Frontier |
|---|:-:|:-:|:-:|
| evidence balance (`chain_state`) | 1 | 1 | 2 |
| novelty N | — | 4 | 1 |
| feasibility | — | 2 | 4 |
| informativeness I | 2 | 3 | 3 |
| adequacy | 2 | 3 | 3 |
| scope W | 3 | 3 | 5 |
| hype_momentum | — | 4 | — |
| ai_role | — | 4 | — |
| best_design_outcome | 4 | 5 | — |
| independent_outcome | 4 | 5 | — |
| endpoint_clinical | 4 | 5 | — |

Not in any profile: non-refutation P and support share (still shown), against_share, leverage, W_potential,
literature_density, headroom I (an input of the room to improve).

**Definitions of the indicators not admitted:** **leverage** — how much the support share would grow if the weakest place of
the chain (the bottleneck) were checked and supported (S = 5/6), times the mean support of the other places: large for a
chain held back by one unchecked link. **W_potential** — the scope the mechanism would have with that bottleneck supported
(local / organ / hallmark). **literature_density** — log10(1 + PubMed records on the intervention and the outcome before
T): a proxy of how much is already known (lower = newer).

What improving a hypothesis would give is computed under every profile as the **room to improve** (section 11); headroom I
is an input of that computation, not an indicator of any profile.

The evidence profile has no novelty on purpose: novelty and the evidence balance pull apart by design. The frontier
profile puts novelty first; its protection against inflated hypotheses is that unknown novelty sits at the bottom of its
scale (`new_context`, never drawn above `translation`), the balance falls with any data against, and I counts only supported
alternatives and the threats the stated design rules out.

**Admission rule.** A new indicator enters only when it passes four conditions, checked on saved data before it is used:
reliable (computed by code, or extracted with a verbatim phrase and agreed by two model families, κ ≥ 0.6); separating (at
least three values, none above 70%); not redundant (|Spearman| < 0.7 with the existing indicators); its own question.
Leverage, W potential and literature density did not pass on the trial pools; they are re-checked on pools of hypotheses
with written mechanisms before any use.

## 9. Flags (inputs for improving the hypothesis)

| Flag | Meaning |
|---|---|
| build_mechanism | no engagement, pathway or effect link: the mechanism is not written |
| name_supported_alternatives | no proposed alternative has support |
| improve_experiment | supported alternatives are left standing by the stated experiment (headroom above I) |
| threats_open | methodological threats of the system the stated design does not cut off, each with what would rule it out |
| find_primary_report | a review restates a trial whose own paper was not found |
| contested_link | a link has records for and against of comparable weight |
| <id>_established_by_approval | a link was taken as at least 5/6 by the approved-action rule |
| retracted_source_dropped | a retracted paper was found and given no weight |

## 10. Reports

**Text and numbers are kept apart.** A text cell or paragraph holds words only (the hypothesis, its origin, what it claims,
what changed); a number cell holds one number or one level ("new combination", "organ / system") and nothing else.
Explanations of a number live in its hover note, in the evaluation tab and in the help, never in the cell. Audit trails
(which records were dropped, which rule was checked) live only in the evaluation tab. Internal codes (profile ids, indicator
codes, module names, prompt versions, method tags in titles) are never shown; names follow section 10a. Russian only.
**A report holds exactly what this section lists**: no columns of earlier method versions, no axes that left the profiles
(non-refutation P, support share, share against), no notes of the writer's own on records or rules.

**Pool report and single-hypothesis analysis:** `pipeline.run` (`method: v5`, `method_version: "v6.0"`), the pool report (`python -m hyparena.reports.report_v2 prospective --n 60` → `report_<n>_v2.html`; data shaped by
[`hyparena/reports/report_v2.py`](../../hyparena/reports/report_v2.py) and [`hyparena/reports/report_html.py`](../../hyparena/reports/report_html.py), page [`hyparena/templates/pool_report_v2.html`](../../hyparena/templates/pool_report_v2.html)), and the single-hypothesis report (`python -m hyparena.reports.analyze RUN.json [--variant auto|v6|v3|v3.1]`) all natively score and rank under Method v6.0 (`configs/profiles/profiles_v5.yaml`).
A header band (pool title, cut-off date, how many scored; fixed at the top on a wide screen only) and five tabs, in this
order. **Width:** the page uses the width of the screen: the header band and the content sit in one container
`max-w-[1600px] w-full mx-auto` (Tailwind; not `max-w-7xl` or narrower), wide tables scroll sideways inside their own block,
never the page; text blocks inside may stay narrower for reading. A report written from this manual keeps the same
container.

**Short ids.** Every hypothesis has a short id kept in the hypothesis database (`longevity-kg/hypotheses/short_ids.jsonl`,
[`hyparena/tools/short_ids.py`](../../hyparena/tools/short_ids.py)): one numbering for every pool and source, with a leading zero (H01 … H99,
H100 …), given once in the order hypotheses enter the database and never renumbered (the prospective 60 are H01-H60, the
calibration 74 H61-H134). A version adds the letter of its mode to its parent's id (д tuned, п tuned for a profile, с free evolution, н directed
evolution written before tuning by profile took its target: H49д), and a number from the second version of the same mode on (H49д2). The report reads the ids from the
database, so they do not move when a pool changes; a row without one shows its registry id. The id is shown in every tab
and is searchable. An outside report uses the same ids.

1. **Рейтинг (Ranking).**
   - A switch of the three profiles by their Russian names, and under it one line: "Порядок важности:" followed by the
     profile's indicators in order, ">" between ranks and "=" inside a rank.
   - Filters: origin (all, originals only, versions only), intervention type, search (short id or words of the text).
   - One table, on a phone too: it scrolls sideways inside its frame, the hypothesis column stays fixed. Pages of 15 rows.
   - The **hypothesis cell**: first line the place ("1 место") and the short id; then the hypothesis statement itself (up to
     three lines), under it the registry title in small grey type (one line); a button "текст полностью" expands both; then
     the origin chips (original; tuned; free evolution; directed evolution; "new hypothesis" when a version is far from its
     parent; a warning chip "moved towards the known" when the drift flag is set). The statement opens the card.
   - Then **Балл** (score, two decimals: the third varies between runs of 10 000 draws), **В топ-5** (per cent), and exactly
     the profile's indicators, one column each in the order of importance, each header captioned "ранг важности N" (equal
     ranks share N). The evidence balance has the coverage as a caption ("покрыто 3 из 4"). Every number opens the
     hypothesis in the evaluation tab.
   - Under the table, the hypotheses not ranked and why (refuted by data; known result; not scored).
2. **Карточки гипотез (Hypothesis cards)**, words only, one collapsible card per hypothesis in the order of the current
   profile:
   - **Текст гипотезы**: the text as submitted (the registry fields as labelled paragraphs).
   - For a version, **Чем отличается от исходной**: the parent with its short id and title, the mode, and the writer's
     description of what was changed.
   - **Как гипотеза понята**: intervention, population, comparator, outcome; **the mechanism step by step**, each step with
     its link type and written as a triple — the subject on a blue plate, the relation in italics with an arrow, the object
     on a sand plate (for a relation whose object is the organism — improves healthspan, extends lifespan, slows ageing — the
     object plate shows what changes, from the claim's measure, with the organism in brackets: "улучшает → физическая
     работоспособность (человек)"). Show the legend "что действует / как → / на что" above the list and leave a clear
     vertical gap between consecutive assertions (about 0.85 rem).
   - **Заявленный эксперимент** uses the same labelled list as **Как гипотеза понята**. Give the system, design, control,
     planned sample size, duration, and each primary outcome on separate lines when available. Make each field label
     visually distinct from its value. If no details are available, show "Не описан.".
   - **Альтернативные объяснения** as triples.
   - A button "Оценка →" to the same hypothesis in the evaluation tab. No plain-language analysis.
3. **Оценка гипотез (Evaluation of hypotheses)**, numbers, one collapsible block per hypothesis in the order of the current
   profile, with a link "← Карточка" back:
   - **Оценка в профилях**: per profile the score (two decimals), the place, the top-5 probability, the room to improve.
   - **Показатели**: evidence balance, coverage, novelty with the paper that sets it (opens the paper card), informativeness I,
     headroom I, scope W, feasibility (with its breakdown into system, duration, planned sample size and intervention
     readiness: each component's value or reason when unknown/missing, its contribution, whether it enters the denominator,
     and hover notes explaining each component's scale), how clinical the endpoint is, role of AI, rising attention, best
     design for the outcome, independent sources for the outcome.
   - For a version, **Сравнение с исходной гипотезой**: a three-column table (indicator; parent → version; what changed),
     the third column written from the values of this pair, never a generic reading — the scores as one line (where they
     rose or fell, and by how much), evidence balance, coverage (how many places the chain gained and how many have data),
     the share of links with support before the cut-off, novelty, I, scope; then "Сдвиг к известному: да / нет" with the
     reason.
   - **Звенья цепочки и записи из статей**: link type; the statement as a triple; F / A (folded weights for and against);
     strength S with its 90% interval (or "нет данных"); link novelty; the records as chips (for green, against red, with the
     weight; hover: the quote; a click opens the paper card with the quote, design, n, the side and the hypotheses that use
     it).
   - **Альтернативные объяснения**: the substantive alternative as a triple; its support in the literature with the papers it
     rests on (chips as for the links); under one header "Что делает эксперимент" the two columns "при успехе" and "при
     неудаче". The methodological threats are not listed here: those the design leaves standing are in the flag
     "эксперимент оставляет методологические угрозы", each with what would rule it out.
   - **Флаги** with the concrete reason in this hypothesis, and **Что поднимет оценку**: the improvement list with the
     expected change of the indicators and of the score per profile, and the papers each item rests on.
   - On a phone every table of this tab scrolls inside its own frame.
4. **Схема работы (How it works)**, self-contained: steps 0-11 (hypotheses in; card; search; reading; record weight; link
   strength and evidence balance; novelty; experiment and alternatives; feasibility and the other indicators; ranking;
   improvements and versions; report). Each step says what it does and, under "Как реализовано", what is done by a language
   model (labelled LLM: with which task) and what by code, in plain words: no module names, formulas, ideas or variants not
   implemented. Where details help, a link opens the matching section of the help.
5. **Справка (Help)** in two levels.
   - *First level*, one screen of words: what the report is; how to read the ranking (profiles, score, top-5 probability,
     ranks of importance); how to read a card and its evaluation; what the report does not claim (it is not a forecast of
     the trial; the clean test is the prospective pool).
   - *Second level*, collapsed sections, each a table: **the weight of a record** (factor, what it accounts for, values; the
     null weighted by power; the fold of one paper or trial); **link strength, evidence balance and coverage** (quantity,
     formula, how to read); **reading rules** (situation, how it is read; all seven rules of section 4); **novelty** (level,
     when); **the experiment, scope, feasibility** (indicator, how it is computed, scale); **profiles, ranks of importance and
     ASPID** (the table of ranks per profile, each profile's order, ASPID explained plainly and then formally: scales,
     weights, the draw, the score, place and top-5); **improvements and versions** (term, meaning); **provenance** (cut-off
     date, method version, scores hash); **a glossary** of every parameter shown. Limits and validation status are not in the
     report's help; they are in this manual (section 12) and in [`docs/method/`](./).

Every column header, chip and number has a hover note. Colours carry meaning only for direction (green for, red against),
for warnings (amber) and for the two parts of a triple.

Reports on private hypotheses stay in the private repository (`longevity-kg`).

**A report written by a model from this manual** (section 0) follows the same tabs; for one hypothesis without a pool, the
card (tab 2) and its evaluation (tab 3).

## 10a. Names and the help section of a report

The code report is the reference; a report written outside the code (by an outside reader or by a model from section 0)
follows it, so that two reports of the same pool can be compared:

- **Names.** Use the Russian name of the table below in a Russian report and the English one in an English report. Never
  show a code alone (`chain_state`, `contested_link`); a code may follow the name in parentheses. Do not rename: if a term
  is not in the table, describe it in words and give the code, not a new name. In particular: "баланс доказательств" (not
  "состояние цепочки" or "проверенность"), one column "Запас" (room to improve; headroom I only in its note).
- **Ids of links and alternatives** (c1, alt2, p3) and link-type codes ("outcome") are never shown: a link is named by its
  triple or its type in words ("звено исхода «приседания — улучшают — SPPB»"). Levels are shown by their names everywhere,
  the version comparison included ("аналог → новый контекст", not "analog → new_context").
- **Flags** (section 9) are shown by their names below, with the link or alternative they concern; the code may follow in
  parentheses.
- **The tabs and the help section** are those of section 10, in that order: the ranking, the hypothesis cards (words
  only), the evaluation of hypotheses (numbers), how it works, and the help in two levels (one screen of words first; then,
  collapsed and as tables, the weight of a record, link strength with evidence balance and coverage, the reading rules,
  novelty, the experiment with scope and feasibility, the profiles with the ranks of importance and ASPID, improvements and
  versions, provenance, a glossary of every parameter shown). A part may be short, but none is left out, and the numbers in
  it are this manual's (section 14). Short ids, triples and the separation of text and numbers follow section 10.
- **Check**: an outside report is read against this table and list before its content is compared with the code report; code does it ([`scripts/argon/report_check.py`](../../scripts/argon/report_check.py): tabs, the help sections as tables, the reading rules, the scheme's steps 0-11 with "Как реализовано" and no formulas, the card fields, the mechanism as triples, no bare codes), printing names and counts only. The code report passes every item.

The table is the code's own ([`hyparena/reports/report_html.py`](../../hyparena/reports/report_html.py) IND_NAMES, LINK_NAMES, NOVELTY_NAMES,
DESIGN_NAMES, DISC; [`hyparena/reports/report_v2.py`](../../hyparena/reports/report_v2.py) FLAG_NAMES, PROFILE_LABEL);
[`tests/test_manual.py`](../../tests/scoring/test_manual.py) checks that every entry is here.

| Kind | Code | Russian | English |
|---|---|---|---|
| indicator | `P` | неопровергнутость механизма | non-refutation of the mechanism |
| indicator | `I` | информативность эксперимента | informativeness of the experiment |
| indicator | `I_headroom` | запас информативности | room for a more informative experiment |
| indicator | `W` | размах механизма | scope of the mechanism |
| indicator | `feasibility` | реализуемость | feasibility |
| indicator | `best_design_outcome` | лучший дизайн по исходу | best design for the outcome |
| indicator | `independent_outcome` | независимые источники по исходу | independent sources for the outcome |
| indicator | `against_share` | доля данных «против» | share of evidence against |
| indicator | `endpoint_clinical` | клиничность конечной точки | how clinical the endpoint is |
| indicator | `trend_pubmed` | рост внимания в литературе | rising attention in the literature |
| indicator | `hype_momentum` | импульс хайпа (наука + гранты + комьюнити) | hype momentum (science + grants + community) |
| indicator | `ai_role` | роль ИИ | role of AI |
| indicator | `support_share` | подтверждённость механизма | how much of the mechanism is supported |
| indicator | `chain_state` | баланс доказательств | evidence balance |
| indicator | `N` | новизна | novelty |
| indicator | `adequacy` | адекватность эксперимента | experimental adequacy |
| link type | `delivery` | доставка | delivery |
| link type | `engagement` | действие на мишень | target engagement |
| link type | `pathway` | клеточный процесс | cellular process |
| link type | `step` | шаг механизма | mechanism step |
| link type | `effect` | промежуточный эффект | intermediate effect |
| link type | `outcome` | исход | outcome |
| novelty level | `new_context` | новый контекст | new context |
| novelty level | `translation` | перенос на другой вид | translation |
| novelty level | `analog` | аналог | analog |
| novelty level | `new_mechanism` | новый механизм известного эффекта | new mechanism of a known effect |
| novelty level | `new_combination` | новое сочетание | new combination |
| novelty level | `new_link` | новое звено | new link |
| novelty level | `unknown` | неизвестно | unknown |
| design | `none` | нет данных | no data |
| design | `cells` | клетки | cells |
| design | `animal` | животные | animals |
| design | `observational` | наблюдательное | observational |
| design | `review` | обзор | review |
| design | `non_randomised` | нерандомиз. | non-randomised |
| design | `meta_analysis` | метаанализ | meta-analysis |
| design | `rct` | РКИ | RCT |
| what the experiment does to an alternative (d) | `eliminated` | отсекает | rules it out |
| what the experiment does to an alternative (d) | `weakened` | ослабляет | weakens it |
| what the experiment does to an alternative (d) | `unchanged` | не различает | does not tell apart |
| flag | `build_mechanism` | механизм не выписан | mechanism not written |
| flag | `name_supported_alternatives` | нет подкреплённых альтернатив | no supported alternatives |
| flag | `improve_experiment` | эксперимент оставляет альтернативы | experiment leaves alternatives standing |
| flag | `threats_open` | эксперимент оставляет методологические угрозы | experiment leaves methodological threats standing |
| flag | `find_primary_report` | найти статью самого испытания | find the trial's own paper |
| flag | `contested_link` | спорное звено | contested link |
| flag | `retracted_source_dropped` | отозванная статья исключена | retracted paper dropped |
| flag | `established_by_approval` | звено принято по одобрению | link accepted by approval |
| flag | `openfda_boxed_warning` | FDA Boxed Warning (OpenFDA) | FDA boxed warning (OpenFDA) |
| flag | `ctgov_silent_trials` | тихие завершённые испытания (ROB-ME) | silent completed trials (ROB-ME) |
| flag | `ctgov_posted_results` | выложенные результаты в CT.gov | posted results in ClinicalTrials.gov |
| profile | `evidence` | Доказательность | Evidence |
| profile | `funding` | Финансирование | Funding |
| profile | `frontier` | Фронтир | Frontier |

## 11. Improvements and evolution

**The improvement list** ([`hyparena/evolution/improvements.py`](../../hyparena/evolution/improvements.py)) is computed by code from the
analysis of each hypothesis and shown in its report ("What would raise it"). Each item says what to do, which link or
alternative it concerns, the facts it rests on (PMID and quote) and its expected effect: the indicators before and after and
the score under each profile before and after, computed by the same rules with the item done (fixed scales, so the expected
score does not depend on the pool). Items fall into two classes:

| Class | Item | When it appears | Expected effect computed as |
|---|---|---|---|
| fixable by rewriting | experiment_alternatives | supported alternatives or checklist threats the stated experiment leaves standing | I with those alternatives and threats ruled out |
| | rewrite_refuted_link | a link the data are against (S < 0.5) | the balance without the records against (an upper bound) |
| | narrow_population | records for come from an adjacent population, age or sex | the balance with those records in the exact context |
| | write_mechanism | the chain is the outcome only | not computable in advance (depends on what is found) |
| | clinical_endpoint | the endpoint is a biomarker or a self-report | the score with the endpoint "function" |
| needs new data | support_link | a link with weak support (0.5 ≤ S < 5/6) | the balance with the link at 5/6 |
| | check_link | a link without any record | the same |

**Room to improve** (`improvements.room`). All computable "fixable by rewriting" items of a hypothesis applied together (the
experiment rules out the supported alternatives; the refuted links are rewritten; the populations are narrowed to where the
data for are; the endpoint is moved to function), then scored under every profile on the fixed scales: the room is the
expected score after minus now, per profile. It is shown in each profile's ranking table and above the improvement list of
each hypothesis, with the change of novelty it would cost (narrowing a population moves towards the known). "Write the
mechanism" cannot be computed in advance and is marked, not counted. Two items are upper bounds, so the room is too: a
rewritten refuted link is scored without its records against, and an experiment is scored as if it already ruled out the
alternatives.

**Choosing hypotheses for evolution** = the largest room under the profile the user names (evidence when none is named)
(`python -m hyparena.evolution.evolve_v3 --top 10 --profile frontier --dry` prints the choice free; without `--dry` and with
`ALLOW_PAID=1` it runs the evolution). The room of every hypothesis of the prospective pool is in its report.

**Evolution** ([`hyparena/evolution/evolve_v3.py`](../../hyparena/evolution/evolve_v3.py), on request) improves chosen hypotheses and scores
the improved versions the same way as every hypothesis. A tuned version is the same hypothesis with its fixable defects
repaired; a free version may be another hypothesis.

| Mode | Purpose | What the writer may change | Novelty | How the improved version is scored | Report label | Status |
|---|---|---|---|---|---|---|
| tune (доработка), `--mode tune` | repair the "fixable by rewriting" items | only what the items say, from their facts; the parent's new parts (links at "analog" or "new link") must stay | **constraint**: a version that moved towards the known (`novelty_v34.drift`) goes back to the writer with the reason, once; if it still drifts it is kept with the flag and "constraint not kept" | the whole pipeline again on the new text, parent's cut-off | "tuned version" | implemented (prompt `evolve_v3/v2`) |
| tuning by profile (доработка по профилю), `--mode profile --profile P` | repair the fixable items that raise the score under P most | as tuning, but only the "fixable by rewriting" items whose expected score under P rises, the largest gain first, at most 3 (an item whose effect cannot be computed in advance is not chosen); under "frontier" the writer also adds exactly one new step between two supported neighbours (the target of directed evolution) and names it | **constraint**, as tuning | as tuning | "tuned for a profile" (letter п) | implemented (prompt `evolve_v3/v3`); the target checks of the frontier step (PubMed absence count) are those of directed evolution, not yet computed |
| free (свободная эволюция), `--mode free [--profile P] --writer F` | get the best hypothesis for the profile P or, without a profile, a better hypothesis overall (better supported, an experiment that tells it from its alternatives, new, feasible, important) | everything (claim, mechanism, population, outcome, experiment); the writer is told the profile's order and whether novelty comes first (when a profile is named); it names the papers it relies on | **flag only**: a move towards the known is shown, not forbidden | the whole pipeline again; the papers it named count only if the reader finds them with a verbatim quote before the cut-off (named / found are reported); distance from the parent = 1 − Jaccard of content words; above 0.7 the version is marked "new hypothesis after" the parent | "free evolution" (+ "new hypothesis after") | implemented (prompt `evolve_free/v2`; v1 always needed a profile); for current pools only (the writer knows literature past the cut-off) |
| directed (направленная эволюция) | reach the target of a profile; first frontier: one new link — now the frontier case of tuning by profile | keep the intervention and every supported link; add exactly one new link between supported neighbours, with an experiment that tests it | **target**: N not lower and, when the outcome has records, at least "new mechanism of a known effect", one link at "new link", no drift, and a PubMed count of the new link's subject and object before T under a threshold (guard against reader misses) | the whole pipeline again, parent's cut-off; failed checks go back to the writer once, then kept with "target not reached" | "directed evolution (frontier)" | specified ([`specs/evolution/directed-evolution-2026-11-09.yaml`](../../specs/evolution/directed-evolution-2026-11-09.yaml)), not implemented |
| controlled | test whether the list predicts the gain | one item at a time | — | the parent's card, records and alternatives are kept; only what the item changes is re-checked | — | planned |

Every mode reports, next to the drift flag, the **share of links with support before the cut-off**, parent → child: a version
can keep its novelty level and still be assembled from known pieces; a rise above 0.25 is pointed out in the report.
Tuning costs about 21 calls per improved hypothesis, up to twice that with a retry; free evolution about the same, with the
writer named by `--writer`.

**Rules every improved version keeps (all modes).** They are part of the method, not advice: the code checks them
([`hyparena/evolution/evolution_rules.py`](../../hyparena/evolution/evolution_rules.py)), and a model or outside reader that evolves a
hypothesis from this manual (section 0) applies them the same way. A version that breaks one is shown with the broken rule,
not scored as improved.

1. **Records come only from reading the version.** The version's claims are read again against the papers (and the
   search) before its cut-off; a record is never copied, edited or deleted by the writer. A record against of the parent
   disappears only when the version's claim no longer matches its context by the rules of section 5 (another species,
   population, dose ...), and the report lists every such disappearance with the reason. Upper bounds of the improvement
   list (a rewritten refuted link "scored without its records against") are expectations, never scores of a version. Every
   indicator of a version (balance, coverage, support share, I, scope, novelty, feasibility) is computed on the version's own
   chain and experiment; none is copied from the parent.
2. **Records are not moved between links.** A paper's finding counts on the link whose claim it matches; a writer cannot
   assign it to another link.
3. **Supported links are kept.** Every parent link with S > 1/2 is in the version with the same subject, relation, object
   and qualifiers (directed and tuning modes; free mode reports the change instead).
4. **Scope is not raised by rewording.** Scope W of a version comes from links supported by its own reading; a link
   rewritten to name a hallmark raises W only if its records support the hallmark claim itself.
5. **Narrowing to the found papers is shown.** When a version narrows a claim's context so that records of the parent move
   from adjacent to exact (weight ×2), the report marks the link "fitted to the papers found", lists the records it lifted,
   and the novelty cost is applied (narrowing moves towards the known).
6. **Novelty by absence is counted by code.** The PubMed count that guards a new link uses the link's own subject AND
   object (card labels and synonyms) before T, never a query written by the writer and never a third term (intervention
   form, population, outcome): a conjunction of three narrow terms is empty for almost anything.
7. **A bigger experiment costs feasibility.** Arms, invasive or specialised measures (biopsy, imaging, high-density EMG)
   are part of feasibility (section 8); an experiment that rules out more alternatives by adding arms and measures must
   show its cost. Until feasibility counts them, the report shows the number of arms and such measures next to I.
8. **A rise in every profile at once is a warning,** not a result: when a version gains in all three profiles with no
   record against left and the room near zero, the report says which of the rules above it was checked against.

**Novelty control** (`novelty_v34.drift`): a writer model tends to pull a hypothesis towards what is already known, because
that is where the data are. Each pair is flagged **"moved towards the known"** when the child's novelty N is lower than the
parent's (both known), or a link kept in the child (same text) has a lower link level (for example "only in mice" → "a human
trial exists"), or the parent's new link is gone and the child has no new link. The parent and the child are compared with
their PubMed counts of new links, so a child that loses the parent's "new mechanism of a known effect" is flagged like any
other fall of N. The child is never excluded: it stays in the ranking, and its lower novelty lowers its score where N is an
indicator (funding, frontier). The flag is checked by hand-made drifted pairs, which must all be flagged, and controls, which
must not ([`tests/test_v34.py`](../../tests/scoring/test_v34.py), [`tests/test_new_mechanism.py`](../../tests/scoring/test_new_mechanism.py)). The
improvement item "narrow the population" shows its expected change of novelty next to its gain.

**The report section "Evolution"**: a table parent → improved version (evidence balance, I, scope, novelty with the flag, and
the score under each profile, rises in green, falls in red); per pair, collapsed: the items applied, what changed in the text
and on which fact, the expected change of each item against the change obtained, the mechanism links added or removed, the
improved text; at the end, the mean change of the score by kind of item. Hypotheses without an improved version are listed
with the reason. The improved versions also appear in the ranking (section 10).

**Limits.** Evolution in the tune and controlled modes makes no new evidence: the evidence balance can rise only by moving
the text away from what the data are against or by fitting the text to what was already found (which is exactly the drift
towards the known that the novelty flag shows), and a rise of I is a design that is still to be carried out. The improved
text is written from the findings of the reader that then scores it (circular), so a rise of the score says what to change,
not that the hypothesis became better. In the free mode new evidence counts only when the reader finds it; the writer's own
knowledge reaches past the cut-off date, so the free mode is for current pools (scored as of today), not for retrospective
samples. A gap between the expected and the obtained change points at the improvement list (its estimate was wrong) or at
the rewrite (the item was not applied as asked); both are shown. "Needs new data" items are never applied by the first two
modes.

## 11a. Generation and the hypothesis database (specified, not implemented)

**Generation** ([`specs/evolution/generation-2026-11-09.yaml`](../../specs/evolution/generation-2026-11-09.yaml)) is a separate command,
`python -m hyparena.card.generate --mode free|structured|profile --topic ... [--profile P] [--n K] [--writer F] [--as-of T]
[--fields FILE] [--from-texts FILE] [--dry]`. It is evolution without a parent: after the text the pipeline is the same
(card, search before T, reading, alternatives, endpoint, record weights, ASPID under every profile on fixed scales). The
number of hypotheses and the writer model are parameters; texts written in a chat with an outside model enter through
`--from-texts` and go through the same checks; `--dry` names the calls and the price.

| Mode | The writer gets | Accepted by code when |
|---|---|---|
| free | the topic, T, the hypotheses already in the database on the topic ("do not repeat") | an intervention and an outcome are named; not a duplicate |
| structured | as free, plus the card template (intervention, population, mechanism links, outcome, decisive experiment); fields fixed by the user must be kept | as free, plus every fixed field survives normalisation, the mechanism is written as links, the experiment has a system, a design and an endpoint |
| profile | as structured, plus the profile's order and what raises its top tiers | as structured, plus the profile's target: frontier = the checks of directed evolution (one new link between supported neighbours, PubMed absence count); funding = feasibility and a functional or clinical endpoint; evidence = known records on every link and an experiment that separates the supported alternatives |

**Diversity** is controlled within a run and against the database: typed proximity of the cards (duplicate, variant,
analog, competitor; [`hyparena/novelty/proximity.py`](../../hyparena/novelty/proximity.py)) and text distance; a duplicate is rejected
and rewritten once, a duplicate of a database row is linked to it, not added. Each run reports the share of variant and
analog pairs and the number of distinct interventions and outcomes. With T = today there is no outcome to test against: an
outside check (novel before T, plausible, testable, on topic, best profile; its grouping against ours) is part of the mode.

**Generation and evolution in a chat** (level 4 of the checks, [`docs/validation/generation-arena.md`](../validation/generation-arena.md)).
An outside model can run this manual itself: the task (built by [`scripts/argon/generation_tasks.py`](../../scripts/argon/generation_tasks.py))
gives the topic, the date T, this manual and a JSON answer format. **Structured generation:** the model fills the card
template of section 3 for each hypothesis (intervention, population, the mechanism as links before the outcome, the outcome,
the decisive experiment with system, design, control, endpoint and duration) and writes the text from it (claim, rationale,
experiment); the hypotheses of one run are different ideas (no two share the intervention and the outcome). It then takes
each hypothesis through every step of the method as written here (search before T, records, weights, links and the gate,
axes, profiles, improvement list), with the levels and names of this manual; a value it cannot find by the rule is "not
computed". **Generation tasks for a comparison** are the same plain request plus blocks: the card, or a short description of the steps the method expects of a hypothesis (without how it is scored), each alone, so that the participant differs from the plain request by exactly one part of the method, or both joined into one (the check written against the card's links); evolution is a separate task. **Free evolution** in a chat follows the free mode of section 11 with "a better hypothesis" as the goal when no
profile is named; the version is scored again from its own reading. Code then checks the answer: every PMID exists, was
public before T and has the title given; every quote is verbatim in the abstract named; the card has an intervention, an
outcome, at least one step and an experiment with system, design and endpoint.

**The hypothesis database** ([`specs/data/hypothesis-db-2026-11-09.yaml`](../../specs/data/hypothesis-db-2026-11-09.yaml)) holds every
hypothesis version from every source (registry trials, Bio Arena, other arenas and public sets, our generated and evolved
ones), privately in `longevity-kg/hypotheses/`: text, source and terms, author kind (no names), the date written (T of its
scoring), parent, outcome if known, the source's own scores apart from ours, our card, scores with method version and date,
the history of re-scorings, and its cluster. Families are connected components over duplicate, variant and analog; topics
are clusters of a text embedding with a threshold fixed on a hand-checked sample. Texts of other authors appear on a public
site only with their operators' permission. Public sets found by the outside reader are checked by us before any export;
the triage is in the database spec.

## 12. What the method does not do, its known limits and its validation status

How the method is checked, by level (the system itself, against other approaches, overall quality against outcomes, generation): [`docs/validation/testing.md`](../validation/testing.md). The whole method against trial outcomes (pools, labels, R2 and R3, the rule, the current results): [`docs/validation/whole-system.md`](../validation/whole-system.md). Generation is compared with an LLM in a chat under [`specs/evolution/generation-comparison-2026-11-14.yaml`](../../specs/evolution/generation-comparison-2026-11-14.yaml) ([manual](../validation/generation-arena.md)).

- It does not predict whether a trial will succeed; trials are run where support exists but the question is open.
- The search gives the reader about half of what a careful search must find before T (0.49 of the papers an outside reader
  lists for a trial; papers on the mechanism steps 0.27, none of them read)
  ([`specs/search/benchmark-search-2026-11-12.yaml`](../../specs/search/benchmark-search-2026-11-12.yaml)).
- The reader finds about 0.6 of the findings an outside reader sees in the same abstracts, and 0.1 to 0.15 of its records
  are not confirmed by that reader (reading benchmark).
- The standard reader scores the supplied abstracts. A full-text analysis is reported separately with its source scope.
- Alternatives come from a model, not yet from the knowledge graph.
- Novelty depends on the search and the reader: a paper they missed makes a hypothesis look newer than it is. Novelty is
  therefore an upper estimate; the "known result" gate catches only exact matches. A known effect with a new mechanism is
  "new mechanism of a known effect" only when the new link's PubMed count was made; without the count it stays new context.
- Reading the same papers again with the same prompt moves the evidence balance (Spearman 0.81 between two readings of the
  59 prospective trials): close places in a ranking are within that noise. Averaging two readings is the remedy where a
  ranking matters.
- The substantive part of I depends on alternatives already published: in a new field only the threat checklist counts (at
  most 1/3). In animals and cells the checklist has no verdict yet ("does not tell apart"), so a well-controlled cell
  experiment is not told from a poor one; masking is seen only in registry fields.
- The search and the card move the evidence balance more than the reader: on 29 calibration trials, two readers with the
  same search agree at Spearman 0.94, the earlier and the current search at 0.67 (a third of the trials move by more than
  0.3), with the same AUC. Where the literature is thin, the earlier records predict a later RCT of the link barely above
  chance (AUC 0.54 on the links only the wider search reaches): the balance is informative mostly on well-studied links.
- Opposite effects in different regimes (timing, dose, polarity) are read as a conflict ("contested").
- An unchecked link has no prior: it is left out of the balance.
- The calibration texts are the current registry versions: 40 of the 74 calibration trials were first posted after their
  primary completion (T is then the completion date), and 3 texts state the outcome in the title or a results part (H86,
  H113, H96). Numbers that rest on a model reading these texts carry that leak
  ([`specs/data/calibration-leak-2026-11-12.yaml`](../../specs/data/calibration-leak-2026-11-12.yaml)).

**Validation status.** Each line is a file in [`specs/`](../../specs/) with its definitions written before the computation; the
stage benchmarks are listed in the [benchmark registry](../validation/benchmarks/README.md). The references: **R2** — later RCTs and
meta-analyses of the same link, predicted from the records published before them; **R3** — the outcomes of trials with a
known result (calibration pool); **R4** — the order of pairs of records given by an outside reader.

| Step | Check | Result |
|---|---|---|
| card | an outside reader's card gold (definitions of the card manual), 90 texts | outcome / step / premise κ 0.67 (0.72 on the 60 registry and written-mechanism texts); main outcome 0.79; main factor 0.97; claims recall 0.57, precision 0.56 ([`specs/card/benchmark-card-2026-11-12.yaml`](../../specs/card/benchmark-card-2026-11-12.yaml)) |
| search | an outside reader's search gold, 30 calibration trials | the reader gets 0.49 [0.38, 0.60] of the gold papers, 0.32 on their own link, at a median of 52 papers per hypothesis; the closest prior work in 0.73 of trials ([`specs/search/benchmark-search-2026-11-12.yaml`](../../specs/search/benchmark-search-2026-11-12.yaml)) |
| reading | an outside reader's findings on 400 link-abstract pairs and on a fresh pack of 382; the search gold of 30 trials | reader v21: recall 0.59, precision 0.84 on the 400 pairs, 0.64 and 0.90 on the fresh 382 (v19: 0.58 / 0.83 and 0.62 / 0.75; v17: 0.55 / 0.79 and 0.57 / 0.73; mean of two runs; v16 0.57 / 0.79, v13 0.29-0.34 / 0.64, a plain LLM 0.28 / 0.41); with the cross-link reading 0.39 of the gold papers of a careful search become records (0.26 with reader v9); the AUC of the evidence balance on the 30 trials 0.58 (v16 0.71, v9 0.55; wide intervals) ([`specs/reading/benchmark-reading-2026-11-12.yaml`](../../specs/reading/benchmark-reading-2026-11-12.yaml)) |
| reading: design, n, blinding | against an outside reader | 92-96% agreement |
| intervention match: exact / class / category / other | an outside reader, 80 link-finding pairs blind | weighted κ 0.55, stance agreement 0.89 ([`specs/scoring/intervention-class-2026-11-11.yaml`](../../specs/scoring/intervention-class-2026-11-11.yaml)) |
| record weight | later RCTs and meta-analyses of the same link (R2), the calibration pool run end to end with the current method | AUC 0.579, 722 targets on 161 links; on the 18 targets both this run and the earlier one have, 0.72 against 0.66; on targets new to the wider search 0.54. The earlier 0.68-0.70 was measured on the 29 links a narrow search reached, mostly well-studied outcomes, and overstated the method ([`../../specs/whole-system/calibration-current-2026-11-16.yaml`](../../specs/whole-system/calibration-current-2026-11-16.yaml); before: [`specs/scoring/record-weight-2026-11-08.yaml`](../../specs/scoring/record-weight-2026-11-08.yaml)) |
| record weight | order of 80 pairs of records by an outside reader (R4) | Kendall's τ-b 0.10 |
| evidence balance | trial outcomes on the calibration pool (R3), every stage the working one | AUC 0.578 [0.445, 0.710] on 73 trials, 0.63 on the 14 posted 2023-2026 (interval 0.29-0.93); unclear by the rule written before the run (a signal needed 0.60 with the lower bound above 0.45); the earlier runs' 0.607 is not distinguishable from it ([`../../specs/whole-system/calibration-current-2026-11-16.yaml`](../../specs/whole-system/calibration-current-2026-11-16.yaml)) |
| evidence balance per link | an outside reader's balance | Spearman 0.24 per link, 0.39 per trial; no refuted link called supported |
| the same question asked to two models | trial outcomes, 63 trials the models do not remember | AUC 0.76 against 0.59 for our non-refutation P: the models' priors beat the literature count; leakage not excluded ([`../../specs/whole-system/llm-consensus-2026-11-07.yaml`](../../specs/whole-system/llm-consensus-2026-11-07.yaml)) |
| informativeness I (d of the alternatives) | an outside reader, holdout of 30 trials | κ 0.35 ([`specs/alternatives/informativeness-check-2026-11-08.yaml`](../../specs/alternatives/informativeness-check-2026-11-08.yaml)) |
| support a of the alternatives | an outside reader | Spearman 0.28 (the reader counts what it knows, we count found papers) |
| verdict on methodological threats in humans (code, from the design) | an outside reader: 124 alternatives of 59 trials (pack 6), 62 of 30 written hypotheses (pack 28) | weighted κ 0.45 from the registry fields, 0.57 from the card's (the model 0.14); written hypotheses: humans 0.46, cells 0.07 — no verdict outside humans ([`specs/alternatives/design-rule-2026-11-16.yaml`](../../specs/alternatives/design-rule-2026-11-16.yaml)) |
| I with the threat checklist | the admission rule of indicators, 73 + 59 saved runs | passed: most common value 7% and 12%, \|Spearman\| with the other indicators at most 0.21 ([`specs/alternatives/threat-checklist-2026-11-16.yaml`](../../specs/alternatives/threat-checklist-2026-11-16.yaml)) |
| missing competitors | an outside reader | in 78% of trials the reader adds a supported competitor |
| novelty N | an outside reader (30 and 37 trials; 30 written hypotheses) | written hypotheses with mechanisms (pack 26): weighted κ 0.36, novelty by absence on the same side of the threshold in 0.85 of the new links; pack 18 (30 trials), N against the outside reader's level: weighted κ 0.45 with reader v17 and the cross-link reading (0.41 with v9, 0.20 with v16; ours farther from the known in 0.24 of the trials); pack 7: κ 0.14-0.26 (the numbers before 2026-11-15 compared the v2 indicator, not N) |
| prospective pool, 60 ongoing trials | outcomes 2026-11 … 2028-12 | scores frozen with a SHA-256 ([`../../specs/whole-system/prospective-2026-11-06.yaml`](../../specs/whole-system/prospective-2026-11-06.yaml)): the clean test |
| Method v4.0 calibration & single-shot holdout-30 | `dev60` (50 `normalize`, 42 `reader`, 25 `Block C`) + untouched `holdout-30` (`H01–H30`, frozen commit `d1dd286`) | `normalize_card/v19` holdout: 100% verbatim spans (`152/152`), 0 background leaks, in-role overlap vs `v17` mechanism `30.0% -> 60.0%`, outcome `41.4% -> 58.6%`, novel contribution `0.0% -> 69.2%`, decisive contrast `27.3% -> 90.9%`; `verify_claim/v23` holdout: `15/15` (100%) relation accuracy & verbatim quotes; `Block C v4` holdout: `on_positive` `86.7%` (`93.3%` vs either annotator, IAA `80.0%`), `on_null` `86.7%` (`100%` vs annotator 2, IAA `80.0%`), `resource_tier` `93.3%`, weak-link `min_readiness_score` `7/7` (100%), closed-world `8/8` (100%); registry pools Top-10 `10/10` on all 3 profiles, `R3 = 0.578` ([`../../specs/scoring/v40-calibration-2026-11-27.yaml`](../../specs/scoring/v40-calibration-2026-11-27.yaml)) |
| Method v4.2 component alignment & `v3 vs v5` blind generation run | 20-card `v3 vs v5` run (190 blind two-pass pairs) + `prospective-60` & `calibration-73` non-degradation | `v5` beats `v3` `84 : 9` (`90.3%` decisive win rate); component alignment vs Judge v4 components: `(I + feas)/2 ↔ testability` Spearman `0.78`, `N ↔ novelty` `+0.26` (flipped from `−0.32`), `chain_state ↔ grounding` `+0.15`; profile correlation vs Judge 4-component equal sum `Sum4`: `evidence` `+0.54`, `funding` `+0.59` (up from `+0.19`), `frontier` `+0.61` (up from `+0.28`); `prospective-60` Top-10 overlap `10/10` (`evidence`, `frontier`) and `9/10` (`funding`, Spearman `0.977`) ([`../../specs/scoring/v42-calibration-2026-11-28.yaml`](../../specs/scoring/v42-calibration-2026-11-28.yaml)) |

Against trial outcomes the record weights add nothing over counting records; they are kept for what they are for: ordering
later trials of the same link (R2) and telling a large RCT from a cell study in the report.

## 13. Worked example (computed by the code)

Hypothesis: "x activates AMPK, AMPK suppresses senescent cells (hallmark: cellular senescence), and x improves function in
older adults". Records: two mouse studies for c1 (n = 40 each, large effect, between groups); none for c2; one RCT of 120 for
c3 (medium effect). One proposed alternative with an observational study of 300 for it, cut off by the stated experiment.

| | c1 step (engagement) | c2 step (pathway) | c3 outcome | evidence balance | | I | W | |
|---|---|---|---|---|---|---|---|---|
| as given | S 0.833 (F 1.000) | no record | S 0.794 (F 0.839) | evidence balance 0.628 | | 0.444 | organ | |
| with one mouse study of 40 for c2 | | S 0.691 | | evidence balance 0.485 | | | | |
| with one mouse study of 40 against c2 | | S 0.403 | | evidence balance 0.198 | | | | |

c1 and c2 are steps before the outcome, so they are one place of the balance, valued by the weakest step that has a
counting record. As given, only c1 has records: the steps' place is c1 (0.833) and the balance is that of the steps and the
outcome (0.628). A mouse study of 40 for c2 makes c2 the weakest step with data (0.691) and lowers the balance to 0.485; a
mouse null of 40 against c2 (S 0.403) lowers it to 0.198. A well-supported step added to a chain cannot raise the balance;
a weak or refuted one lowers it. The coverage is 2 of 2 places in every row.

The RCT of 120 with a medium effect weighs 0.839 (its effect counts in full), each link's strength S comes from F − A, and a
mouse null of 40 weighs by its power (0.24; preclinical design 1, between groups 1) against 0.5 for the mouse study for.
Novelty: new context (an RCT on the outcome exists). The example states no system for its experiment, so I (0.444) has no
threat checklist; stated as a randomised placebo-controlled trial in humans with masked participants and outcome
assessors, it would cut off 5 of the 8 threats and weaken 2 (share 0.75) and add 0.5 · 0.75 / 1.5 = 0.25 to I.

**Method v6.0 (`rules_v5.evaluate`) on the same hypothesis:**

| | evidence balance | I (`I_trial`) | adequacy | feasibility (`feasibility_v5`) | W | gate |
|---|---:|---:|---|---:|---|---|
| v6.0 as given | 0.628 | 0.571 | flawed | 0.250 | organ | pass |
| v6.0 + mouse study of 40 for c2 | 0.485 | 0.571 | flawed | 0.250 | organ | pass |
| v6.0 + mouse study of 40 against c2 | 0.198 | 0.571 | flawed | 0.250 | organ | pass |

Under Method v6.0, the evidence balance behaves identically (`0.628` → `0.485` / `0.198`), `I` is the pure smoothed deduplicated `I_trial` (`0.667 / (0.667 + 0.500) = 0.571`, basis `literature_supported`), and missing experimental specification is isolated cleanly on `adequacy` (`flawed`) and `feasibility_v5` (`0.250`) rather than inflating or deflating `I`.

## 14. Constants (checked against the code)

```yaml
v32:
  c_anchor: 6.666667          # 4 / 0.6
  fold_rest: 0.0
  precision: {floor: 0.25, full_at_n: 300}
  effect_d_full: 0.8
  p_floor_aspid: 0.01
v37:
  empty_slots: skip          # a slot with no record is not averaged into the balance or the support share
v310:
  steps_slot: min            # every step before the outcome is one place, valued by its weakest step with data
v36:
  loglr_lambda: 1.609438     # ln 5: F - A = 1 gives S 5/6
  class_weight: 0.75
  preclinical_review: 0.333333
  design_grade3: {rct: 1.0, meta_analysis: 1.0, non_randomised: 0.5, observational: 0.5, other: 0.25}
  effect_full_from: 0.578125  # the continuous effect weight of d = 0.35
meta_certainty: {high: 1.0, moderate: 1.0, low: 0.5, very_low: 0.25, not_reported: 1.0}
v34:
  preclinical_precision: 0.5
  novelty_levels: [new_context, translation, analog, new_mechanism, new_combination, new_link]
feasibility:
  system: {data_analysis: 1.0, cells: 1.0, yeast: 0.9, worm: 0.85, fly: 0.85, mouse: 0.5, rat: 0.5, human: 0.0}
  duration: {weeks: 1.0, months: 0.666667, years: 0.333333, decades: 0.0}
  n_bands: [[50, 1.0], [200, 0.666667], [1000, 0.333333]]   # n under the bound gets the score; more: 0
link_thresholds: {moderate: 0.6, strong: 1.5, strong_min_independent: 2}
informativeness_cap: 1.5
v311:
  threat_checklist_support: 0.5   # the checklist counts in I as one alternative of this support, d = share of threats cut off
  threats:
    human: [practice, regression, assessor, expectation, attention, selection, cointervention, multiplicity]
    animal: [allocation, assessor, attrition, handling, housing, sex_strain_age, multiplicity]
    cells: [batch, off_target, vehicle, culture_artefact, line_identity, multiplicity]
    data_analysis: [confounding, reverse_causation, selection, measurement, multiplicity]
effect_unclear_weight: 0.5
precision_bands: [30, 100, 300]
scales:
  design_human: [cells, animal, observational, review, non_randomised, meta_analysis, rct]
  design_animal: [cells, review, animal]
  precision: [lt30, "30_99", "100_299", ge300]
  effect: [none, small, medium, large]
  comparison: [none, within_group, between_groups]
  context: [class, adjacent, exact]
  link: [refuted, contested, unverified, weak, moderate, strong]
  link_v31: [refuted, unverified, contested, weak, moderate, strong]
  alt_support_v31: [weak, moderate, strong]
  scope: [local, organ, hallmark]
  discrimination: [unchanged, weakened, eliminated]
effect_class_rule_a:
  risk_ratio: {medium: 1.33, large: 2}
  odds_ratio: {medium: 1.89, large: 3}
  standardised_difference: {medium: 0.35, large: 0.7}
profiles:
  evidence: [[chain_state], [I], [W], [best_design_outcome, independent_outcome, endpoint_clinical]]
  funding: [[chain_state], [feasibility], [I, W], [trend_pubmed, ai_role, N], [endpoint_clinical, best_design_outcome, independent_outcome]]
  frontier: [[N], [chain_state], [I], [feasibility], [W]]
v40:
  method_version: "v4.4"
  normalize_version: "v19"
  verify_version: "v23"
  propose_alternatives_version: "v4"
  implementation_version: "v2"
  component_readiness_scores: {confirmed_in_context: 1.0, adjacent_only: 0.5, insufficient: 0.0}
  v42_uncertainty_fees:
    translational_prereq_i_factor: 0.5
    ex_vivo_prereq_i_factor: 0.75
    unclear_scope_i_factor: 0.5
    unobtainable_model_i_factor: 0.25
    unvalidated_component_i_factor: 0.5
    preclinical_scale_fee: 0.5
    readiness_floor_mult: 0.5
  v43_informativeness_and_feasibility:
    i_trial_a_ref: 0.5
    i_trial_top_k: 3
    arm_burden_mult: {2: 1.0, 3: 0.9, 4: 0.82}
    ex_vivo_human_system_cost: 0.5
    modality_cost: {non_invasive: 1.0, oral_or_device: 0.75, invasive_procedure: 0.5, gene_or_cell: 0.25}
  attention_momentum:
    min_pubmed_base: 15
    min_preprint_base: 10
    min_trials_base: 6
v60:
  method_version: "v6.0"
  normalize_version: "v20"
  verify_version: "v24"
  propose_alternatives_version: "v4"
  implementation_version: "v2"
  novelty_version: "v6_rel_pm"
  adequacy_levels: [flawed, indirect_animal, indirect_human_proxy, direct_partial, direct_rigorous]
  feasibility_v5:
    tier_cost: {1_in_vitro: 1.0, 2_animal: 0.75, 3_human_ex_vivo_or_pilot: 0.5, 4_clinical_in_vivo: 0.25}
    duration_cost: {weeks: 1.0, months: 0.75, years: 0.5, decades: 0.25}
    modality_cost: {non_invasive: 1.0, oral_or_device: 0.75, invasive_procedure: 0.5, gene_or_cell: 0.25}
  proposed_alternative_fallback:
    prior_a: 0.025
    max_i: 0.15
  hype_momentum:
    clamp: 1.5
    min_nih_base: 6
    min_hn_base: 6
    min_wiki_baseline: 1000
    min_wiki_total: 5000
  profiles_v5:
    evidence: [[chain_state], [I, adequacy], [W], [best_design_outcome, independent_outcome, endpoint_clinical]]
    funding: [[chain_state], [feasibility], [I, adequacy, W], [hype_momentum, ai_role, N], [endpoint_clinical, best_design_outcome, independent_outcome]]
    frontier: [[N], [chain_state], [I, adequacy], [feasibility], [W]]
```

## 15. Resources of a run (calls, tokens, cost)

Every model call the code makes is logged with the time (UTC), the stage, the template, the model and the tokens the API
returned ([`hyparena/card/llm.py`](../../hyparena/card/llm.py)). The cost is computed by code from those tokens and the price
table [`configs/runs/prices.yaml`](../../configs/runs/prices.yaml) (USD per million tokens in and out; a family's peak hours multiply
its price), never taken from a model. [`hyparena/reports/usage.py`](../../hyparena/reports/usage.py) sums a run by stage — card, search,
reading, alternatives, endpoint, versions, generation — with calls, tokens, seconds and USD, and per hypothesis; a pipeline
run keeps the summary as `usage`. A model without a price is counted with its tokens and listed as unpriced.

A run can be capped: by the number of calls and by cost (`MAX_USD`). The cap is checked before each call, so the call that
crosses it finishes and the next one is refused; what was done is kept.

Work done outside the code — an outside reader or a model working from this manual in a chat — has no API count: its
tokens are estimated from the text it was given and the text it returned (characters / 3.6, Cyrillic / 2.6; about ±20%) and
marked as an estimate (`python -m hyparena.reports.usage --pack TASK ANSWER`).

