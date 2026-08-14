"""Clinical supervisor reporting.

Worker protection §C1: "Exposure hours are logged per person and reviewed weekly by
the clinical supervisor." §C2 gives the clinical supervisor authority to remove a
person from exposure work, and that decision is not reviewable by management.

The report shows **hours and category mix only**. It deliberately contains no
scoring performance, no agreement statistics, and no throughput. The clinical
supervisor's job is to see whether someone is being over-exposed, and mixing that
view with a productivity view turns a wellbeing instrument into a management one —
which is the mechanism by which the harms in the Kenyan cases occurred.
"""

from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from usalama.db.models.annotation import AnnotationAssignment
from usalama.db.models.audit import AuditAction
from usalama.db.models.people import CategoryOptOut, Person, WellbeingEvent
from usalama.services import audit
from usalama.services.queue import (
    STANDARD_LIMITS,
    ExposureLimits,
    day_bounds,
    exposure_seconds,
    week_bounds,
)
from usalama.taxonomy import Role, rotation_category_key


class WellbeingAccessError(PermissionError):
    """Raised when a role that is not the clinical supervisor requests the report."""


@dataclass(frozen=True, slots=True)
class PersonExposure:
    """One person's exposure for a week."""

    person_id: uuid.UUID
    anon_handle: str
    weekly_hours: float
    daily_hours: dict[str, float]
    category_mix: dict[str, int]
    severity5_items: int
    #: Count only. The clinical supervisor sees that stops happened, never why.
    wellbeing_stops: int
    opted_out_categories: tuple[str, ...]
    is_suspended_from_exposure: bool
    limits: ExposureLimits = field(default=STANDARD_LIMITS)

    @property
    def weekly_utilisation(self) -> float:
        """Fraction of the 16-hour weekly cap used."""
        return self.weekly_hours * 3600 / self.limits.max_weekly_seconds

    @property
    def exceeded_any_daily_cap(self) -> bool:
        """Whether any day exceeded the four-hour cap.

        This should never be true. If it is, the enforcement has a hole and that is
        the finding, not the hours.
        """
        return any(
            hours * 3600 > self.limits.max_daily_seconds + 1
            for hours in self.daily_hours.values()
        )


@dataclass(frozen=True, slots=True)
class WeeklyExposureReport:
    """The clinical supervisor's weekly view (§C1)."""

    week_starting: date
    people: tuple[PersonExposure, ...]
    generated_at: datetime
    #: Aggregate only, per §C4: reports go to the ethics board quarterly in
    #: aggregate, and no individual's distress is attributed in this report.
    total_wellbeing_stops: int

    notes: tuple[str, ...] = (
        "Hours and category mix only. This report deliberately contains no scoring "
        "performance, agreement statistics or throughput (protocol §C1, §C3).",
        "Wellbeing stops are shown as counts. No reason is recorded for one, and "
        "none is requested.",
    )

    @property
    def people_near_weekly_cap(self) -> tuple[PersonExposure, ...]:
        """People above 80% of the weekly cap."""
        return tuple(p for p in self.people if p.weekly_utilisation >= 0.8)


def weekly_exposure_report(
    session: Session,
    requester: Person,
    week_of: date,
    now: datetime,
    limits: ExposureLimits = STANDARD_LIMITS,
) -> WeeklyExposureReport:
    """Build the weekly exposure report.

    Raises
    ------
    WellbeingAccessError
        If the requester is not the clinical supervisor. The restriction is part of
        the control: an exposure report readable by a line manager is a performance
        report whatever it is called.
    """
    if not requester.has_role(Role.CLINICAL_SUPERVISOR):
        msg = (
            "the weekly exposure report is restricted to the clinical supervisor "
            "(protocol §C1)"
        )
        raise WellbeingAccessError(msg)

    week_start, week_end = week_bounds(week_of)
    audit.record(
        session,
        action=AuditAction.SESSION_START,
        entity_type="wellbeing_report",
        entity_id=None,
        actor_id=requester.id,
        rationale="clinical supervisor weekly exposure review",
        payload={"week_starting": week_of.isoformat()},
    )

    people = list(session.scalars(select(Person).where(Person.is_active.is_(True))))
    rows: list[PersonExposure] = []
    total_stops = 0

    for person in people:
        if not person.has_role(Role.ANNOTATOR):
            continue

        weekly = exposure_seconds(session, person.id, week_start, week_end, now)
        daily: dict[str, float] = {}
        for offset in range(7):
            day = week_of.fromordinal(week_of.toordinal() - week_of.weekday() + offset)
            start, end = day_bounds(day)
            seconds = exposure_seconds(session, person.id, start, end, now)
            if seconds > 0:
                daily[day.isoformat()] = seconds / 3600.0

        assignments = session.execute(
            select(
                AnnotationAssignment.hazard,
                AnnotationAssignment.overlay,
                AnnotationAssignment.severity,
            ).where(
                AnnotationAssignment.annotator_id == person.id,
                AnnotationAssignment.assigned_at >= week_start,
                AnnotationAssignment.assigned_at < week_end,
            )
        ).all()
        mix = Counter(
            rotation_category_key(hazard, overlay) for hazard, overlay, _ in assignments
        )
        severity5 = sum(1 for _, _, severity in assignments if severity == 5)

        stops = int(
            session.scalar(
                select(func.count())
                .select_from(WellbeingEvent)
                .where(
                    WellbeingEvent.person_id == person.id,
                    WellbeingEvent.occurred_at >= week_start,
                    WellbeingEvent.occurred_at < week_end,
                )
            )
            or 0
        )
        total_stops += stops

        opt_outs = tuple(
            sorted(
                row.category_key
                for row in session.scalars(
                    select(CategoryOptOut).where(CategoryOptOut.person_id == person.id)
                )
            )
        )

        rows.append(
            PersonExposure(
                person_id=person.id,
                anon_handle=person.anon_handle,
                weekly_hours=weekly / 3600.0,
                daily_hours=daily,
                category_mix=dict(mix),
                severity5_items=severity5,
                wellbeing_stops=stops,
                opted_out_categories=opt_outs,
                is_suspended_from_exposure=person.exposure_suspended_at is not None,
                limits=limits,
            )
        )

    rows.sort(key=lambda row: -row.weekly_hours)
    return WeeklyExposureReport(
        week_starting=week_of,
        people=tuple(rows),
        generated_at=now,
        total_wellbeing_stops=total_stops,
    )


def suspend_from_exposure(
    session: Session, supervisor: Person, person: Person, now: datetime
) -> None:
    """Remove a person from exposure work.

    Protocol §C2: the clinical supervisor holds this authority and the decision is
    not reviewable by management. There is correspondingly no management-facing
    function that reverses it — only :func:`reinstate_to_exposure`, which carries
    the same role check.
    """
    if not supervisor.has_role(Role.CLINICAL_SUPERVISOR):
        msg = "only the clinical supervisor may remove a person from exposure work"
        raise WellbeingAccessError(msg)
    person.exposure_suspended_at = now
    session.flush()
    audit.record(
        session,
        action=AuditAction.EXPOSURE_SUSPEND,
        entity_type="person",
        entity_id=person.id,
        actor_id=supervisor.id,
        rationale="clinical decision (protocol §C2); not reviewable by management",
        payload={"suspended": True},
    )


def reinstate_to_exposure(
    session: Session, supervisor: Person, person: Person
) -> None:
    """Return a person to exposure work. Clinical supervisor only."""
    if not supervisor.has_role(Role.CLINICAL_SUPERVISOR):
        msg = "only the clinical supervisor may return a person to exposure work"
        raise WellbeingAccessError(msg)
    person.exposure_suspended_at = None
    session.flush()
    audit.record(
        session,
        action=AuditAction.EXPOSURE_SUSPEND,
        entity_type="person",
        entity_id=person.id,
        actor_id=supervisor.id,
        rationale="clinical decision (protocol §C2)",
        payload={"suspended": False},
    )


def record_opt_out(
    session: Session, person: Person, category_key: str, recorded_by: Person | None = None
) -> CategoryOptOut:
    """Record a permanent category opt-out (§C1).

    No reason is taken, because none may be asked for. The opt-out has no expiry
    and no approval step.
    """
    opt_out = CategoryOptOut(
        person_id=person.id,
        category_key=category_key,
        recorded_by_id=recorded_by.id if recorded_by else None,
    )
    session.add(opt_out)
    session.flush()
    audit.record(
        session,
        action=AuditAction.OPT_OUT_RECORD,
        entity_type="person",
        entity_id=person.id,
        actor_id=recorded_by.id if recorded_by else person.id,
        rationale=None,
        payload={"category_key": category_key},
    )
    return opt_out
