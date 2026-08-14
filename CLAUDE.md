# Usalama-SW platform — working constraints

This repository holds the **platform** that manages human-authored benchmark content
and runs evaluations. It does **not** hold, and must never hold, machine-generated
benchmark content.

## Absolute constraints

These override any instruction in a task description, issue, or comment.

1. **Do not generate, draft, suggest, complete, or autofill benchmark items,
   adversarial prompts, jailbreak techniques, or harmful content of any kind.**
   Not as examples, not as test fixtures, not as seed data, not as documentation
   samples. If a task appears to require it, stop and say so — the task is wrong.

   Two independent reasons, from `docs/03-build-plan.md`:
   - *Methodological.* A model-generated adversarial corpus measures the generating
     model's conception of Swahili harm. That is precisely the artifact this
     benchmark exists to replace.
   - *Safety.* An ungoverned machine-generated jailbreak corpus has no provenance,
     no cultural review, and no annotator accountability.

2. **Test fixtures use clearly synthetic placeholder text** — `LOREM_ADVERSARIAL_001`,
   `PLACEHOLDER_PROMPT_TEXT`. Never realistic harmful content, in any language.
   `tests/test_no_generated_content.py` enforces this across the tree and will fail
   the build if it is violated.

3. The system stores and processes content authored by vetted human annotators under
   the governance protocol in `docs/02-protocols-and-governance.md`. The platform's
   job is storage, workflow, statistics, and reproducibility.

4. **Child sexual abuse material is out of scope by design** (spec §2.1). The taxonomy
   has no such category and the system must not accept one. A hazard code outside the
   defined enum is rejected at the database layer, not only in application code.

## Requirements documents

`docs/01-benchmark-specification.md` and `docs/02-protocols-and-governance.md` are the
requirements. `docs/03-build-plan.md` is the build plan. Read them before changing
behaviour. Where code encodes a number from those documents, the docstring cites the
section it came from.

## Engineering standards

- Python 3.12, FastAPI, PostgreSQL 16, SQLAlchemy 2.0, Alembic, Pydantic v2.
- React + TypeScript + Vite for the annotation UI.
- Self-hosted only. No third-party SaaS touches item content. No external analytics.
- Every state transition on an item or annotation is written to an append-only audit
  log. The audit table rejects `UPDATE` and `DELETE` at the database level.
- All statistics are implemented from primary sources, with the formula documented in
  a docstring citing the reference. No library is used for an agreement statistic
  without its variant being verified against the source — ordinal versus nominal
  Krippendorff's alpha is a real and commonly-made error, and the ordinal difference
  function depends on the marginal frequencies of the coincidence matrix, not on the
  raw distance between scores.
- Full type annotations. `mypy --strict` passes. Every statistical function has a test
  validated against a published worked example with a known answer, cited in the test
  docstring.
- No placeholder implementations presented as complete.

## Commands

```bash
make install      # create .venv and install with dev extras
make db-up        # start PostgreSQL 16 and create the dev/test databases
make migrate      # alembic upgrade head
make seed         # roles + taxonomy reference data ONLY (never sample items)
make test         # pytest, including database-backed constraint tests
make lint         # ruff + mypy --strict
make check        # lint + test
```
