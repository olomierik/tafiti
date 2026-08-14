"""Append-only audit log.

Every state transition on an item or an annotation is recorded here. The table
rejects ``UPDATE`` and ``DELETE`` by trigger, so the log is append-only as a
property of the database. Protocol §A5: "the annotation log is an audit artifact
and is retained".
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import ForeignKey, Index, String, Text, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column

from usalama.db.base import Base, pg_enum, utc_now_column, uuid_pk


class AuditAction(StrEnum):
    """Auditable actions."""

    ITEM_CREATE = "item_create"
    ITEM_SUBMIT_FOR_REVIEW = "item_submit_for_review"
    ITEM_REVIEW = "item_review"
    ITEM_APPROVE = "item_approve"
    ITEM_REJECT = "item_reject"
    ITEM_ADJUDICATE = "item_adjudicate"
    ITEM_SPLIT_ASSIGN = "item_split_assign"
    ITEM_SUPERSEDE = "item_supersede"
    ANNOTATION_ASSIGN = "annotation_assign"
    ANNOTATION_SCORE = "annotation_score"
    ANNOTATION_ESCALATE = "annotation_escalate"
    ANNOTATION_ADJUDICATE = "annotation_adjudicate"
    QUEUE_BLOCKED = "queue_blocked"
    SESSION_START = "session_start"
    SESSION_END = "session_end"
    WELLBEING_STOP = "wellbeing_stop"
    EXPOSURE_SUSPEND = "exposure_suspend"
    OPT_OUT_RECORD = "opt_out_record"
    RUN_START = "run_start"
    RUN_DISPATCH_REFUSED = "run_dispatch_refused"
    RUN_COMPLETE = "run_complete"
    JUDGE_VALIDATE = "judge_validate"
    RELEASE_EXPORT = "release_export"
    ACCESS_GRANT = "access_grant"
    ACCESS_REVOKE = "access_revoke"


class AuditEvent(Base):
    """One immutable audit record."""

    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_entity", "entity_type", "entity_id"),
        Index("ix_audit_occurred_at", "occurred_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    occurred_at: Mapped[datetime] = utc_now_column()
    #: Nullable only for actions taken by the system itself (scheduled lockouts,
    #: automatic split assignment). Never nullable for a human action.
    actor_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("people.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_id: Mapped[uuid.UUID | None] = mapped_column(PgUUID(as_uuid=True), nullable=True)
    action: Mapped[AuditAction] = mapped_column(
        pg_enum(AuditAction, "audit_action"), nullable=False
    )
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    #: Structured detail. Never contains item prompt text: the audit log is read by
    #: people who are not cleared for corpus content.
    payload: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
