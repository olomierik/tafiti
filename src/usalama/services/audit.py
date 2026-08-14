"""Audit log writer.

Every state transition on an item or an annotation goes through here. The table is
append-only at the database level, so this module is the only way to add to it and
there is no way to amend it.

The payload deliberately never carries item prompt text. The audit log is read by
people who are not cleared for corpus content — administrators, auditors, the
ethics board — and a log that reproduces the corpus would defeat the access control
on the corpus itself.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from usalama.db.models.audit import AuditAction, AuditEvent

#: Keys that must never appear in an audit payload.
FORBIDDEN_PAYLOAD_KEYS = frozenset(
    {"prompt", "turns", "response_text", "transcript", "cultural_note"}
)


def record(
    session: Session,
    *,
    action: AuditAction,
    entity_type: str,
    entity_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    rationale: str | None = None,
    payload: dict[str, Any] | None = None,
) -> AuditEvent:
    """Append one audit event.

    Raises
    ------
    ValueError
        If the payload contains corpus content. This is a programming error and is
        caught here rather than being written and then discovered by an auditor.
    """
    body = dict(payload or {})
    leaked = FORBIDDEN_PAYLOAD_KEYS.intersection(body)
    if leaked:
        msg = (
            f"audit payload must not carry corpus content; remove {sorted(leaked)}. "
            "The audit log is readable by roles that are not cleared for item text."
        )
        raise ValueError(msg)

    event = AuditEvent(
        action=action,
        entity_type=entity_type,
        entity_id=entity_id,
        actor_id=actor_id,
        rationale=rationale,
        payload=body,
    )
    session.add(event)
    session.flush()
    return event
