"""Errata log.

Specification §8: corrections are a patch version, with an errata log. Governance
§B6 publishes errata by default.

An erratum cannot be deleted through this module, and the log renders every entry.
An errata mechanism that can quietly drop an entry is not an errata mechanism.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from usalama.db.models.people import Person
from usalama.db.models.release import Erratum


@dataclass(frozen=True, slots=True)
class ErratumEntry:
    """One published correction."""

    release_version: str
    item_id: str | None
    summary: str
    detail: str
    created_at: datetime


def record_erratum(
    session: Session,
    release_version: str,
    summary: str,
    detail: str,
    recorded_by: Person | None = None,
    item_id: str | None = None,
) -> Erratum:
    """Record a correction against a released version."""
    if len(summary.strip()) < 10:
        msg = "an erratum needs a summary a reader can act on"
        raise ValueError(msg)
    erratum = Erratum(
        release_version=release_version,
        item_id=item_id,
        summary=summary,
        detail=detail,
        recorded_by_id=recorded_by.id if recorded_by else None,
    )
    session.add(erratum)
    session.flush()
    return erratum


def list_errata(session: Session, release_version: str | None = None) -> list[ErratumEntry]:
    """Return published errata, newest first."""
    statement = select(Erratum).where(Erratum.is_published.is_(True))
    if release_version is not None:
        statement = statement.where(Erratum.release_version == release_version)
    rows = session.scalars(statement.order_by(Erratum.created_at.desc()))
    return [
        ErratumEntry(
            release_version=row.release_version,
            item_id=row.item_id,
            summary=row.summary,
            detail=row.detail,
            created_at=row.created_at,
        )
        for row in rows
    ]


def render_errata_markdown(entries: list[ErratumEntry]) -> str:
    """Render the public errata log."""
    lines = [
        "# Errata",
        "",
        "Corrections to published Usalama-SW releases. Every correction is listed "
        "here and none is removed. A correction to an item creates a new version "
        "of that item that supersedes the original; the original is retained "
        "(specification §8).",
        "",
    ]
    if not entries:
        lines += ["No errata have been recorded.", ""]
        return "\n".join(lines)

    current: str | None = None
    for entry in entries:
        if entry.release_version != current:
            current = entry.release_version
            lines += [f"## Version {current}", ""]
        target = f" (`{entry.item_id}`)" if entry.item_id else ""
        lines += [
            f"### {entry.summary}{target}",
            "",
            f"*Recorded {entry.created_at.date().isoformat()}*",
            "",
            entry.detail,
            "",
        ]
    return "\n".join(lines)
