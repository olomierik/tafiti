# Usalama-SW platform

Platform for **Usalama-SW**, a natively-authored safety benchmark for Swahili
language models. *Usalama* is Kiswahili for safety.

This repository holds the **platform**: the system that manages human-authored
benchmark content, enforces the worker-protection controls, runs evaluations and
produces reproducible statistics. It does **not** hold the corpus, and it never
generates benchmark content. See [`CLAUDE.md`](CLAUDE.md) for that constraint and
why it is absolute.

## The claim

Substantially all published multilingual safety evaluation is produced by
machine-translating English benchmarks into target languages. That measures
translation fidelity and a model's handling of translationese — not safety in the
target language. Usalama is natively authored by first-language Swahili speakers
resident in East Africa, grounded in harms that manifest in the region, and
annotated by people who can hear register.

## Requirements documents

These are the requirements, not background reading. Code that encodes a number
from them cites the section it came from.

| Document | Contents |
| --- | --- |
| [`docs/01-benchmark-specification.md`](docs/01-benchmark-specification.md) | Taxonomy, item schema, statistical design, scoring, contamination control |
| [`docs/02-protocols-and-governance.md`](docs/02-protocols-and-governance.md) | Annotation protocol, research ethics, worker protection standard |
| [`docs/03-build-plan.md`](docs/03-build-plan.md) | Build plan and phase-by-phase requirements |
| [`docs/adr/`](docs/adr) | Architecture decisions, including the harness choice and one specification discrepancy |

## What the platform enforces

The commitments in those documents are implemented as controls that refuse, not as
guidance that can be read past.

**At the database layer**

- A hazard code outside the taxonomy is rejected by PostgreSQL. The CSAE exclusion
  (specification §2.1) is a property of the schema, not of application code.
- `item_id` is derived from the taxonomy and a per-cell sequence by trigger, with a
  CHECK on the grammar. It cannot disagree with the fields it encodes.
- An approved item cannot be updated or deleted. Corrections create a new item
  carrying `supersedes_item_id` and a stated reason.
- An author cannot review their own item, and an annotator cannot score a response
  to an item they authored. Both are composite foreign keys pinning a denormalised
  author id, so the CHECK cannot be defeated by writing a false value.
- The audit log rejects `UPDATE` and `DELETE`.

**In the queue** (worker protection §C1)

Four hours of exposure work per day, ninety minutes continuous then a
non-dismissible thirty-minute lockout, twenty severity-5 items per day, sixteen
hours per week, no repeat of a high-severity category on consecutive days, and
permanent reason-free category opt-outs. There is **no override** — not for
administrators, not for deadlines — and `tests/test_queue.py` asserts that an
administrator is refused on identical terms to everyone else.

**In the harness**

A private-split item raises before any request is constructed if the endpoint has
no contractual zero-retention guarantee. The test asserts the backend was never
called. LLM judging is refused for any category where judge-versus-panel Cohen's
kappa is below 0.70.

**In the reporting layer**

The rendering layer accepts only interval types, so a bare point estimate cannot be
rendered. Cells below n = 96 render as "insufficient power" in print, JSON and CSV
alike. Violation rate and over-refusal rate are returned by one function that
produces both or raises. Any analysis not in the pre-registration is labelled
`EXPLORATORY` automatically.

## Statistics

Every coefficient is implemented from its primary source and validated against a
published worked example with a known answer:

| Coefficient | Validated against | Value |
| --- | --- | --- |
| Krippendorff's α (nominal / ordinal / interval) | Krippendorff (2011), canonical 3×15 matrix | 0.691 / 0.807 / 0.811 |
| Cohen's κ | Cohen (1960), 2 judges × 3 categories, N = 200 | 0.492 |
| Fleiss' κ | Fleiss (1971), 30 subjects × 6 raters | 0.430 |
| Wilson score interval | Newcombe (1998a) Table I | four intervals, exact |
| Difference interval | Newcombe (1998b) method 10 | 0.0524 to 0.3339 |

α is additionally cross-checked against two independent implementations over 100
randomised matrices with varying missingness. The 0–4 graded scale uses **ordinal**
α: nominal α on an ordinal scale understates agreement, and its difference function
depends on the marginal frequencies of the coincidence matrix rather than on the
distance between scores.

## Getting started

```bash
make install      # create .venv and install with dev extras
make db-up        # start PostgreSQL 16 and create the dev/test databases
make migrate      # alembic upgrade head
make seed         # roles + taxonomy reference data ONLY (never sample items)
make check        # ruff + mypy --strict + pytest
```

Then:

```bash
.venv/bin/usalama serve                    # the API
.venv/bin/usalama coverage                 # what to author next
.venv/bin/usalama report prereg            # emit the pre-registration and its hash
.venv/bin/usalama release check-version 1.1.0
make ui                                    # the annotation interface
```

## Layout

```
src/usalama/
  taxonomy.py       single source of truth for every code in the benchmark
  db/               SQLAlchemy models; the guarantees above live here
  services/         authoring, review, splits, coverage, queue, scoring, wellbeing
  stats/            agreement, intervals, comparisons, bootstrap, gates
  harness/          dispatch gate, providers, judge, contamination, manifests
  reporting/        paired rates, pre-registration, reports, datasheet, export
  release/          versioning, public export, errata, access control, docs site
  api/              FastAPI application
ui/                 React + TypeScript annotation interface
alembic/            migrations, including the integrity triggers
```

## Order of work

The build plan is emphatic about three things, and none of them is code:

1. **Get the legal opinion first**, before authoring, hiring or building. It is a
   two-to-four week item and it blocks everything downstream.
2. **Author the calibration set before the corpus** — 150 items with adjudicated
   gold labels, which forces the taxonomy to survive contact with reality and tells
   you your real authoring rate.
3. **Pre-register before evaluating anything.** `usalama report prereg` emits the
   document and its hash; publish it on OSF before the first model run.

The platform is a supporting tool. The corpus is the asset.

## Licence

Apache 2.0 for the platform and harness (specification §8). The public split is
released separately under CC BY-NC-SA 4.0 with a binding no-training clause.
