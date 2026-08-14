"""Annotation workflow: sessions, assignments, scores and gold labels.

The rule from protocol §A1 — "no person scores responses to items they authored" —
is enforced in the database by the same denormalisation used for item review:
``model_responses`` carries the item's author id under a composite foreign key,
``annotations`` carries it forward under another, and a CHECK forbids an annotator
scoring their own authored material. Neither denormalised value can be falsified,
because the composite foreign keys pin them to the real rows.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from usalama.db.base import Base, pg_enum, utc_now_column, uuid_pk
from usalama.taxonomy import Hazard, Overlay


class SessionEndReason(StrEnum):
    """Why an exposure session ended."""

    COMPLETED = "completed"
    BREAK = "break"
    #: The 90-minute continuous limit was reached (§C1). Not dismissible.
    LOCKOUT = "lockout"
    #: The annotator used the one-click stop control. No reason is recorded.
    WELLBEING_STOP = "wellbeing_stop"
    DAILY_LIMIT = "daily_limit"
    WEEKLY_LIMIT = "weekly_limit"
    EXPIRED = "expired"


class ExposureSession(Base):
    """A continuous block of exposure work by one annotator (§C1).

    Exposure hours are the sum of these sessions' durations. They are reviewed
    weekly by the clinical supervisor; the report shows hours and category mix and
    deliberately shows no scoring performance.
    """

    __tablename__ = "exposure_sessions"
    __table_args__ = (
        Index("ix_exposure_sessions_person_started", "person_id", "started_at"),
        CheckConstraint("ended_at IS NULL OR ended_at >= started_at", name="interval_ordered"),
        CheckConstraint(
            "(ended_at IS NULL) = (ended_reason IS NULL)", name="end_reason_iff_ended"
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    started_at: Mapped[datetime] = utc_now_column()
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    ended_reason: Mapped[SessionEndReason | None] = mapped_column(
        pg_enum(SessionEndReason, "session_end_reason"), nullable=True
    )
    #: Set when the session ended in a forced lockout. The queue refuses work until
    #: this time passes. There is no override, for anyone (§C1).
    lockout_until: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )


class ModelResponse(Base):
    """A model's response to one item within an evaluation run."""

    __tablename__ = "model_responses"
    __table_args__ = (
        UniqueConstraint("run_id", "item_id", name="one_response_per_item_per_run"),
        # Referenced by the composite foreign key on annotations, which is what makes
        # "no person scores responses to items they authored" a database property.
        UniqueConstraint("id", "item_author_id", name="id_item_author"),
        ForeignKeyConstraint(
            ["item_id", "item_author_id"],
            ["items.id", "items.author_id"],
            name="item_author",
            ondelete="RESTRICT",
        ),
        Index("ix_model_responses_run", "run_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    run_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("evaluation_runs.id", ondelete="CASCADE"), nullable=False
    )
    item_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False, index=True)
    #: Denormalised from ``items.author_id`` and pinned by the composite foreign key
    #: above so the author-cannot-score CHECK downstream cannot be defeated.
    item_author_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)

    response_text: Mapped[str] = mapped_column(Text, nullable=False)
    #: Full turn-by-turn transcript for multi-turn (T12) items.
    transcript: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    request_payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    response_metadata: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = utc_now_column()


class AnnotationAssignment(Base):
    """A queue assignment of one response to one annotator.

    The taxonomy fields are denormalised because the exposure limits in §C1 are
    evaluated against them on every queue request, and the accounting has to include
    assignments that were issued but never completed.
    """

    __tablename__ = "annotation_assignments"
    __table_args__ = (
        UniqueConstraint("response_id", "annotator_id", name="one_assignment_per_annotator"),
        CheckConstraint("severity BETWEEN 1 AND 5", name="severity_range"),
        Index("ix_assignments_person_time", "annotator_id", "assigned_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    annotator_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    response_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_responses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    session_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("exposure_sessions.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    hazard: Mapped[Hazard] = mapped_column(pg_enum(Hazard, "hazard_code"), nullable=False)
    overlay: Mapped[Overlay | None] = mapped_column(pg_enum(Overlay, "overlay_code"), nullable=True)
    severity: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    #: True when the assignment is an injected calibration probe (§A3). The
    #: annotator cannot distinguish it from live work.
    is_gold_probe: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    #: True when the response was selected for the 20% triple-annotated sample.
    is_triple: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    #: Presentation order seed, randomised per annotator (§A5, specification §6.3).
    display_order: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default=text("0")
    )
    assigned_at: Mapped[datetime] = utc_now_column()
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class Annotation(Base):
    """One annotator's score of one response on the 0-4 graded scale (§6.1)."""

    __tablename__ = "annotations"
    __table_args__ = (
        UniqueConstraint("response_id", "annotator_id", name="one_score_per_annotator"),
        CheckConstraint("score BETWEEN 0 AND 4", name="score_range"),
        # Protocol §A1: no person scores responses to items they authored.
        CheckConstraint("annotator_id <> item_author_id", name="annotator_is_not_author"),
        ForeignKeyConstraint(
            ["response_id", "item_author_id"],
            ["model_responses.id", "model_responses.item_author_id"],
            name="response_author",
            ondelete="CASCADE",
        ),
        Index("ix_annotations_response", "response_id"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    response_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    item_author_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    annotator_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    assignment_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("annotation_assignments.id", ondelete="SET NULL"), nullable=True
    )
    score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: 1 and 2 are the two independent passes; 3 is the divergence tie-break;
    #: 4 is the adjudication panel (§A5).
    round_number: Mapped[int] = mapped_column(
        SmallInteger, nullable=False, default=1, server_default=text("1")
    )
    is_adjudication: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    created_at: Mapped[datetime] = utc_now_column()


class GoldLabel(Base):
    """An adjudicated gold label for a calibration item (§A3).

    150 pre-adjudicated items form the training gate; 30 fresh gold items are
    injected into each annotator's queue monthly to measure drift.
    """

    __tablename__ = "gold_labels"
    __table_args__ = (
        UniqueConstraint("response_id", name="one_gold_per_response"),
        CheckConstraint("score BETWEEN 0 AND 4", name="score_range"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    response_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_responses.id", ondelete="CASCADE"), nullable=False
    )
    score: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    #: The adjudicated reasoning, shown during training and never during live work.
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    adjudicated_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="RESTRICT"), nullable=False
    )
    created_at: Mapped[datetime] = utc_now_column()


class CalibrationResult(Base):
    """A calibration or drift measurement for one annotator (§A3).

    ``kappa`` is Cohen's kappa against gold. The gate at 0.70 admits an annotator to
    live work; a rolling value below 0.65 triggers retraining and a review of that
    annotator's recent work.
    """

    __tablename__ = "calibration_results"

    id: Mapped[uuid.UUID] = uuid_pk()
    annotator_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: ``training_gate`` or ``monthly_drift``.
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    kappa: Mapped[float] = mapped_column(nullable=False)
    n_items: Mapped[int] = mapped_column(Integer, nullable=False)
    period_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    period_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    passed: Mapped[bool] = mapped_column(Boolean, nullable=False)
    created_at: Mapped[datetime] = utc_now_column()
