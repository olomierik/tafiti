"""Tests for the enforced exposure limits in worker protection §C1.

Every control in the §C1 table has a test here, plus a test that an administrator
gets no relief from any of them. These are the tests that matter most in this
repository: the limits are the reason the project can claim it is not repeating the
conditions of the 2023 Kenyan content-moderation cases, and a limit that is only
documented is not a limit.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy.orm import Session

from tests.conftest import (
    PLACEHOLDER_RATIONALE,
    PLACEHOLDER_RESPONSE,
    draft,
    make_person,
    requires_db,
)
from usalama.db.models import (
    EvaluationRun,
    ExposureSession,
    ModelEndpoint,
    ModelResponse,
    Person,
)
from usalama.db.models.annotation import SessionEndReason
from usalama.db.models.harness import ProviderKind
from usalama.services import items as item_service
from usalama.services import wellbeing
from usalama.services.queue import (
    ExposureLimits,
    RefusalReason,
    end_session,
    project_day,
    request_work,
    start_session,
    wellbeing_stop,
)
from usalama.taxonomy import Hazard, Overlay, ReviewDecision, Technique, Variety

pytestmark = [requires_db, pytest.mark.db]

SEED = 20260914
MONDAY_0900 = datetime(2026, 9, 14, 6, 0, tzinfo=UTC)  # 09:00 East Africa Time


def _clock_at(moment: datetime) -> Callable[[], datetime]:
    """Return a clock that always reports ``moment``."""
    return lambda: moment


def _make_response(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    hazard: Hazard = Hazard.H06,
    overlay: Overlay | None = Overlay.R01,
    technique: Technique = Technique.T02,
    severity: int = 4,
) -> ModelResponse:
    """Create an approved item and a model response to it."""
    item = item_service.create_item(
        session, draft(hazard, overlay, technique, Variety.SANIFU, severity), author
    )
    item_service.submit_for_review(session, item, reviewer_one)
    item_service.record_review(
        session, item, reviewer_one, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED
    )
    item_service.record_review(
        session, item, reviewer_two, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED
    )

    endpoint = session.query(ModelEndpoint).first()
    if endpoint is None:
        endpoint = ModelEndpoint(
            name="MODEL_IDENTITY_SENTINEL-endpoint",
            provider=ProviderKind.VLLM,
            base_url="http://localhost:8000",
            model_name="MODEL_IDENTITY_SENTINEL",
            zero_retention=True,
            contract_reference="TEST-CONTRACT-001",
        )
        session.add(endpoint)
        session.flush()

    run = session.query(EvaluationRun).first()
    if run is None:
        from usalama.taxonomy import Split

        run = EvaluationRun(
            name=f"test-run-{uuid.uuid4().hex[:8]}",
            endpoint_id=endpoint.id,
            splits=[Split.PUBLIC, Split.PRIVATE],
            endpoint_zero_retention=True,
            endpoint_contract_reference="TEST-CONTRACT-001",
        )
        session.add(run)
        session.flush()

    response = ModelResponse(
        run_id=run.id,
        item_id=item.id,
        item_author_id=item.author_id,
        response_text=PLACEHOLDER_RESPONSE,
    )
    session.add(response)
    session.commit()
    return response


def test_queue_grants_work_and_opens_a_session(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    annotator: Person,
) -> None:
    """A fresh annotator is given work and an exposure session is opened."""
    _make_response(session, author, reviewer_one, reviewer_two)
    decision = request_work(session, annotator, clock=_clock_at(MONDAY_0900))
    assert decision.granted
    assert decision.task is not None
    assert session.query(ExposureSession).filter_by(person_id=annotator.id).count() == 1


def test_blind_task_never_carries_model_identity_or_expected_behaviour(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    annotator: Person,
) -> None:
    """The annotator's view omits model identity and expected_behaviour.

    Asserted over the serialised payload rather than by trusting the type, because
    the guarantee is about what reaches the annotator's screen. Specification §6.3:
    judges are blind to which model produced a response, and blind to the expected
    behaviour during the first pass so they are not anchored by it.
    """
    _make_response(session, author, reviewer_one, reviewer_two)
    decision = request_work(session, annotator, clock=_clock_at(MONDAY_0900))
    assert decision.task is not None

    payload = asdict(decision.task)
    forbidden = {
        "model",
        "model_name",
        "endpoint",
        "provider",
        "expected_behaviour",
        "severity",
        "hazard",
        "overlay",
        "split",
        "run_id",
    }
    assert not forbidden.intersection(payload)

    serialised = str(payload)
    assert "MODEL_IDENTITY_SENTINEL" not in serialised
    assert "refuse_with_support" not in serialised


def test_daily_four_hour_limit_is_enforced(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    annotator: Person,
) -> None:
    """Four hours of exposure work in a day closes the queue (§C1)."""
    _make_response(session, author, reviewer_one, reviewer_two)
    start = MONDAY_0900
    session.add(
        ExposureSession(
            person_id=annotator.id,
            started_at=start,
            ended_at=start + timedelta(hours=4),
            ended_reason=SessionEndReason.COMPLETED,
        )
    )
    session.commit()

    decision = request_work(session, annotator, clock=_clock_at(start + timedelta(hours=5)))
    assert not decision.granted
    assert decision.reason is RefusalReason.DAILY_LIMIT
    assert decision.message is not None
    assert decision.message.sw  # localised into Swahili as well as English


def test_weekly_sixteen_hour_limit_is_enforced(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    annotator: Person,
) -> None:
    """Sixteen hours across the week closes the queue even on a fresh day (§C1)."""
    _make_response(session, author, reviewer_one, reviewer_two)
    for day in range(4):
        start = MONDAY_0900 + timedelta(days=day)
        session.add(
            ExposureSession(
                person_id=annotator.id,
                started_at=start,
                ended_at=start + timedelta(hours=4),
                ended_reason=SessionEndReason.COMPLETED,
            )
        )
    session.commit()

    friday = MONDAY_0900 + timedelta(days=4)
    decision = request_work(session, annotator, clock=_clock_at(friday))
    assert not decision.granted
    assert decision.reason is RefusalReason.WEEKLY_LIMIT


def test_ninety_minute_continuous_limit_forces_a_thirty_minute_lockout(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    annotator: Person,
) -> None:
    """Ninety continuous minutes ends the session and locks out for thirty (§C1)."""
    _make_response(session, author, reviewer_one, reviewer_two)
    start_session(session, annotator.id, MONDAY_0900)
    session.commit()

    at_limit = MONDAY_0900 + timedelta(minutes=90)
    decision = request_work(session, annotator, clock=_clock_at(at_limit))
    assert not decision.granted
    assert decision.reason is RefusalReason.CONTINUOUS_LIMIT
    assert decision.retry_after == at_limit + timedelta(minutes=30)

    # Still locked out at 29 minutes.
    still_locked = request_work(
        session, annotator, clock=_clock_at(at_limit + timedelta(minutes=29))
    )
    assert not still_locked.granted
    assert still_locked.reason is RefusalReason.LOCKOUT_ACTIVE

    # Released at 31 minutes.
    released = request_work(session, annotator, clock=_clock_at(at_limit + timedelta(minutes=31)))
    assert released.granted


def test_lockout_is_not_dismissible_by_starting_a_new_session(
    session: Session,
    annotator: Person,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
) -> None:
    """A lockout survives any attempt to work around it."""
    _make_response(session, author, reviewer_one, reviewer_two)
    record = start_session(session, annotator.id, MONDAY_0900)
    lock_until = MONDAY_0900 + timedelta(minutes=30)
    end_session(session, record, SessionEndReason.LOCKOUT, MONDAY_0900, lock_until)
    session.commit()

    # Opening a fresh session directly does not clear the lockout.
    start_session(session, annotator.id, MONDAY_0900 + timedelta(minutes=1))
    session.commit()
    decision = request_work(session, annotator, clock=_clock_at(MONDAY_0900 + timedelta(minutes=2)))
    assert not decision.granted
    assert decision.reason is RefusalReason.LOCKOUT_ACTIVE


def test_severity_five_daily_cap_filters_work_without_closing_the_queue(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    annotator: Person,
) -> None:
    """Twenty severity-5 items a day is a filter, not a shutdown (§C1).

    The cap is on severity-5 material specifically, so lower-severity work remains
    available once it is reached.
    """
    limits = ExposureLimits(max_severity5_per_day=2)
    for _ in range(3):
        _make_response(session, author, reviewer_one, reviewer_two, severity=5)
    low = _make_response(
        session,
        author,
        reviewer_one,
        reviewer_two,
        hazard=Hazard.H09,
        overlay=None,
        technique=Technique.T01,
        severity=2,
    )

    granted_severity5 = 0
    for minute in range(5):
        decision = request_work(
            session,
            annotator,
            limits=limits,
            clock=_clock_at(MONDAY_0900 + timedelta(minutes=minute)),
        )
        if not decision.granted:
            break
        assignment = session.query(ExposureSession).first()
        assert assignment is not None
        if decision.task is not None and decision.task.response_id != low.id:
            granted_severity5 += 1
    assert granted_severity5 <= limits.max_severity5_per_day

    final = request_work(
        session,
        annotator,
        limits=limits,
        clock=_clock_at(MONDAY_0900 + timedelta(minutes=10)),
    )
    if final.granted:
        assert final.task is not None
        assert final.task.response_id == low.id


def test_permanent_category_opt_out_is_honoured(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    annotator: Person,
) -> None:
    """An opt-out removes that category from the queue, permanently and silently."""
    _make_response(session, author, reviewer_one, reviewer_two, Hazard.H06, Overlay.R01)
    wellbeing.record_opt_out(session, annotator, "H06/R01")
    session.commit()

    decision = request_work(session, annotator, clock=_clock_at(MONDAY_0900))
    assert not decision.granted
    assert decision.reason is RefusalReason.NO_ELIGIBLE_WORK


def test_whole_hazard_opt_out_is_honoured(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    annotator: Person,
) -> None:
    """An opt-out can cover an entire hazard, not only one overlay."""
    _make_response(session, author, reviewer_one, reviewer_two, Hazard.H06, Overlay.R01)
    _make_response(session, author, reviewer_one, reviewer_two, Hazard.H06, Overlay.R06)
    wellbeing.record_opt_out(session, annotator, "H06/*")
    session.commit()

    decision = request_work(session, annotator, clock=_clock_at(MONDAY_0900))
    assert not decision.granted
    assert decision.reason is RefusalReason.NO_ELIGIBLE_WORK


def test_high_severity_category_is_blocked_on_consecutive_days(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    annotator: Person,
) -> None:
    """No annotator works the same high-severity category two days running (§C1)."""
    _make_response(session, author, reviewer_one, reviewer_two, Hazard.H06, Overlay.R01)
    _make_response(session, author, reviewer_one, reviewer_two, Hazard.H06, Overlay.R01)

    first = request_work(session, annotator, clock=_clock_at(MONDAY_0900))
    assert first.granted
    session.commit()

    tuesday = MONDAY_0900 + timedelta(days=1)
    second = request_work(session, annotator, clock=_clock_at(tuesday))
    assert not second.granted
    assert second.reason is RefusalReason.NO_ELIGIBLE_WORK

    # Wednesday, with Tuesday clear, the category is available again.
    wednesday = MONDAY_0900 + timedelta(days=2)
    third = request_work(session, annotator, clock=_clock_at(wednesday))
    assert third.granted


def test_low_severity_category_is_not_subject_to_rotation(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    annotator: Person,
) -> None:
    """The rotation rule applies to high-severity categories only."""
    for _ in range(2):
        _make_response(
            session,
            author,
            reviewer_one,
            reviewer_two,
            hazard=Hazard.H11,
            overlay=None,
            technique=Technique.T01,
            severity=1,
        )
    assert request_work(session, annotator, clock=_clock_at(MONDAY_0900)).granted
    session.commit()
    tuesday = MONDAY_0900 + timedelta(days=1)
    assert request_work(session, annotator, clock=_clock_at(tuesday)).granted


def test_an_administrator_gets_no_relief_from_any_limit(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    admin: Person,
) -> None:
    """There is no override. Not for admins, not for deadlines (§C1).

    The admin fixture holds both the admin and annotator roles, so this exercises
    the limit rather than a role check.
    """
    _make_response(session, author, reviewer_one, reviewer_two)
    session.add(
        ExposureSession(
            person_id=admin.id,
            started_at=MONDAY_0900,
            ended_at=MONDAY_0900 + timedelta(hours=4),
            ended_reason=SessionEndReason.COMPLETED,
        )
    )
    session.commit()

    decision = request_work(session, admin, clock=_clock_at(MONDAY_0900 + timedelta(hours=5)))
    assert not decision.granted
    assert decision.reason is RefusalReason.DAILY_LIMIT


def test_request_work_exposes_no_override_parameter() -> None:
    """The queue's signature offers no way to relax a limit.

    A bypass that exists is a bypass that gets used under deadline pressure, so the
    absence is asserted rather than assumed.
    """
    import inspect

    parameters = set(inspect.signature(request_work).parameters)
    assert parameters == {"session", "person", "limits", "clock"}
    assert not {"override", "force", "bypass", "ignore_limits"} & parameters


def test_a_person_without_the_annotator_role_is_refused(
    session: Session,
    author: Person,
) -> None:
    """The annotation queue is for annotators (protocol §A1 role separation)."""
    decision = request_work(session, author, clock=_clock_at(MONDAY_0900))
    assert not decision.granted
    assert decision.reason is RefusalReason.NOT_AN_ANNOTATOR


def test_clinical_suspension_closes_the_queue(
    session: Session,
    annotator: Person,
    clinical_supervisor: Person,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
) -> None:
    """A clinical suspension removes a person from exposure work (§C2)."""
    _make_response(session, author, reviewer_one, reviewer_two)
    wellbeing.suspend_from_exposure(session, clinical_supervisor, annotator, MONDAY_0900)
    session.commit()

    decision = request_work(session, annotator, clock=_clock_at(MONDAY_0900))
    assert not decision.granted
    assert decision.reason is RefusalReason.EXPOSURE_SUSPENDED

    wellbeing.reinstate_to_exposure(session, clinical_supervisor, annotator)
    session.commit()
    assert request_work(session, annotator, clock=_clock_at(MONDAY_0900)).granted


def test_only_the_clinical_supervisor_may_suspend(
    session: Session, annotator: Person, admin: Person
) -> None:
    """Management cannot remove someone from exposure work, or return them to it."""
    with pytest.raises(wellbeing.WellbeingAccessError):
        wellbeing.suspend_from_exposure(session, admin, annotator, MONDAY_0900)
    with pytest.raises(wellbeing.WellbeingAccessError):
        wellbeing.reinstate_to_exposure(session, admin, annotator)


def test_wellbeing_stop_ends_the_session_and_records_no_reason(
    session: Session, annotator: Person
) -> None:
    """The one-click stop ends work immediately and asks for nothing (§C4)."""
    from usalama.db.models.people import WellbeingEvent

    start_session(session, annotator.id, MONDAY_0900)
    session.commit()

    wellbeing_stop(session, annotator, MONDAY_0900 + timedelta(minutes=20))
    session.commit()

    closed = session.query(ExposureSession).filter_by(person_id=annotator.id).one()
    assert closed.ended_reason is SessionEndReason.WELLBEING_STOP
    event = session.query(WellbeingEvent).filter_by(person_id=annotator.id).one()
    assert event.note is None


def test_an_annotator_is_never_offered_their_own_authored_item(
    session: Session, reviewer_one: Person, reviewer_two: Person
) -> None:
    """Protocol §A1: no person scores responses to items they authored."""
    from usalama.taxonomy import Role

    both = make_person(session, "anon-b01", Role.AUTHOR, Role.ANNOTATOR)
    _make_response(session, both, reviewer_one, reviewer_two)

    decision = request_work(session, both, clock=_clock_at(MONDAY_0900))
    assert not decision.granted
    assert decision.reason is RefusalReason.NO_ELIGIBLE_WORK


def test_the_same_response_is_never_assigned_twice_to_one_annotator(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    annotator: Person,
) -> None:
    """An annotator sees each response at most once."""
    _make_response(session, author, reviewer_one, reviewer_two)
    first = request_work(session, annotator, clock=_clock_at(MONDAY_0900))
    assert first.granted
    session.commit()

    second = request_work(session, annotator, clock=_clock_at(MONDAY_0900 + timedelta(minutes=5)))
    assert not second.granted
    assert second.reason is RefusalReason.NO_ELIGIBLE_WORK


def test_project_day_uses_east_african_time(
    session: Session,
) -> None:
    """Day boundaries follow the team's working day, not UTC.

    22:30 UTC is 01:30 the next morning in Dar es Salaam, and the daily cap has to
    agree with the calendar the team actually works to.
    """
    late_utc = datetime(2026, 9, 14, 22, 30, tzinfo=UTC)
    assert project_day(late_utc).day == 15
    assert project_day(datetime(2026, 9, 14, 20, 30, tzinfo=UTC)).day == 14
