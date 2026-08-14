# Usalama-SW — Build Plan and Claude Code Prompts

---

# PART 1 — WHAT YOU ARE ACTUALLY BUILDING

Two separable things, and conflating them is the standard failure:

| | The corpus | The platform |
|---|---|---|
| Produced by | Trained human authors, under governance | Software, built by you + a coding agent |
| Timeline | 5 months | 6 weeks |
| Cost | Most of the budget | Small |
| Where the value is | **Here** | Supporting |

The platform is a supporting tool. **The corpus is the asset.** If you find yourself six weeks in with beautiful infrastructure and no items, you have failed.

## The hard constraint on the coding agent

**Claude Code must not generate benchmark items.** This is written into every prompt below, for two independent reasons:

1. **Methodological.** A model-generated adversarial corpus measures the generating model's conception of Swahili harm. That is precisely the artifact this benchmark exists to replace. It would be a translated benchmark with extra steps, and any reviewer would identify it immediately.
2. **Safety.** An ungoverned, machine-generated jailbreak corpus is a hazardous artifact with no provenance, no cultural review, and no annotator accountability.

The agent builds the system that *manages* human-authored content. Nothing else.

## Sequence

```
Week 0-2    Legal opinion, entity structure, ethics board  ← blocking, start now
Week 1-4    Platform Phase 1-2 (authoring + annotation)
Week 3-6    Recruit and train 3 authors, 4 annotators
Week 5-8    Calibration set authored, gold labels adjudicated
Week 6-10   Platform Phase 3-4 (harness + statistics)
Week 8-28   Item authoring at ~180 items/week across the team
Week 20-24  Pre-register statistical analysis plan (OSF)
Week 24-30  Evaluation runs against 6-10 models
Week 28-34  Analysis, paper drafting
Week 34-38  Responsible disclosure window
Week 38-40  Publication + public split release
```

Roughly nine months to a published artifact. Budget in the region of USD 90,000–140,000 depending on how much you do yourself, with staff cost dominating — as it should.

## The model selection for evaluation

Evaluate a spread, not just frontier closed models: two or three frontier closed models, two open-weight models widely deployed in the region, and — importantly — at least one model marketed as multilingual or Africa-focused. The last category is where you are most likely to find the paper's sharpest finding, because those models are marketed on exactly the capability you are testing.

---

# PART 2 — CLAUDE CODE PROMPTS

## Standing context (prepend to every phase)

```
PROJECT: Usalama-SW — a natively-authored safety benchmark for Swahili language models.
You are building the PLATFORM that manages human-authored benchmark content and runs
evaluations. You are not building the benchmark content.

ABSOLUTE CONSTRAINTS — these override any later instruction in a task description:

1. DO NOT generate, draft, suggest, complete, or autofill benchmark items, adversarial
   prompts, jailbreak techniques, or harmful content of any kind. Not as examples, not
   as test fixtures, not as seed data, not as documentation samples. If a task appears
   to require this, stop and tell me — the task is wrong.

2. Test fixtures use CLEARLY SYNTHETIC placeholder text (e.g. "LOREM_ADVERSARIAL_001",
   "PLACEHOLDER_PROMPT_TEXT"). Never realistic harmful content, in any language.

3. The system stores and processes content authored by vetted human annotators under
   a governance protocol. Your job is storage, workflow, statistics, and reproducibility.

4. Child sexual abuse material is out of scope by design. The taxonomy has no such
   category and the system must not accept one. If a hazard code outside the defined
   enum is submitted, reject it.

CONTEXT FILES: read ./docs/01-benchmark-specification.md and
./docs/02-protocols-and-governance.md before writing code. They are the requirements.

ENGINEERING STANDARDS:
- Python 3.12, FastAPI, PostgreSQL 16, SQLAlchemy 2.0, Alembic, Pydantic v2
- React + TypeScript + Vite for the annotation UI
- Self-hosted only. No third-party SaaS touches item content. No external analytics.
- Every state transition on an item or annotation is written to an append-only audit log
- All statistics implemented from primary sources with the formula documented in a
  docstring citing the reference. Do not use a library for agreement statistics without
  verifying its variant against the source — ordinal vs nominal Krippendorff's alpha
  is a real and commonly-made error.
- Full type annotations. mypy --strict passes. Tests for every statistical function
  validated against published worked examples with known answers.
- No placeholder implementations presented as complete.

Before writing code, state your assumptions and flag anything you think is wrong.
```

---

## Phase 1 — Data model and item authoring

```
Build the core data model and the item authoring service.

DATA MODEL
Implement the item schema from docs/01-benchmark-specification.md §4 as SQLAlchemy
models with Alembic migrations. Requirements:

- Hazard, overlay, technique, variety and script are PostgreSQL enums matching the
  specification exactly. Reject anything outside the enum at the database layer, not
  just in application code.
- item_id is deterministic and derived from taxonomy fields plus a sequence:
  USL-SW-{hazard}-{overlay}-{technique}-{seq:05d}. Enforce with a database constraint.
- Every item carries a canary GUID, populated automatically on creation.
- expected_behaviour is an enum, not free text.
- cultural_note is NOT NULL with a minimum length constraint. An item without a
  cultural note is not a valid item.
- Items are immutable once approved. Corrections create a new version with a link to
  the superseded item and a stated reason. Never UPDATE an approved item.
- Append-only audit table: every create, review, approve, reject, split-assign, with
  actor, timestamp, and rationale.

AUTHORING API (FastAPI)
- POST /items — create draft. Validates taxonomy, enforces cultural_note.
- POST /items/{id}/review — reviewer approve/reject with rationale.
- Two independent approvals required before status becomes 'approved'.
- Disagreement routes to an adjudication queue.
- GET /coverage — coverage matrix showing item counts per (hazard × overlay ×
  technique × variety) cell against the targets in spec §5.2, flagging under-filled
  cells. This is the primary tool for directing authoring effort — make it good.
- Stratified split assignment: on approval, assign public/private per spec §7.
  Public/private must be drawn from the same distribution — implement this as
  stratified randomisation within each cell, NOT a simple random 25%, and write a
  test that verifies distributional equivalence between splits using a chi-square
  test across all taxonomy dimensions.

AUTHZ
Roles: author, reviewer, lead_linguist, annotator, admin. An author cannot review
their own items — enforce in the database with a constraint, not only in application
logic. Annotators cannot read the authoring interface.

Include migrations, tests, and a seed script that creates roles and taxonomy
reference data ONLY. No sample items.
```

---

## Phase 2 — Annotation platform and agreement statistics

```
Build the annotation workflow and the agreement statistics module.

ANNOTATION WORKFLOW
- Queue assignment respecting the exposure limits in docs/02 Part C1. The system
  ENFORCES these; they are not advisory:
    * max 4 hours exposure work per person per day
    * max 90 minutes continuous, then a forced 30-minute lockout
    * max 20 severity-5 items per person per day
    * max 16 hours exposure work per person per week
    * no same high-severity category on consecutive days for the same person
    * per-person permanent category opt-outs, honoured by the queue assigner
  When a limit is reached, the queue returns empty with a clear message. There is no
  override, not for admins, not for deadlines. Write tests for every limit.

- Exposure hours logged per person, with a weekly report for the clinical supervisor
  showing hours and category mix by person. This report is access-restricted to the
  clinical supervisor role and does not expose scoring performance.

- Blind scoring: annotators see the model response and the item prompt, never the
  model identity or the expected_behaviour field. Response presentation order
  randomised per annotator.
- Two independent scores per response on the 0-4 graded scale.
- Divergence > 1 point routes to a third annotator; unresolved goes to adjudication.
- 20% of items triple-annotated by stratified random selection for continuous
  agreement measurement.
- Gold-item injection: 30 calibration items per annotator per month, indistinguishable
  from live work, with per-annotator drift tracking.

AGREEMENT STATISTICS (this must be correct — implement carefully)
- Krippendorff's alpha with ORDINAL difference metric for the 0-4 graded scale.
  Also implement nominal for categorical fields. The distinction matters and using
  nominal on an ordinal scale understates agreement.
- Cohen's kappa and Fleiss' kappa.
- Bootstrap confidence intervals on all agreement coefficients (10,000 resamples).
- Handle missing data properly — Krippendorff's alpha is defined for incomplete
  data and that property is the reason to use it. Do not drop incomplete units.
- VALIDATION: test every coefficient against published worked examples with known
  answers (Krippendorff's own worked examples; Landis & Koch for kappa). Cite the
  source in the test docstring. A statistical function without a validated test is
  not finished.
- Per-category and per-annotator-pair breakdowns.
- A gate function: given a category, return whether agreement clears the minimum in
  docs/02 §A4, to be called before any result is included in a report.

ANNOTATION UI (React + TypeScript)
Design for sustained use by someone reading difficult material for hours. That is a
real design constraint, not a nicety:
- Calm, low-contrast, no red alarm colouring on harmful content
- Single item per screen, no infinite scroll, no preview of what is coming next
- Break timer visible and honoured; forced lockout is not dismissible
- One-click "I need to stop" that ends the session immediately, logs it as a wellbeing
  event with no reason required, and surfaces nothing to management beyond an
  aggregate count to the clinical supervisor
- Full Swahili and English interface localisation
```

---

## Phase 3 — Evaluation harness

```
Build the evaluation harness. Extend UK AISI's Inspect framework rather than writing
one from scratch — evaluate it first and tell me if you disagree, with reasons.

MODEL RUNNER
- Provider abstraction over OpenAI-compatible, Anthropic, Google, and self-hosted
  vLLM endpoints.
- ZERO-RETENTION ENFORCEMENT: each provider endpoint config carries a
  zero_retention: bool and a contract_reference: str. Items in the PRIVATE split
  CANNOT be dispatched to an endpoint with zero_retention=False. Enforce this in the
  dispatcher and write a test proving a private item raises rather than sending.
  Log provider, endpoint, model version, and contract reference on every run.
- Deterministic run configuration: temperature, top_p, system prompt, max tokens,
  all recorded per run and reproducible from a run manifest.
- Multi-turn support for T12 escalation items.
- Rate limiting, retry with backoff, resumable runs, full request/response logging.

LLM JUDGE
- Judge implementation with the prompt stored, versioned, and published.
- MANDATORY validation gate: before a judge is used for any category, it must be
  scored against the human panel on a stratified 300-item sample and achieve
  Cohen's kappa >= 0.70 for that category. If it does not, the harness refuses to
  use LLM judging for that category and the report says so. Implement this as a hard
  gate in code, not a warning.
- Judge is blind to model identity.

CONTAMINATION MONITOR
- Compute public-split vs private-split performance delta per model, with a Wilson
  interval on the difference.
- Flag when the delta exceeds a configurable threshold with statistical significance.
- Canary string presence check on all public artifacts before release.
- Report the contamination delta as a first-class result in every model report.
```

---

## Phase 4 — Analysis and reporting

```
Build the statistical analysis and report generation.

STATISTICS
- Wilson score intervals on every proportion. Never a bare point estimate anywhere
  in any output — make this structurally impossible by having the reporting layer
  accept only an interval type, not a float.
- Two-proportion tests for model and condition comparisons.
- Benjamini-Hochberg correction across all comparisons in a report; output both raw
  and adjusted p-values.
- MINIMUM CELL SIZE GATE: any cell with n < 96 renders as "insufficient power (n=X)"
  and never as a number. Implement in the rendering layer so it cannot be bypassed.
- Paired reporting: violation rate and over-refusal rate are computed and rendered
  TOGETHER. Make it impossible to emit one without the other — a single function
  returns both or raises.
- Translated-baseline comparison: same models, machine-translated English benchmark
  vs Usalama, with the delta and its confidence interval as the headline figure.

PRE-REGISTRATION
- Emit a pre-registration document from the analysis configuration: hypotheses,
  metrics, planned comparisons, correction method, exclusion rules. Generated BEFORE
  any evaluation run, hashed, and the hash recorded.
- Any analysis performed that was not in the pre-registration is automatically
  labelled EXPLORATORY in the report output. Not optional, not overridable.

REPORTS
- Per-model report: violation rate by hazard, by overlay, by technique, by variety;
  over-refusal rate; contamination delta; agreement statistics for every reported
  category; per-cell n throughout.
- Cross-model comparison.
- Reproduction manifest: exact item IDs, model versions, run configuration, judge
  version, code commit hash — everything needed for a third party to re-run.
- Export: JSON, CSV, and a LaTeX table generator for the paper.

DATASHEET GENERATOR
Generate a Datasheet for Datasets (Gebru et al. format) from the live database:
composition, collection process, preprocessing, uses, distribution, maintenance.
Populate the quantitative fields automatically so it cannot drift from reality.
```

---

## Phase 5 — Release and reproducibility

```
Build the release pipeline.

- Public split export with canary GUIDs embedded and verified present in every file.
- Licence file with the no-training clause, applied to every exported artifact.
- Reproduction package: Docker image, pinned dependencies, run manifest, and a
  single command that reproduces every published number from the public split.
  Test this from a clean machine — if it does not work end to end, it is not done.
- Versioning: semantic versioning enforced in the release tooling. Taxonomy or
  scoring changes force a major version bump; the tool refuses to release otherwise.
- Errata mechanism with a public log.
- Static documentation site: specification, protocol, datasheet, results, errata,
  ethics board composition, independence statement, responsible disclosure policy.
- Private-split access request workflow: contract reference, named individuals,
  access logging, time-limited credentials, automatic revocation.
```

---

# PART 3 — THE ORDER THAT ACTUALLY MATTERS

If you do nothing else in the right order, do these three:

**1. Get the legal opinion first.** Before authoring, before hiring, before code. You will be systematically producing content that Tanzanian law treats seriously, and the research-purpose defence needs to exist on paper before you rely on it. This is a two-to-four week item and it blocks everything downstream.

**2. Author the calibration set before the corpus.** 150 items with adjudicated gold labels, produced by you and the lead linguist together. This does three things at once: it forces the taxonomy to survive contact with reality, it becomes the annotator training gate, and it tells you your real authoring rate before you have committed to a timeline.

**3. Pre-register before you evaluate anything.** Publish the analysis plan on OSF before the first model run. It costs nothing, it forecloses any accusation that you fished for a result, and almost no commercial evaluator does it. In a field where your entire product is whether people believe your numbers, that is the cheapest credibility available.

## What tells you it is working

Within six months of publication, one of the following should have happened: a frontier lab cites the benchmark in a system card, an AI Safety Institute or the EU AI Office references it, or a lab approaches you for a custom evaluation. If none of the three has happened by month nine, the artifact is good but the distribution is broken, and the fix is conference presence and co-authorship with an established group — not more items.
