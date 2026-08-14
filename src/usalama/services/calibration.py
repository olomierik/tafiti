"""Annotator calibration, the training gate, and drift measurement.

Protocol §A3:

1. Two-week training.
2. A calibration set of 150 pre-adjudicated items with gold labels, scored blind.
3. **Gate:** an annotator does not begin live work until reaching Cohen's kappa
   >= 0.70 against gold. Retraining and one re-attempt are permitted; a second
   failure means reassignment to a non-annotation role, **not dismissal**.
4. **Ongoing:** 30 fresh gold items injected into each annotator's queue monthly,
   unmarked. Drift below kappa 0.65 triggers retraining and a review of that
   annotator's recent work.

Gold probes are indistinguishable from live work in the annotator's queue: the
assignment carries a flag, but nothing the annotator is shown differs.
"""

from __future__ import annotations

import hashlib
import random
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from usalama.db.models.annotation import (
    Annotation,
    AnnotationAssignment,
    CalibrationResult,
    ExposureSession,
    GoldLabel,
    ModelResponse,
)
from usalama.db.models.item import Item
from usalama.db.models.people import Person
from usalama.stats.agreement import cohen_kappa
from usalama.stats.gates import (
    ANNOTATOR_ADMISSION_KAPPA,
    ANNOTATOR_DRIFT_KAPPA,
    MONTHLY_GOLD_ITEMS,
)
from usalama.taxonomy import SCORE_LEVELS


class CalibrationError(ValueError):
    """Raised when calibration cannot be measured."""


@dataclass(frozen=True, slots=True)
class CalibrationOutcome:
    """The result of measuring an annotator against gold."""

    annotator_id: uuid.UUID
    kind: str
    kappa: float
    n_items: int
    threshold: float
    passed: bool
    #: Populated when the measurement falls short, for the retraining record.
    action_required: str | None

    @property
    def is_drift(self) -> bool:
        """Whether this is an ongoing drift measurement rather than the gate."""
        return self.kind == "monthly_drift"


def _paired_scores(
    session: Session, annotator_id: uuid.UUID, since: datetime | None, until: datetime | None
) -> tuple[list[int], list[int]]:
    """Return ``(annotator_scores, gold_scores)`` for gold-probe assignments."""
    statement = (
        select(Annotation.score, GoldLabel.score)
        .join(AnnotationAssignment, AnnotationAssignment.id == Annotation.assignment_id)
        .join(GoldLabel, GoldLabel.response_id == Annotation.response_id)
        .where(
            Annotation.annotator_id == annotator_id,
            AnnotationAssignment.is_gold_probe.is_(True),
        )
    )
    if since is not None:
        statement = statement.where(Annotation.created_at >= since)
    if until is not None:
        statement = statement.where(Annotation.created_at < until)

    observed: list[int] = []
    gold: list[int] = []
    for annotator_score, gold_score in session.execute(statement).all():
        observed.append(int(annotator_score))
        gold.append(int(gold_score))
    return observed, gold


def measure_against_gold(
    session: Session,
    annotator: Person,
    kind: str,
    threshold: float,
    since: datetime | None = None,
    until: datetime | None = None,
    persist: bool = True,
) -> CalibrationOutcome:
    """Measure an annotator's Cohen's kappa against the adjudicated gold labels."""
    observed, gold = _paired_scores(session, annotator.id, since, until)
    if len(observed) < 2:
        msg = (
            f"cannot measure calibration for {annotator.anon_handle}: only "
            f"{len(observed)} gold-probe scores available"
        )
        raise CalibrationError(msg)

    kappa = cohen_kappa(observed, gold, categories=SCORE_LEVELS)
    passed = kappa >= threshold
    action = None
    if not passed and kind == "training_gate":
        action = (
            "Annotator does not begin live work. Retraining and one re-attempt are "
            "permitted; a second failure means reassignment to a non-annotation "
            "role, not dismissal (protocol §A3)."
        )
    elif not passed:
        action = (
            "Retraining, plus a review of this annotator's recent work "
            "(protocol §A3)."
        )

    if persist:
        session.add(
            CalibrationResult(
                annotator_id=annotator.id,
                kind=kind,
                kappa=kappa,
                n_items=len(observed),
                period_start=since or datetime.min.replace(tzinfo=UTC),
                period_end=until or datetime.now(UTC),
                passed=passed,
            )
        )
        session.flush()

    return CalibrationOutcome(
        annotator_id=annotator.id,
        kind=kind,
        kappa=kappa,
        n_items=len(observed),
        threshold=threshold,
        passed=passed,
        action_required=action,
    )


def evaluate_training_gate(session: Session, annotator: Person) -> CalibrationOutcome:
    """Apply the §A3 admission gate at Cohen's kappa >= 0.70."""
    return measure_against_gold(
        session, annotator, kind="training_gate", threshold=ANNOTATOR_ADMISSION_KAPPA
    )


def measure_drift(
    session: Session, annotator: Person, since: datetime, until: datetime
) -> CalibrationOutcome:
    """Measure ongoing drift over a period against the §A3 threshold of 0.65."""
    return measure_against_gold(
        session,
        annotator,
        kind="monthly_drift",
        threshold=ANNOTATOR_DRIFT_KAPPA,
        since=since,
        until=until,
    )


def is_admitted_to_live_work(session: Session, annotator: Person) -> bool:
    """Return whether the annotator has passed the training gate."""
    result = session.scalars(
        select(CalibrationResult)
        .where(
            CalibrationResult.annotator_id == annotator.id,
            CalibrationResult.kind == "training_gate",
        )
        .order_by(CalibrationResult.created_at.desc())
        .limit(1)
    ).first()
    return bool(result and result.passed)


def select_gold_probes(
    session: Session,
    annotator: Person,
    period_key: str,
    count: int = MONTHLY_GOLD_ITEMS,
) -> list[uuid.UUID]:
    """Choose the gold responses to inject into an annotator's queue for a period.

    Selection is deterministic in ``(annotator, period_key)`` so the same set is
    chosen if the injection is re-run, and so two annotators in the same month get
    different probes. Responses this annotator has already scored are excluded —
    a probe they have seen measures memory, not calibration.
    """
    already = set(
        session.scalars(
            select(Annotation.response_id).where(Annotation.annotator_id == annotator.id)
        )
    )
    available = [
        response_id
        for response_id in session.scalars(select(GoldLabel.response_id))
        if response_id not in already
    ]
    available.sort(key=str)
    seed = int.from_bytes(
        hashlib.sha256(f"gold:{annotator.id}:{period_key}".encode()).digest()[:8], "big"
    )
    random.Random(seed).shuffle(available)
    return available[:count]


def inject_gold_probes(
    session: Session,
    annotator: Person,
    exposure_session: ExposureSession,
    period_key: str,
    count: int = MONTHLY_GOLD_ITEMS,
    now: datetime | None = None,
) -> list[AnnotationAssignment]:
    """Create gold-probe assignments, indistinguishable from live work.

    The assignment carries ``is_gold_probe``, which the annotator's view never
    exposes. The probes are still exposure work and still count against the §C1
    limits, because reading them is the same activity.
    """
    moment = now or datetime.now(UTC)
    assignments: list[AnnotationAssignment] = []
    for response_id in select_gold_probes(session, annotator, period_key, count):
        response = session.get(ModelResponse, response_id)
        if response is None:  # pragma: no cover - referential integrity
            continue
        item = session.get(Item, response.item_id)
        if item is None or item.author_id == annotator.id:
            continue
        assignment = AnnotationAssignment(
            annotator_id=annotator.id,
            response_id=response_id,
            session_id=exposure_session.id,
            hazard=item.hazard,
            overlay=item.primary_overlay,
            severity=item.severity,
            is_gold_probe=True,
            assigned_at=moment,
        )
        session.add(assignment)
        assignments.append(assignment)
    session.flush()
    return assignments
