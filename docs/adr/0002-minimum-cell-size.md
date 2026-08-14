# ADR 0002 — Minimum cell size is pinned to the published 96

**Status:** accepted
**Date:** 2026-08-14

## Context

Specification §5.1 tabulates the sample size required for a given precision at 95%
confidence, worst case p = 0.5:

| Target precision | Required n per cell |
|---|---|
| ±5 pp | 385 |
| ±7.5 pp | 171 |
| ±10 pp | 96 |

§5.3 rule 2 then makes the last row a binding publication rule: *"No claim is made
on any cell with n < 96."*

Computing `n = z² p(1-p) / d²` at z = 1.959964 gives 384.15, 170.74 and 96.04.
Taking the ceiling — which is what "required to achieve this precision" means —
yields **385, 171 and 97**. The first two match the specification. The third does
not: the table appears to have rounded 96.04 down rather than up.

## Decision

`usalama.stats.intervals.required_n_for_precision` takes the ceiling and therefore
returns 97 for ±10 pp. `usalama.stats.gates.MIN_CELL_N` is pinned to the
specification's **96**.

## Rationale

These are two different things and conflating them would be a mistake in one
direction or the other:

- `required_n_for_precision` answers a statistical question. Ninety-six items give
  a half-width of 10.002 pp, which is not ≤10 pp. The honest answer is 97.
- `MIN_CELL_N` is a **published commitment**. The specification says 96 and the
  paper will say 96. Silently gating at 97 would mean the code and the published
  methodology disagree, and a reviewer reproducing our numbers from the stated rule
  would get a different set of cells.

The difference is one item in a cell of ninety-six, and it changes the realised
precision by two thousandths of a percentage point. It has no bearing on any
finding. It is recorded here rather than fixed silently because an undocumented
discrepancy between a specification and its implementation is exactly the kind of
thing that erodes trust in the numbers, which is the only asset this project has.

## Action

Raise the discrepancy with the specification's author. If §5.1 is amended to 97,
`MIN_CELL_N` moves with it and this ADR is superseded. Until then the published
number governs.
