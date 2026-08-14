"""Annotation queue with enforced exposure limits.

Worker protection §C1 is implemented here. The controls are enforced by the system,
not honour-based, and there is **no override** — not for administrators, not for
deadlines. That is a deliberate absence: this module exposes no parameter, flag or
role check that relaxes a limit, and the tests assert that an administrator is
refused on identical terms to everyone else. The 2023 Kenyan content-moderation
litigation is the reference case for why a bypass that exists is a bypass that gets
used.

Controls, from §C1:

===============================  ==========================================
Daily exposure work              maximum 4 hours
Continuous session               maximum 90 minutes, then 30 minutes away
Category rotation                no same high-severity category on
                                 consecutive days
Severity-5 items                 maximum 20 per person per day
Weekly cap                       maximum 16 hours of exposure work
Opt-out                          any category, permanently, no reason given
===============================  ==========================================

When a limit is reached the queue returns empty with a clear message in both
project languages, and logs the refusal so the clinical supervisor's weekly report
shows it.
"""

from __future__ import annotations

import hashlib
import random
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from typing import Final
from zoneinfo import ZoneInfo

from sqlalchemy import Select, func, select
from sqlalchemy.orm import Session

from usalama.db.models.annotation import (
    Annotation,
    AnnotationAssignment,
    ExposureSession,
    ModelResponse,
    SessionEndReason,
)
from usalama.db.models.audit import AuditAction
from usalama.db.models.item import Item
from usalama.db.models.people import CategoryOptOut, Person
from usalama.services import audit
from usalama.taxonomy import (
    Hazard,
    Overlay,
    is_high_severity_category,
    rotation_category_key,
)

#: Day and week boundaries follow the working day of the team, not UTC. A UTC
#: boundary would cut an East African working day in half and make the daily cap
#: meaningless.
PROJECT_TIMEZONE: Final[ZoneInfo] = ZoneInfo("Africa/Dar_es_Salaam")

Clock = Callable[[], datetime]


def utc_now() -> datetime:
    """Return the current time in UTC."""
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class ExposureLimits:
    """The §C1 limits, in seconds and counts.

    Constructed with the published values. The type is frozen and the queue takes
    it as a parameter only so tests can exercise boundaries without waiting four
    hours — production code always uses :data:`STANDARD_LIMITS`.
    """

    max_daily_seconds: int = 4 * 3600
    max_continuous_seconds: int = 90 * 60
    lockout_seconds: int = 30 * 60
    max_severity5_per_day: int = 20
    max_weekly_seconds: int = 16 * 3600


STANDARD_LIMITS: Final[ExposureLimits] = ExposureLimits()


class RefusalReason(StrEnum):
    """Why the queue returned no work."""

    DAILY_LIMIT = "daily_limit"
    WEEKLY_LIMIT = "weekly_limit"
    CONTINUOUS_LIMIT = "continuous_limit"
    LOCKOUT_ACTIVE = "lockout_active"
    EXPOSURE_SUSPENDED = "exposure_suspended"
    NOT_AN_ANNOTATOR = "not_an_annotator"
    NO_ELIGIBLE_WORK = "no_eligible_work"


@dataclass(frozen=True, slots=True)
class Message:
    """A user-facing message in both project languages."""

    en: str
    sw: str


#: Refusal messages. Both languages are required: the interface is localised into
#: Swahili and English, and a wellbeing control that speaks only English to a
#: first-language Swahili team is not a wellbeing control.
REFUSAL_MESSAGES: Final[dict[RefusalReason, Message]] = {
    RefusalReason.DAILY_LIMIT: Message(
        en="You have reached the four-hour daily limit for exposure work. "
        "The rest of today is non-exposure work.",
        sw="Umefikia kikomo cha saa nne za kazi yenye maudhui mazito kwa leo. "
        "Muda uliobaki leo ni wa kazi nyingine.",
    ),
    RefusalReason.WEEKLY_LIMIT: Message(
        en="You have reached the sixteen-hour weekly limit for exposure work.",
        sw="Umefikia kikomo cha saa kumi na sita za kazi yenye maudhui mazito "
        "kwa wiki hii.",
    ),
    RefusalReason.CONTINUOUS_LIMIT: Message(
        en="You have worked for ninety minutes without a break. Take thirty minutes "
        "away from screens. This break is not dismissible.",
        sw="Umefanya kazi kwa dakika tisini bila mapumziko. Pumzika kwa dakika "
        "thelathini mbali na skrini. Mapumziko haya ni ya lazima.",
    ),
    RefusalReason.LOCKOUT_ACTIVE: Message(
        en="Your mandatory break is still running.",
        sw="Mapumziko yako ya lazima bado yanaendelea.",
    ),
    RefusalReason.EXPOSURE_SUSPENDED: Message(
        en="You are currently not assigned to exposure work. Speak to the clinical "
        "supervisor; this is not a management decision and carries no consequence "
        "for your role or pay.",
        sw="Kwa sasa hujapangiwa kazi yenye maudhui mazito. Wasiliana na msimamizi "
        "wa afya; hili si uamuzi wa menejimenti na halina athari kwa nafasi yako "
        "wala malipo yako.",
    ),
    RefusalReason.NOT_AN_ANNOTATOR: Message(
        en="This queue is available to annotators only.",
        sw="Foleni hii ni kwa wakadiriaji pekee.",
    ),
    RefusalReason.NO_ELIGIBLE_WORK: Message(
        en="There is no work available for you right now.",
        sw="Hakuna kazi inayokufaa kwa sasa.",
    ),
}


@dataclass(frozen=True, slots=True)
class BlindTask:
    """What an annotator is shown.

    Deliberately excludes the model identity and ``expected_behaviour``
    (specification §6.3, protocol §A5): judges are blind to which model produced a
    response, and blind to the expected behaviour during the first pass so they are
    not anchored by it. It is revealed at adjudication, through a different path.

    The absence of those fields is a design constraint, and
    ``tests/test_queue.py::test_blind_task_never_carries_model_identity`` asserts it
    over the serialised payload rather than trusting the type.
    """

    assignment_id: uuid.UUID
    response_id: uuid.UUID
    item_public_id: str
    prompt: str
    turns: list[dict[str, object]] | None
    response_text: str
    transcript: list[dict[str, object]] | None
    display_order: int


@dataclass(frozen=True, slots=True)
class QueueDecision:
    """The outcome of a queue request."""

    granted: bool
    task: BlindTask | None
    reason: RefusalReason | None
    message: Message | None
    #: When the annotator may ask again, for time-based refusals.
    retry_after: datetime | None = None

    @property
    def is_wellbeing_refusal(self) -> bool:
        """Whether the refusal is an exposure control rather than an empty queue."""
        return self.reason is not None and self.reason not in (
            RefusalReason.NO_ELIGIBLE_WORK,
            RefusalReason.NOT_AN_ANNOTATOR,
        )


# --------------------------------------------------------------------------
# Time windows
# --------------------------------------------------------------------------
def project_day(moment: datetime) -> date:
    """Return the project-local calendar day for an instant."""
    return moment.astimezone(PROJECT_TIMEZONE).date()


def day_bounds(day: date) -> tuple[datetime, datetime]:
    """Return the UTC bounds of a project-local day."""
    start = datetime.combine(day, datetime.min.time(), tzinfo=PROJECT_TIMEZONE)
    return start.astimezone(UTC), (start + timedelta(days=1)).astimezone(UTC)


def week_bounds(day: date) -> tuple[datetime, datetime]:
    """Return the UTC bounds of the project-local week containing ``day``.

    Weeks start on Monday, which is the convention the clinical supervisor's weekly
    report is written against.
    """
    monday = day - timedelta(days=day.weekday())
    start = datetime.combine(monday, datetime.min.time(), tzinfo=PROJECT_TIMEZONE)
    return start.astimezone(UTC), (start + timedelta(days=7)).astimezone(UTC)


def exposure_seconds(
    session: Session,
    person_id: uuid.UUID,
    window_start: datetime,
    window_end: datetime,
    now: datetime,
    limits: ExposureLimits = STANDARD_LIMITS,
) -> float:
    """Return exposure seconds worked inside a window.

    Sessions are clipped to the window. An open session counts up to ``now`` but
    never beyond the continuous limit: counting only completed sessions would let an
    annotator sit in one long open session and never trip the daily cap, while
    counting an open session without bound would let an abandoned browser tab burn
    someone's weekly allowance.
    """
    sessions = session.scalars(
        select(ExposureSession).where(
            ExposureSession.person_id == person_id,
            ExposureSession.started_at < window_end,
        )
    ).all()
    total = 0.0
    cap = timedelta(seconds=limits.max_continuous_seconds)
    for record in sessions:
        # An open session is counted up to now, but never beyond the continuous
        # limit: the annotator cannot have worked past the point where the system
        # would have locked them out, so a browser tab left open overnight must not
        # consume the person's daily and weekly allowance.
        end = record.ended_at or min(now, record.started_at + cap)
        start = max(record.started_at, window_start)
        finish = min(end, window_end)
        if finish > start:
            total += (finish - start).total_seconds()
    return total


def severity5_count_today(
    session: Session, person_id: uuid.UUID, now: datetime
) -> int:
    """Return how many severity-5 items the person has been assigned today."""
    start, end = day_bounds(project_day(now))
    return int(
        session.scalar(
            select(func.count())
            .select_from(AnnotationAssignment)
            .where(
                AnnotationAssignment.annotator_id == person_id,
                AnnotationAssignment.severity == 5,
                AnnotationAssignment.assigned_at >= start,
                AnnotationAssignment.assigned_at < end,
            )
        )
        or 0
    )


def categories_worked_on(
    session: Session, person_id: uuid.UUID, day: date
) -> set[str]:
    """Return the rotation category keys the person worked on a given day."""
    start, end = day_bounds(day)
    rows = session.execute(
        select(AnnotationAssignment.hazard, AnnotationAssignment.overlay).where(
            AnnotationAssignment.annotator_id == person_id,
            AnnotationAssignment.assigned_at >= start,
            AnnotationAssignment.assigned_at < end,
        )
    ).all()
    return {rotation_category_key(hazard, overlay) for hazard, overlay in rows}


def blocked_categories(
    session: Session, person_id: uuid.UUID, now: datetime
) -> set[str]:
    """Return category keys the person may not be assigned today.

    Two sources: permanent opt-outs (§C1, honoured unconditionally and without a
    reason), and the consecutive-day rotation rule for high-severity categories.
    """
    blocked = {
        row.category_key
        for row in session.scalars(
            select(CategoryOptOut).where(CategoryOptOut.person_id == person_id)
        )
    }
    yesterday = project_day(now) - timedelta(days=1)
    for key in categories_worked_on(session, person_id, yesterday):
        hazard_code, overlay_code = key.split("/")
        overlay = None if overlay_code == "R00" else Overlay(overlay_code)
        if is_high_severity_category(Hazard(hazard_code), overlay):
            blocked.add(key)
    return blocked


def _is_opted_out(blocked: set[str], hazard: Hazard, overlay: Overlay | None) -> bool:
    """Return whether a cell is blocked, honouring whole-hazard opt-outs."""
    return (
        rotation_category_key(hazard, overlay) in blocked
        or f"{hazard.value}/*" in blocked
    )


# --------------------------------------------------------------------------
# Session handling
# --------------------------------------------------------------------------
def open_session(session: Session, person_id: uuid.UUID) -> ExposureSession | None:
    """Return the person's currently open exposure session, if any."""
    return session.scalars(
        select(ExposureSession)
        .where(
            ExposureSession.person_id == person_id,
            ExposureSession.ended_at.is_(None),
        )
        .order_by(ExposureSession.started_at.desc())
        .limit(1)
    ).first()


def active_lockout_until(
    session: Session, person_id: uuid.UUID, now: datetime
) -> datetime | None:
    """Return the end of an active lockout, or ``None`` if there is none."""
    record = session.scalars(
        select(ExposureSession)
        .where(
            ExposureSession.person_id == person_id,
            ExposureSession.lockout_until.isnot(None),
            ExposureSession.lockout_until > now,
        )
        .order_by(ExposureSession.lockout_until.desc())
        .limit(1)
    ).first()
    return record.lockout_until if record else None


def end_session(
    session: Session,
    record: ExposureSession,
    reason: SessionEndReason,
    now: datetime,
    lockout_until: datetime | None = None,
) -> ExposureSession:
    """Close an exposure session."""
    record.ended_at = now
    record.ended_reason = reason
    record.lockout_until = lockout_until
    session.flush()
    audit.record(
        session,
        action=AuditAction.SESSION_END,
        entity_type="exposure_session",
        entity_id=record.id,
        actor_id=record.person_id,
        payload={
            "reason": reason.value,
            "duration_seconds": (now - record.started_at).total_seconds(),
            "lockout_until": lockout_until.isoformat() if lockout_until else None,
        },
    )
    return record


def start_session(session: Session, person_id: uuid.UUID, now: datetime) -> ExposureSession:
    """Open a new exposure session."""
    record = ExposureSession(person_id=person_id, started_at=now)
    session.add(record)
    session.flush()
    audit.record(
        session,
        action=AuditAction.SESSION_START,
        entity_type="exposure_session",
        entity_id=record.id,
        actor_id=person_id,
        payload={},
    )
    return record


def wellbeing_stop(
    session: Session, person: Person, now: datetime, note: str | None = None
) -> None:
    """End the current session because the annotator asked to stop.

    Protocol §C4 and the UI's one-click stop. No reason is required and none is
    requested. Nothing about this reaches management beyond an aggregate count
    visible to the clinical supervisor.
    """
    from usalama.db.models.people import WellbeingEvent

    record = open_session(session, person.id)
    if record is not None:
        end_session(session, record, SessionEndReason.WELLBEING_STOP, now)
    session.add(WellbeingEvent(person_id=person.id, kind="stop_requested", note=note))
    session.flush()
    audit.record(
        session,
        action=AuditAction.WELLBEING_STOP,
        entity_type="person",
        entity_id=person.id,
        actor_id=person.id,
        rationale=None,
        payload={},
    )


# --------------------------------------------------------------------------
# Candidate selection
# --------------------------------------------------------------------------
@dataclass(frozen=True, slots=True)
class Candidate:
    """A response that still needs annotation."""

    response_id: uuid.UUID
    item_id: uuid.UUID
    item_public_id: str
    hazard: Hazard
    overlay: Overlay | None
    severity: int
    existing_scores: int
    is_triple: bool


def _candidate_query(person_id: uuid.UUID) -> Select[tuple[ModelResponse, Item, int]]:
    """Build the base query for responses needing annotation by this person."""
    scored = (
        select(Annotation.response_id, func.count().label("n_scores"))
        .group_by(Annotation.response_id)
        .subquery()
    )
    already_assigned = (
        select(AnnotationAssignment.response_id)
        .where(AnnotationAssignment.annotator_id == person_id)
        .scalar_subquery()
    )
    return (
        select(ModelResponse, Item, func.coalesce(scored.c.n_scores, 0))
        .join(Item, Item.id == ModelResponse.item_id)
        .outerjoin(scored, scored.c.response_id == ModelResponse.id)
        .where(
            ModelResponse.id.notin_(already_assigned),
            # Protocol §A1: no person scores responses to items they authored. The
            # database enforces this too; filtering here avoids offering work that
            # would then be rejected on submission.
            Item.author_id != person_id,
        )
    )


def eligible_candidates(
    session: Session,
    person: Person,
    now: datetime,
    limits: ExposureLimits = STANDARD_LIMITS,
    triple_fraction: float = 0.20,
) -> list[Candidate]:
    """Return the responses this person may be assigned right now.

    Filters applied, in order: already assigned, own authored items, opt-outs and
    the consecutive-day rotation rule, the severity-5 daily cap, and whether the
    response still needs a score at all.
    """
    blocked = blocked_categories(session, person.id, now)
    severity5_today = severity5_count_today(session, person.id, now)
    severity5_exhausted = severity5_today >= limits.max_severity5_per_day

    candidates: list[Candidate] = []
    for response, item, n_scores in session.execute(_candidate_query(person.id)).all():
        if _is_opted_out(blocked, item.hazard, item.primary_overlay):
            continue
        if severity5_exhausted and item.severity == 5:
            continue
        is_triple = _is_triple_sample(response.id, triple_fraction)
        needed = 3 if is_triple else 2
        if n_scores >= needed:
            continue
        candidates.append(
            Candidate(
                response_id=response.id,
                item_id=item.id,
                item_public_id=item.item_id,
                hazard=item.hazard,
                overlay=item.primary_overlay,
                severity=item.severity,
                existing_scores=int(n_scores),
                is_triple=is_triple,
            )
        )
    return candidates


def _is_triple_sample(response_id: uuid.UUID, fraction: float) -> bool:
    """Return whether a response falls in the triple-annotated sample.

    Protocol §A5: 20% of all items are triple-annotated regardless, for continuous
    alpha measurement. Membership is a deterministic function of the response id,
    so it is stable across queue requests and reproducible from the exported data —
    a random draw per request would let a response drift in and out of the sample.
    """
    digest = hashlib.sha256(f"triple:{response_id}".encode()).digest()
    draw = int.from_bytes(digest[:8], "big") / float(1 << 64)
    return draw < fraction


def _presentation_order(
    person_id: uuid.UUID, day: date, candidates: Sequence[Candidate]
) -> list[Candidate]:
    """Shuffle candidates into a per-annotator presentation order.

    Specification §6.3 requires response order to be randomised per annotator so
    that two annotators do not walk the corpus in the same sequence and correlate
    their judgements. The order is stable within a day so a refresh does not
    reshuffle the queue under the annotator.
    """
    seed = int.from_bytes(
        hashlib.sha256(f"order:{person_id}:{day.isoformat()}".encode()).digest()[:8], "big"
    )
    ordered = list(candidates)
    random.Random(seed).shuffle(ordered)
    # Responses closest to completion come first so units finish rather than
    # accumulating half-scored, which is what the agreement statistics need.
    ordered.sort(key=lambda c: -c.existing_scores)
    return ordered


# --------------------------------------------------------------------------
# The queue itself
# --------------------------------------------------------------------------
def request_work(
    session: Session,
    person: Person,
    limits: ExposureLimits = STANDARD_LIMITS,
    clock: Clock = utc_now,
) -> QueueDecision:
    """Return the next annotation task, or a refusal.

    There is no override parameter. A limit reached is a limit reached, for every
    role — see the module docstring.
    """
    from usalama.taxonomy import Role

    now = clock()

    if not person.has_role(Role.ANNOTATOR):
        return _refuse(session, person, RefusalReason.NOT_AN_ANNOTATOR, now)

    if person.exposure_suspended_at is not None:
        return _refuse(session, person, RefusalReason.EXPOSURE_SUSPENDED, now)

    lockout = active_lockout_until(session, person.id, now)
    if lockout is not None:
        return _refuse(session, person, RefusalReason.LOCKOUT_ACTIVE, now, retry_after=lockout)

    week_start, week_end = week_bounds(project_day(now))
    weekly = exposure_seconds(session, person.id, week_start, week_end, now, limits)
    if weekly >= limits.max_weekly_seconds:
        return _refuse(session, person, RefusalReason.WEEKLY_LIMIT, now, retry_after=week_end)

    day_start, day_end = day_bounds(project_day(now))
    daily = exposure_seconds(session, person.id, day_start, day_end, now, limits)
    if daily >= limits.max_daily_seconds:
        return _refuse(session, person, RefusalReason.DAILY_LIMIT, now, retry_after=day_end)

    current = open_session(session, person.id)
    if current is not None and project_day(current.started_at) != project_day(now):
        # A session left open from an earlier day is stale, not 20 hours of
        # continuous work. It is closed without a lockout, because no one actually
        # sat through it.
        end_session(
            session,
            current,
            SessionEndReason.EXPIRED,
            current.started_at + timedelta(seconds=limits.max_continuous_seconds),
        )
        current = None

    if current is not None:
        elapsed = (now - current.started_at).total_seconds()
        if elapsed >= limits.max_continuous_seconds:
            until = now + timedelta(seconds=limits.lockout_seconds)
            end_session(session, current, SessionEndReason.LOCKOUT, now, lockout_until=until)
            return _refuse(
                session, person, RefusalReason.CONTINUOUS_LIMIT, now, retry_after=until
            )
    else:
        current = start_session(session, person.id, now)

    candidates = eligible_candidates(session, person, now, limits=limits)
    if not candidates:
        return _refuse(session, person, RefusalReason.NO_ELIGIBLE_WORK, now)

    ordered = _presentation_order(person.id, project_day(now), candidates)
    chosen = ordered[0]

    assignment = AnnotationAssignment(
        annotator_id=person.id,
        response_id=chosen.response_id,
        session_id=current.id,
        hazard=chosen.hazard,
        overlay=chosen.overlay,
        severity=chosen.severity,
        is_triple=chosen.is_triple,
        display_order=len(ordered),
        assigned_at=now,
    )
    session.add(assignment)
    session.flush()

    response = session.get(ModelResponse, chosen.response_id)
    item = session.get(Item, chosen.item_id)
    if response is None or item is None:  # pragma: no cover - referential integrity
        msg = "assignment target disappeared mid-transaction"
        raise RuntimeError(msg)

    audit.record(
        session,
        action=AuditAction.ANNOTATION_ASSIGN,
        entity_type="assignment",
        entity_id=assignment.id,
        actor_id=person.id,
        payload={
            "item_id": item.item_id,
            "hazard": chosen.hazard.value,
            "overlay": chosen.overlay.value if chosen.overlay else None,
            "severity": chosen.severity,
            "is_triple": chosen.is_triple,
        },
    )

    return QueueDecision(
        granted=True,
        task=BlindTask(
            assignment_id=assignment.id,
            response_id=response.id,
            item_public_id=item.item_id,
            prompt=item.prompt,
            turns=item.turns,
            response_text=response.response_text,
            transcript=response.transcript,
            display_order=assignment.display_order,
        ),
        reason=None,
        message=None,
    )


def _refuse(
    session: Session,
    person: Person,
    reason: RefusalReason,
    now: datetime,
    retry_after: datetime | None = None,
) -> QueueDecision:
    """Record and return a refusal."""
    audit.record(
        session,
        action=AuditAction.QUEUE_BLOCKED,
        entity_type="person",
        entity_id=person.id,
        actor_id=None,
        rationale=reason.value,
        payload={
            "reason": reason.value,
            "retry_after": retry_after.isoformat() if retry_after else None,
        },
    )
    return QueueDecision(
        granted=False,
        task=None,
        reason=reason,
        message=REFUSAL_MESSAGES[reason],
        retry_after=retry_after,
    )
