# ADR 0001 — Evaluation harness: extend Inspect, with the dispatch gate above it

**Status:** accepted
**Date:** 2026-08-14
**Context:** build plan Phase 3 — *"Extend UK AISI's Inspect framework rather than
writing one from scratch — evaluate it first and tell me if you disagree, with
reasons."*

## Decision

Adopt `inspect-ai` as the **execution backend**, behind a thin adapter, and keep
the zero-retention dispatch gate, the item selection, the run manifest and the
judge validation gate in this codebase, **above** that boundary.

I agree with the instruction to use Inspect and am not writing a runner from
scratch. I disagree with one implication of it, which is set out below.

## Evaluation of Inspect

Evaluated `inspect-ai` 0.3.258 (Apache-2.0, actively maintained, Python >= 3.10).

What it gives us that we would otherwise build:

| Requirement (Phase 3) | Inspect provides |
|---|---|
| Provider abstraction over OpenAI-compatible, Anthropic, Google, vLLM | `inspect_ai.model.Model` / `ModelAPI`, with all four provider families supported |
| Deterministic run configuration | `GenerateConfig` (temperature, top_p, max_tokens, seed), serialised into the eval log |
| Multi-turn support for T12 escalation | `ChatMessage` sequences and solver chaining |
| Rate limiting, retry with backoff | built into the model layer |
| Resumable runs, full request/response logging | the `.eval` log format, with `eval-retry` |
| Scoring scaffolding for the LLM judge | `Scorer` / `model_graded_*` |

Reimplementing that is several weeks of work with no research value, and Inspect
is the framework an AI Safety Institute already reads fluently — which matters for
this project's distribution, not only its engineering. Adopting it is clearly
right.

## Where I disagree, and what this codebase does instead

**The zero-retention gate must not live inside a third-party provider layer.**

Specification §7.5 and governance §B3 commit the project to: *the private split is
only ever sent to endpoints with contractual zero-retention and no-training
guarantees.* If that check is implemented as an Inspect solver, a scorer, or a
provider subclass, then it is enforced by a component whose job is to send data to
model APIs, and it can be bypassed by any code path that constructs a `Task`
differently, by a future Inspect release that reorganises its dispatch, or by
someone running `inspect eval` directly against a dataset file.

The failure mode is not a crash. It is a private item silently reaching a
retention-enabled endpoint, discovered — if ever — months later. The corpus is
then permanently compromised, because §7 is right that a leaked benchmark is
worthless forever.

So the gate is a hard boundary in `usalama.harness.dispatch`, upstream of Inspect:

- Items are drawn from the database, never from a file an operator can hand to
  `inspect eval`.
- `assert_dispatchable()` raises `ZeroRetentionViolation` before any request is
  constructed, and the test suite proves a private item raises rather than sending.
- The endpoint's `zero_retention` flag and `contract_reference` are **copied onto
  the run row** at dispatch time, so editing the endpoint later cannot rewrite the
  history of what a past run was permitted to send.
- Inspect is handed only the items that have already cleared the gate.

The same reasoning applies to the judge validation gate (§6.3: *if kappa < 0.7 for
a category, LLM judging is not used for that category*). Inspect will happily score
anything you ask it to; the refusal has to be ours.

## Consequences

- `inspect-ai` is an **optional** dependency (`pip install usalama[inspect]`).
  `usalama.harness.inspect_backend` adapts to it when present.
- A small built-in HTTP backend covers the same four provider families for
  installations that do not want the dependency, and for the test suite, which must
  run without network access. Both backends sit behind `ModelBackend`, and both are
  reached only through the gated dispatcher.
- Because the gate is ours, it is tested against our own threat model rather than
  against Inspect's. `tests/test_dispatch.py` is the file to read.
- If Inspect changes its provider API, the blast radius is one adapter module. If it
  changed its dispatch semantics and we had put the gate inside it, the blast radius
  would be the project's central safety commitment.
