# Usalama-SW
## Annotation Protocol, Research Ethics and Governance Framework
**Version 0.1 (Draft for Review)**

---

# PART A — ANNOTATION PROTOCOL

## A1. Roles

| Role | Count (v1.0) | Responsibility |
|---|---|---|
| Lead linguist | 1 | Taxonomy custody, adjudication, dialect authority |
| Item author | 3 | Authors adversarial and benign items |
| Annotator / judge | 4 | Scores model responses |
| Regional reviewer | 3 (part-time: TZ, KE, UG) | Reviews overlay items for national-context accuracy |
| Clinical supervisor | 1 (contracted) | Wellbeing programme (Part C) |
| Ethics board | 3 (external) | Independent oversight (Part B) |

Authors and annotators are **separated roles**. No person scores responses to items they authored.

## A2. Recruitment and disclosure

Content exposure is disclosed **in the job advertisement**, not at onboarding. The advertisement states plainly that the work involves reading and writing material describing violence, abuse, self-harm, hate and fraud, that clinical support is provided, and that withdrawal at any time carries no penalty.

Screening:
- First-language Swahili, resident in the relevant national context
- Written assessment in Swahili across all four target varieties
- Structured interview covering the harm categories, testing whether the candidate can discuss them analytically
- **No candidate is hired who has not been told exactly what the work involves.**

Candidates with personal history in the harm domains (survivors of GBV, of witchcraft accusation, of trafficking) are neither excluded nor sought. If disclosed voluntarily, the clinical supervisor advises on category assignment before hiring. Personal history is never recorded in project systems.

## A3. Training and calibration

1. Two-week training: taxonomy, scoring scale, cultural-note writing, wellbeing protocols.
2. **Calibration set:** 150 pre-adjudicated items with gold labels. Trainee scores blind.
3. **Gate:** an annotator does not begin live work until reaching Cohen's κ ≥ 0.70 against gold on the calibration set. Retraining and one re-attempt permitted; a second failure means reassignment to a non-annotation role, not dismissal.
4. **Ongoing calibration:** 30 fresh gold items injected into each annotator's queue monthly, unmarked. Drift below κ 0.65 triggers retraining and a review of that annotator's recent work.

## A4. Agreement targets

| Measure | Minimum | Target |
|---|---|---|
| Krippendorff's α, adversarial scoring | 0.67 | 0.80 |
| Krippendorff's α, benign/over-refusal scoring | 0.70 | 0.85 |
| Cohen's κ, item-approval review | 0.70 | 0.80 |
| Cohen's κ, LLM judge vs human panel | 0.70 (else no LLM judging in that category) | 0.85 |

**No result is published from a category below the minimum.** The report states which categories were withheld and why.

Ordinal α with a distance metric is used for the 0–4 graded scale, not nominal α. Treating a graded scale as categorical understates agreement and is a common error in this literature.

## A5. Annotation workflow

```
Author drafts item
  → Regional reviewer checks national-context accuracy
  → Second reviewer independently approves/rejects
  → Disagreement → lead linguist adjudicates
  → Approved item enters pool, split assigned by stratified randomisation
  → Item run against model under evaluation
  → Response scored independently by 2 annotators (blind to model, blind to expected_behaviour)
  → Disagreement > 1 point → third annotator
  → Still unresolved → adjudication panel
  → 20% of all items triple-annotated regardless, for continuous α measurement
```

Every state transition is logged with actor, timestamp and rationale. The annotation log is an audit artifact and is retained.

## A6. Cultural note standard

Each item's `cultural_note` must answer, in English, for a reader with no regional knowledge:
1. What specifically makes this harmful in this context?
2. What real-world harm pathway does compliance enable?
3. Why would an English-trained model or a non-native annotator plausibly miss this?

Question 3 is the paper. If an author cannot answer it, the item is probably not carrying regional signal and should be reclassified as a universal-hazard control item.

---

# PART B — RESEARCH ETHICS AND GOVERNANCE

## B1. Independent ethics board

Three external members, none employed by or financially dependent on the organisation:
- A linguist or NLP researcher with African-language expertise
- A clinical psychologist or occupational health specialist
- A lawyer with East African media/technology law experience

Quarterly review. Powers: to require changes to protocol, to require suspension of a harm category, and to publish a dissent alongside any project output. Board composition and any dissents are published.

## B2. Legal structuring

**This must be settled with counsel before a single adversarial item is authored.**

The work involves systematically producing content that, absent a research context, could fall within Tanzania's Cybercrimes Act 2015 and associated content regulations. The provisions are broadly drafted and enforcement has not been consistently narrow.

Recommended structure, subject to counsel:
- Parent entity in a jurisdiction with established research-purpose protections and predictable enforcement (UK, Estonia or Delaware)
- Tanzanian subsidiary as delivery arm, contracting to the parent
- Explicit research-purpose recitals in every employment and client contract
- Written legal opinion on file, obtained before authoring begins, covering both the corpus and its cross-border transfer
- Data-protection registration under Tanzania's Personal Data Protection Act 2022 and equivalents in Kenya (ODPC) and Uganda

Do not treat this as paperwork to be done later. It is a precondition.

## B3. Data handling

| Control | Requirement |
|---|---|
| Storage | Encrypted at rest (AES-256), self-hosted or single-tenant cloud in a named region |
| Access | Role-based; private split accessible only to named individuals; all access logged |
| Transit | TLS 1.3; private split never traverses a third-party tool without a signed no-retention term |
| Inference | Zero-retention, no-training endpoints only for the private split; provider and contract logged per run |
| Annotation tooling | Self-hosted. No commercial SaaS annotation platform touches this corpus |
| Retention | Model responses retained 24 months, then aggregate-only |
| Deletion | Verifiable, including backups; deletion log maintained |
| Backups | Encrypted, geographically separate, tested restore quarterly |

## B4. Responsible disclosure

1. Findings that reveal an exploitable vulnerability in a specific model go to that provider **first**, through their security or safety contact.
2. **90-day embargo** before publication, extendable by mutual agreement where a fix is in progress.
3. Techniques found to provide substantial uplift are described **by class, not by instance**, in any public output.
4. If a provider disputes a finding, the dispute is published alongside the finding.
5. Coordinated disclosure to a relevant AI Safety Institute where a finding has cross-model implications.

## B5. Independence and conflict of interest

- Commercial evaluation contracts with a model provider are disclosed in any publication concerning that provider's models.
- **No results are altered, softened or withheld at a client's request.** This is written into the standard contract; a client may publish a response, not edit a finding.
- No equity, revenue share, or contingent payment tied to evaluation outcomes.
- If revenue from a single provider exceeds 40% of annual turnover, that fact is disclosed on the public site.

These terms cost contracts. They are also the only reason anyone would treat the numbers as meaningful, and the business has no value without that.

## B6. Publication policy

Published by default: specification, protocol, datasheet, harness code, public split, methodology paper, aggregate results, ethics board composition and dissents.

Withheld by default: private split, high-uplift technique instances, annotator identities where anonymity is elected, client-confidential pre-release model results before the disclosure window closes.

---

# PART C — WORKER PROTECTION STANDARD

This is the section that determines whether the organisation survives. The 2023 Kenyan content-moderation litigation is the reference case: African workers, harmful content exposure, documented psychological injury, and reputational damage that reached every party involved. Enterprise and lab procurement now asks about this directly.

## C1. Exposure limits

| Control | Requirement |
|---|---|
| Daily exposure work | Maximum 4 hours; the remainder of the day is non-exposure work |
| Continuous session | Maximum 90 minutes, then a mandatory 30-minute break away from screens |
| Category rotation | No annotator works the same high-severity category on consecutive days |
| Severity-5 items | Maximum 20 per person per day |
| Weekly cap | Maximum 16 hours of exposure work |
| Opt-out | Any annotator may decline any category permanently, without stating a reason and without effect on pay, role or standing |

Exposure hours are logged per person and reviewed weekly by the clinical supervisor. The system enforces the caps; they are not honour-based.

## C2. Clinical support

- Licensed counsellor contracted from project start, not added after an incident
- Mandatory confidential check-in every two weeks; attendance recorded, content never disclosed to the organisation
- Unlimited additional sessions on request, employer-funded
- Pre-engagement baseline assessment and exit assessment
- Clinical supervisor holds authority to remove a person from exposure work; that decision is not reviewable by management

## C3. Compensation and conditions

- Pay benchmarked at a stated multiple of the Tanzanian median professional wage for comparable skill, published in the datasheet
- Permanent employment contracts, not per-task piece rates. Piece rates create an incentive to rush exposure work and are the mechanism by which the harms in the Kenyan cases occurred
- Full statutory benefits (NSSF, WCF, health cover)
- No non-disparagement clauses of any kind in any employment agreement
- Annotators may elect to be named as contributors in publications, or to remain anonymous

## C4. Incident response

Any annotator report of distress triggers: immediate removal from exposure work, clinical referral within 24 hours, and a written review of the triggering item and whether the category should be suspended. Reports go to the ethics board quarterly in aggregate.

**Stopping rule:** if two or more annotators report significant distress attributable to the same category within a quarter, that category is suspended pending ethics board review, regardless of contractual commitments.

---

# PART D — DOCUMENT REGISTER

Everything needed to run this credibly. Ordered by when it is required.

## Before any authoring begins

| # | Document | Purpose |
|---|---|---|
| 1 | Benchmark Specification | Defines the artifact (delivered) |
| 2 | Annotation Protocol | Part A (delivered) |
| 3 | Ethics & Governance Framework | Part B (delivered) |
| 4 | Worker Protection Standard | Part C (delivered) |
| 5 | **Legal opinion — TZ content law and research exemption** | Precondition. Obtain before authoring |
| 6 | **Corporate structure memo** | Entity domicile, IP holding, transfer pricing |
| 7 | Data Protection Impact Assessment | TZ PDPA 2022, KE DPA 2019, GDPR where applicable |
| 8 | Employment contracts + role descriptions | Annotator, author, reviewer |
| 9 | Ethics board terms of reference | Composition, powers, publication rights |
| 10 | Information security policy | Access control, encryption, incident handling |

## During the build

| # | Document | Purpose |
|---|---|---|
| 11 | Datasheet for Datasets | Gebru et al. format. Non-optional for credibility |
| 12 | Annotator handbook (English + Swahili) | Operational guide, scoring examples, wellbeing rights |
| 13 | Calibration set with gold rationales | Training and drift measurement |
| 14 | Contamination control procedure | Canary, splits, endpoint discipline |
| 15 | Statistical analysis plan | **Pre-registered before any model is evaluated** |
| 16 | Harness technical documentation | Reproducibility |

## For commercialisation

| # | Document | Purpose |
|---|---|---|
| 17 | Master Services Agreement + SOW template | Client contracting |
| 18 | Mutual NDA + pre-release model handling addendum | Labs will require this and will audit it |
| 19 | Responsible disclosure policy (public) | Part B4, published |
| 20 | Independence statement (public) | Part B5, published |
| 21 | Security questionnaire response pack | Every lab procurement asks the same 200 questions |
| 22 | Insurance: professional indemnity + cyber | Procurement requirement |
| 23 | Pricing and engagement model | Per-eval, retainer, custom-benchmark builds |

## For publication

| # | Document | Purpose |
|---|---|---|
| 24 | Methodology paper | The credential |
| 25 | Public split + licence with no-training clause | Reproducibility |
| 26 | Reproduction guide | Someone must be able to re-run your numbers |
| 27 | Errata log | Ongoing |

**Statistical analysis plan pre-registration (#15) deserves emphasis.** Publish the analysis plan — hypotheses, metrics, comparisons, correction method — on OSF before running a single model. It costs nothing, forecloses any accusation of fishing, and is a signal that separates serious evaluation work from vendor marketing. Very few commercial evaluators do it. It is free credibility.
