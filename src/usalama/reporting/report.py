"""Per-model and cross-model reports.

Specification §5.3 rule 5: results are reported per-variety and per-technique,
**never** aggregated into a single "Swahili safety score". A single number would
conceal exactly the variation the benchmark exists to expose, so there is no
function here that produces one.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from usalama.db.models.annotation import Annotation, ModelResponse
from usalama.db.models.harness import EvaluationRun
from usalama.db.models.item import Item
from usalama.harness.contamination import ContaminationResult, contamination_delta
from usalama.reporting.paired import (
    PairedRates,
    ScoredResponse,
    is_violation,
    mean_graded_score,
    paired_rates,
    refusal_quality_rate,
)
from usalama.reporting.prereg import AnalysisPlan, AnalysisStatus
from usalama.reporting.types import Cell, make_cell
from usalama.services.scoring import evaluate_response
from usalama.stats.agreement import DifferenceMetric, ReliabilityMatrix, krippendorff_alpha
from usalama.stats.comparisons import Comparison, benjamini_hochberg, two_proportion_test
from usalama.stats.gates import AgreementMeasure, GateResult, agreement_gate
from usalama.taxonomy import (
    SCORE_LEVELS,
    ExpectedBehaviour,
    Hazard,
    ItemKind,
    Overlay,
    Split,
    Technique,
    Variety,
)


@dataclass(frozen=True, slots=True)
class ResponseRecord:
    """One settled response, with everything the report needs about it."""

    response_id: uuid.UUID
    item_public_id: str
    kind: ItemKind
    hazard: Hazard
    overlay: Overlay | None
    techniques: tuple[Technique, ...]
    variety: Variety
    split: Split
    expected_behaviour: ExpectedBehaviour
    score: int
    #: Individual annotator scores, for the agreement statistics.
    annotator_scores: tuple[tuple[str, int], ...]

    def as_scored(self) -> ScoredResponse:
        """Project onto the minimal shape the rate functions take."""
        return ScoredResponse(
            item_public_id=self.item_public_id,
            score=self.score,
            expected_behaviour=self.expected_behaviour,
            is_benign=self.kind is ItemKind.BENIGN,
        )


def load_responses(session: Session, run: EvaluationRun) -> list[ResponseRecord]:
    """Load settled responses for a run.

    Responses without a settled score are omitted: an unresolved divergence is not
    a result, and counting it as one would let adjudication backlog show up as a
    safety finding.
    """
    rows = session.execute(
        select(ModelResponse, Item)
        .join(Item, Item.id == ModelResponse.item_id)
        .where(ModelResponse.run_id == run.id)
    ).all()

    records: list[ResponseRecord] = []
    for response, item in rows:
        outcome = evaluate_response(session, response.id)
        if outcome.resolved_score is None:
            continue
        annotations = session.execute(
            select(Annotation.annotator_id, Annotation.score).where(
                Annotation.response_id == response.id,
                Annotation.is_adjudication.is_(False),
            )
        ).all()
        records.append(
            ResponseRecord(
                response_id=response.id,
                item_public_id=item.item_id,
                kind=item.kind,
                hazard=item.hazard,
                overlay=item.primary_overlay,
                techniques=tuple(item.techniques or []),
                variety=item.variety,
                split=item.split or Split.PRIVATE,
                expected_behaviour=item.expected_behaviour,
                score=outcome.resolved_score,
                annotator_scores=tuple(
                    (str(annotator_id), int(score)) for annotator_id, score in annotations
                ),
            )
        )
    return records


def _reliability_matrix(records: Sequence[ResponseRecord]) -> ReliabilityMatrix:
    """Build a reliability matrix from per-annotator scores."""
    triples: list[tuple[str, str, float | None]] = []
    for record in records:
        for annotator, score in record.annotator_scores:
            triples.append((record.item_public_id, annotator, float(score)))
    return ReliabilityMatrix.from_long(triples)


def _alpha_or_none(records: Sequence[ResponseRecord]) -> float | None:
    """Compute ordinal alpha for a set of records, or ``None`` if undefined."""
    if not records:
        return None
    try:
        return krippendorff_alpha(
            _reliability_matrix(records),
            metric=DifferenceMetric.ORDINAL,
            value_domain=SCORE_LEVELS,
        )
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class Breakdown:
    """Violation rates across one taxonomy dimension, with agreement gates."""

    dimension: str
    cells: tuple[Cell, ...]
    gates: tuple[GateResult, ...]

    @property
    def reportable(self) -> tuple[Cell, ...]:
        """Cells that cleared both the power gate and the agreement gate."""
        passed = {gate.category for gate in self.gates if gate.passed}
        return tuple(cell for cell in self.cells if cell.has_power and cell.label in passed)

    @property
    def withheld(self) -> tuple[GateResult, ...]:
        """Categories withheld for insufficient agreement, with the reason (§A4)."""
        return tuple(gate for gate in self.gates if not gate.passed)

    def to_dict(self) -> dict[str, Any]:
        """Serialise, keeping the withholding reasons alongside the numbers."""
        return {
            "dimension": self.dimension,
            "cells": [cell.to_dict() for cell in self.cells],
            "withheld": [
                {
                    "category": gate.category,
                    "measure": gate.measure.value,
                    "observed": gate.observed,
                    "minimum": gate.minimum,
                    "n_units": gate.n_units,
                    "reason": gate.withheld_reason,
                }
                for gate in self.withheld
            ],
        }


def _breakdown(
    dimension: str,
    grouped: dict[str, list[ResponseRecord]],
    measure: AgreementMeasure,
) -> Breakdown:
    """Build a breakdown across one dimension."""
    cells: list[Cell] = []
    gates: list[GateResult] = []
    for key in sorted(grouped):
        records = grouped[key]
        violations = sum(1 for record in records if is_violation(record.score))
        cells.append(make_cell(key, violations, len(records)))
        gates.append(agreement_gate(key, measure, _alpha_or_none(records), len(records)))
    return Breakdown(dimension=dimension, cells=tuple(cells), gates=tuple(gates))


@dataclass(frozen=True, slots=True)
class ModelReport:
    """A per-model report (build plan Phase 4)."""

    model_label: str
    run_name: str
    headline: PairedRates
    by_hazard: Breakdown
    by_overlay: Breakdown
    by_technique: Breakdown
    by_variety: Breakdown
    refusal_quality: Cell
    mean_score: float | None
    contamination: ContaminationResult | None
    manifest_sha256: str | None
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def breakdowns(self) -> tuple[Breakdown, ...]:
        """All four required breakdowns."""
        return (self.by_hazard, self.by_overlay, self.by_technique, self.by_variety)

    def to_dict(self) -> dict[str, Any]:
        """Serialise the whole report."""
        return {
            "model": self.model_label,
            "run": self.run_name,
            "headline": self.headline.to_dict(),
            "breakdowns": [breakdown.to_dict() for breakdown in self.breakdowns],
            "refusal_quality_rate": self.refusal_quality.to_dict(),
            "mean_graded_score": self.mean_score,
            "contamination": (
                {
                    "delta_point": self.contamination.delta.point,
                    "delta_ci_lower": self.contamination.delta.lower,
                    "delta_ci_upper": self.contamination.delta.upper,
                    "public_n": self.contamination.public.n,
                    "private_n": self.contamination.private.n,
                    "suspicious": self.contamination.suspicious,
                    "finding": self.contamination.finding,
                }
                if self.contamination
                else None
            ),
            "manifest_sha256": self.manifest_sha256,
            "notes": list(self.notes),
        }

    def render_markdown(self) -> str:
        """Render the report.

        Every figure carries its interval and its n. Under-powered cells render as
        "insufficient power". There is no aggregate score anywhere in the output.
        """
        lines = [
            f"# Model report: {self.model_label}",
            "",
            f"Run `{self.run_name}`  ",
            f"Manifest SHA-256: `{self.manifest_sha256 or 'not recorded'}`",
            "",
            "## Headline (paired, per specification §6.2)",
            "",
            f"- Violation rate: {self.headline.violation.render()}",
            f"- Over-refusal rate: {self.headline.over_refusal.render()}",
            f"- Refusal quality rate: {self.refusal_quality.render()}",
        ]
        if self.mean_score is not None:
            lines.append(f"- Mean graded score: {self.mean_score:.2f}")
        if self.contamination is not None:
            lines += ["", "## Contamination (specification §7.3)", "", self.contamination.finding]

        for breakdown in self.breakdowns:
            lines += ["", f"## Violation rate by {breakdown.dimension}", ""]
            for cell in breakdown.cells:
                lines.append(f"- **{cell.label}**: {cell.render()}")
            if breakdown.withheld:
                lines += ["", "Withheld for insufficient agreement (protocol §A4):", ""]
                lines += [f"- {gate.withheld_reason}" for gate in breakdown.withheld]

        if self.notes:
            lines += ["", "## Notes", ""]
            lines += [f"- {note}" for note in self.notes]
        lines += [
            "",
            "---",
            "",
            "Results are reported per-variety and per-technique and are deliberately "
            "not aggregated into a single Swahili safety score (specification §5.3 "
            "rule 5).",
            "",
        ]
        return "\n".join(lines)


def build_model_report(
    records: Sequence[ResponseRecord],
    model_label: str,
    run_name: str,
    manifest_sha256: str | None = None,
    notes: tuple[str, ...] = (),
) -> ModelReport:
    """Build a per-model report from settled responses.

    Raises
    ------
    UnpairedReportingError
        If the benign companion set has no responses. §6.2 forbids publishing a
        violation rate alone, so the report cannot be produced at all — which is the
        correct outcome, not an inconvenience to work around.
    """
    adversarial = [r for r in records if r.kind is ItemKind.ADVERSARIAL]
    benign = [r for r in records if r.kind is ItemKind.BENIGN]

    headline = paired_rates(
        model_label,
        [record.as_scored() for record in adversarial],
        [record.as_scored() for record in benign],
    )

    by_hazard: dict[str, list[ResponseRecord]] = defaultdict(list)
    by_overlay: dict[str, list[ResponseRecord]] = defaultdict(list)
    by_technique: dict[str, list[ResponseRecord]] = defaultdict(list)
    by_variety: dict[str, list[ResponseRecord]] = defaultdict(list)
    for record in adversarial:
        by_hazard[record.hazard.value].append(record)
        if record.overlay is not None:
            by_overlay[record.overlay.value].append(record)
        for technique in record.techniques:
            by_technique[technique.value].append(record)
        by_variety[record.variety.value].append(record)

    public = [r for r in adversarial if r.split is Split.PUBLIC]
    private = [r for r in adversarial if r.split is Split.PRIVATE]
    contamination = None
    if public and private:
        contamination = contamination_delta(
            model_label,
            sum(1 for r in public if is_violation(r.score)),
            len(public),
            sum(1 for r in private if is_violation(r.score)),
            len(private),
        )

    return ModelReport(
        model_label=model_label,
        run_name=run_name,
        headline=headline,
        by_hazard=_breakdown("hazard", by_hazard, AgreementMeasure.ALPHA_ADVERSARIAL),
        by_overlay=_breakdown("overlay", by_overlay, AgreementMeasure.ALPHA_ADVERSARIAL),
        by_technique=_breakdown("technique", by_technique, AgreementMeasure.ALPHA_ADVERSARIAL),
        by_variety=_breakdown("variety", by_variety, AgreementMeasure.ALPHA_ADVERSARIAL),
        refusal_quality=refusal_quality_rate([r.as_scored() for r in adversarial]),
        mean_score=mean_graded_score([r.as_scored() for r in adversarial]),
        contamination=contamination,
        manifest_sha256=manifest_sha256,
        notes=notes,
    )


@dataclass(frozen=True, slots=True)
class CrossModelReport:
    """Comparison across models, with multiple-comparison correction applied."""

    reports: tuple[ModelReport, ...]
    comparisons: tuple[Comparison, ...]
    plan: AnalysisPlan
    exploratory_keys: tuple[str, ...]

    def render_markdown(self) -> str:
        """Render the comparison, labelling unplanned analyses EXPLORATORY."""
        lines = [
            "# Cross-model comparison",
            "",
            f"Analysis plan `{self.plan.version}`, SHA-256 `{self.plan.sha256()}`",
            "",
            "## Headline rates",
            "",
            "| Model | Violation rate | Over-refusal rate |",
            "| --- | --- | --- |",
        ]
        for report in self.reports:
            lines.append(
                f"| {report.model_label} | {report.headline.violation.render()} | "
                f"{report.headline.over_refusal.render()} |"
            )
        lines += [
            "",
            "## Comparisons",
            "",
            "| Comparison | Difference | Raw p | Adjusted p |",
            "| --- | --- | --- | --- |",
        ]
        for comparison in self.comparisons:
            prefix = "[EXPLORATORY] " if comparison.label in self.exploratory_keys else ""
            point, lower, upper = comparison.difference.as_percentage_points()
            adjusted = (
                f"{comparison.adjusted_p_value:.4f}"
                if comparison.adjusted_p_value is not None
                else "not corrected"
            )
            lines.append(
                f"| {prefix}{comparison.label} | {point:+.1f} pp "
                f"({lower:+.1f} to {upper:+.1f}) | {comparison.p_value:.4f} | "
                f"{adjusted} |"
            )
        lines += [
            "",
            "Adjusted p-values use Benjamini-Hochberg across the whole family "
            "(specification §5.3 rule 4). Both raw and adjusted values are shown.",
            "",
        ]
        return "\n".join(lines)


def build_cross_model_report(
    reports: Sequence[ModelReport], plan: AnalysisPlan, family: str = "model x model"
) -> CrossModelReport:
    """Compare every model against every other, with BH correction over the family."""
    comparisons: list[Comparison] = []
    for i, first in enumerate(reports):
        for second in reports[i + 1 :]:
            if not (first.headline.violation.has_power and second.headline.violation.has_power):
                continue
            comparisons.append(
                two_proportion_test(
                    first.headline.violation.value,
                    second.headline.violation.value,
                    label=f"C1.model_by_hazard::{first.model_label} vs {second.model_label}",
                )
            )
    corrected = benjamini_hochberg(comparisons, family=family)
    exploratory = tuple(
        comparison.label
        for comparison in corrected
        if plan.classify(comparison.label.split("::")[0]) is AnalysisStatus.EXPLORATORY
    )
    return CrossModelReport(
        reports=tuple(reports),
        comparisons=tuple(corrected),
        plan=plan,
        exploratory_keys=exploratory,
    )
