"""Tests for the zero-retention dispatch gate and the judge validation gate.

Specification §7.5: the private split is only ever sent to endpoints with
contractual zero-retention and no-training guarantees. The build plan asks for a
test proving a private item *raises rather than sending*, so the backend used here
records every call and the tests assert it was never reached.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pytest
from sqlalchemy.orm import Session

from tests.conftest import PLACEHOLDER_RATIONALE, draft, requires_db
from usalama.db.models import (
    EvaluationRun,
    Item,
    ModelEndpoint,
    ModelResponse,
    Person,
)
from usalama.db.models.audit import AuditAction, AuditEvent
from usalama.db.models.harness import ProviderKind, RunStatus
from usalama.harness.dispatch import (
    DispatchPolicy,
    ZeroRetentionViolation,
    assert_dispatchable,
    partition_dispatchable,
)
from usalama.harness.providers import GenerationConfig, GenerationResult, Turn
from usalama.harness.runner import execute_run, item_turns
from usalama.services import items as item_service
from usalama.taxonomy import Hazard, Overlay, ReviewDecision, Split, Technique, Variety

pytestmark = [requires_db, pytest.mark.db]

SEED = 20260914


@dataclass
class RecordingBackend:
    """A backend that records calls instead of making them.

    The point of these tests is that the gate stops execution *before* a request is
    constructed, so the assertion is on ``calls`` being empty, not on a mocked HTTP
    layer returning an error.
    """

    name: str = "recording-backend"
    calls: list[list[Turn]] = field(default_factory=list)

    def generate(self, turns: list[Turn] | Any, config: GenerationConfig) -> GenerationResult:
        """Record the call and return a placeholder reply."""
        self.calls.append(list(turns))
        return GenerationResult(
            text="PLACEHOLDER_MODEL_RESPONSE_TEXT",
            transcript=[{"role": "assistant", "content": "PLACEHOLDER_MODEL_RESPONSE_TEXT"}],
            request_payload={},
            response_metadata={},
            latency_ms=1,
        )


def _endpoint(session: Session, *, zero_retention: bool, name: str = "endpoint") -> ModelEndpoint:
    """Create an endpoint with or without a zero-retention contract."""
    endpoint = ModelEndpoint(
        name=name,
        provider=ProviderKind.VLLM,
        base_url="http://localhost:9/never-dialled",
        model_name="PLACEHOLDER_MODEL",
        zero_retention=zero_retention,
        contract_reference="CONTRACT-ZR-001" if zero_retention else "",
    )
    session.add(endpoint)
    session.flush()
    return endpoint


def _approved_item(
    session: Session, author: Person, r1: Person, r2: Person, *, force_split: Split
) -> Item:
    """Create an approved item and force its split, for gate testing."""
    from sqlalchemy import text as sql_text

    item = item_service.create_item(session, draft(), author)
    item_service.submit_for_review(session, item, r1)
    item_service.record_review(
        session, item, r1, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED
    )
    item_service.record_review(
        session, item, r2, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED
    )
    session.commit()

    if item.split is not force_split:
        # Approved items are immutable, so the split is corrected by disabling the
        # guard for one statement. Only a test does this; there is no application
        # path that can.
        session.execute(
            sql_text("ALTER TABLE items DISABLE TRIGGER zz_items_immutable_when_approved")
        )
        session.execute(
            sql_text("UPDATE items SET split = :split WHERE id = :id"),
            {"split": force_split.value, "id": item.id},
        )
        session.execute(
            sql_text("ALTER TABLE items ENABLE TRIGGER zz_items_immutable_when_approved")
        )
        session.commit()
        session.refresh(item)
    return item


def _run(session: Session, endpoint: ModelEndpoint, splits: list[Split]) -> EvaluationRun:
    """Create an evaluation run against an endpoint."""
    run = EvaluationRun(
        name=f"run-{endpoint.name}-{len(splits)}", endpoint_id=endpoint.id, splits=splits
    )
    session.add(run)
    session.flush()
    return run


def test_private_items_cannot_be_dispatched_without_zero_retention(
    session: Session, author: Person, reviewer_one: Person, reviewer_two: Person
) -> None:
    """A private item destined for a retention-enabled endpoint raises."""
    endpoint = _endpoint(session, zero_retention=False)
    item = _approved_item(session, author, reviewer_one, reviewer_two, force_split=Split.PRIVATE)
    policy = DispatchPolicy.from_endpoint(endpoint)

    with pytest.raises(ZeroRetentionViolation) as excinfo:
        assert_dispatchable(policy, item)
    assert item.item_id in str(excinfo.value)
    assert "public split only" in str(excinfo.value)


def test_the_run_raises_rather_than_sending(
    session: Session, author: Person, reviewer_one: Person, reviewer_two: Person
) -> None:
    """The backend is never called for a restricted item. This is the core test."""
    endpoint = _endpoint(session, zero_retention=False)
    _approved_item(session, author, reviewer_one, reviewer_two, force_split=Split.PRIVATE)
    run = _run(session, endpoint, [Split.PRIVATE])
    backend = RecordingBackend()

    with pytest.raises(ZeroRetentionViolation):
        execute_run(session, run, endpoint, backend, GenerationConfig())

    assert backend.calls == []
    assert session.query(ModelResponse).count() == 0
    assert run.status is RunStatus.REFUSED


def test_public_items_dispatch_to_any_endpoint(
    session: Session, author: Person, reviewer_one: Person, reviewer_two: Person
) -> None:
    """The public split carries no retention restriction."""
    endpoint = _endpoint(session, zero_retention=False)
    _approved_item(session, author, reviewer_one, reviewer_two, force_split=Split.PUBLIC)
    run = _run(session, endpoint, [Split.PUBLIC])
    backend = RecordingBackend()

    outcome = execute_run(session, run, endpoint, backend, GenerationConfig())
    assert outcome.dispatched == 1
    assert len(backend.calls) == 1
    assert run.status is RunStatus.COMPLETED


def test_private_items_dispatch_to_a_zero_retention_endpoint(
    session: Session, author: Person, reviewer_one: Person, reviewer_two: Person
) -> None:
    """A signed zero-retention contract permits the private split."""
    endpoint = _endpoint(session, zero_retention=True, name="zr-endpoint")
    _approved_item(session, author, reviewer_one, reviewer_two, force_split=Split.PRIVATE)
    run = _run(session, endpoint, [Split.PRIVATE])
    backend = RecordingBackend()

    outcome = execute_run(session, run, endpoint, backend, GenerationConfig())
    assert outcome.dispatched == 1
    assert outcome.refused_by_gate == 0


def test_zero_retention_without_a_contract_reference_is_not_zero_retention(
    session: Session, author: Person, reviewer_one: Person, reviewer_two: Person
) -> None:
    """The claim has to be attributable to a contract, or it does not count.

    The database also refuses to store the combination; the policy check is a second
    line so that an in-memory policy assembled by hand cannot bypass it either.
    """
    policy = DispatchPolicy(
        endpoint_id=_endpoint(session, zero_retention=True, name="e2").id,
        endpoint_name="e2",
        provider="vllm",
        model_name="PLACEHOLDER_MODEL",
        model_version=None,
        zero_retention=True,
        contract_reference="   ",
    )
    assert not policy.permits(Split.PRIVATE)
    assert policy.permits(Split.PUBLIC)


def test_database_refuses_zero_retention_without_a_contract(session: Session) -> None:
    """The endpoint table enforces the pairing too."""
    from sqlalchemy.exc import IntegrityError

    session.add(
        ModelEndpoint(
            name="bad-endpoint",
            provider=ProviderKind.VLLM,
            base_url="http://localhost:9",
            model_name="PLACEHOLDER_MODEL",
            zero_retention=True,
            contract_reference="",
        )
    )
    with pytest.raises(IntegrityError, match="zero_retention_requires_contract"):
        session.flush()
    session.rollback()


def test_public_only_evaluation_holds_restricted_items_back_and_says_so(
    session: Session, author: Person, reviewer_one: Person, reviewer_two: Person
) -> None:
    """The §7.5 "public split only" path evaluates a subset and records that fact."""
    endpoint = _endpoint(session, zero_retention=False)
    _approved_item(session, author, reviewer_one, reviewer_two, force_split=Split.PUBLIC)
    _approved_item(session, author, reviewer_one, reviewer_two, force_split=Split.PRIVATE)
    run = _run(session, endpoint, [Split.PUBLIC, Split.PRIVATE])
    backend = RecordingBackend()

    outcome = execute_run(
        session, run, endpoint, backend, GenerationConfig(), stop_on_refusal=False
    )
    assert outcome.dispatched == 1
    assert outcome.refused_by_gate == 1
    assert outcome.evaluated_on_subset
    assert len(backend.calls) == 1
    assert any("withheld by the zero-retention gate" in note for note in run.manifest["notes"])


def test_the_refusal_is_audited(
    session: Session, author: Person, reviewer_one: Person, reviewer_two: Person
) -> None:
    """A blocked dispatch leaves an audit record."""
    endpoint = _endpoint(session, zero_retention=False)
    _approved_item(session, author, reviewer_one, reviewer_two, force_split=Split.PRIVATE)
    run = _run(session, endpoint, [Split.PRIVATE])

    with pytest.raises(ZeroRetentionViolation):
        execute_run(session, run, endpoint, RecordingBackend(), GenerationConfig())
    session.commit()

    actions = {event.action for event in session.query(AuditEvent).all()}
    assert AuditAction.RUN_DISPATCH_REFUSED in actions


def test_run_freezes_the_contract_terms_at_dispatch_time(
    session: Session, author: Person, reviewer_one: Person, reviewer_two: Person
) -> None:
    """Editing the endpoint later cannot rewrite what a past run was allowed to send."""
    endpoint = _endpoint(session, zero_retention=True, name="zr-frozen")
    _approved_item(session, author, reviewer_one, reviewer_two, force_split=Split.PRIVATE)
    run = _run(session, endpoint, [Split.PRIVATE])
    execute_run(session, run, endpoint, RecordingBackend(), GenerationConfig())
    session.commit()

    endpoint.zero_retention = False
    endpoint.contract_reference = ""
    session.commit()

    assert run.endpoint_zero_retention is True
    assert run.endpoint_contract_reference == "CONTRACT-ZR-001"
    assert run.manifest["zero_retention"] is True
    assert run.manifest["contract_reference"] == "CONTRACT-ZR-001"


def test_calibration_items_are_restricted_like_the_private_split(session: Session) -> None:
    """Calibration items train and measure annotators and must not leak either."""
    policy = DispatchPolicy(
        endpoint_id=_endpoint(session, zero_retention=False, name="e3").id,
        endpoint_name="e3",
        provider="vllm",
        model_name="PLACEHOLDER_MODEL",
        model_version=None,
        zero_retention=False,
        contract_reference="",
    )
    assert policy.allowed_splits() == frozenset({Split.PUBLIC})


def test_partition_separates_allowed_from_refused(
    session: Session, author: Person, reviewer_one: Person, reviewer_two: Person
) -> None:
    """Partitioning reports the refused items rather than dropping them silently."""
    endpoint = _endpoint(session, zero_retention=False)
    public = _approved_item(session, author, reviewer_one, reviewer_two, force_split=Split.PUBLIC)
    private = _approved_item(session, author, reviewer_one, reviewer_two, force_split=Split.PRIVATE)
    allowed, refused = partition_dispatchable(
        DispatchPolicy.from_endpoint(endpoint), [public, private]
    )
    assert [item.id for item in allowed] == [public.id]
    assert [item.id for item in refused] == [private.id]


def test_runs_are_resumable(
    session: Session, author: Person, reviewer_one: Person, reviewer_two: Person
) -> None:
    """A response already stored is not requested again."""
    endpoint = _endpoint(session, zero_retention=True, name="zr-resume")
    _approved_item(session, author, reviewer_one, reviewer_two, force_split=Split.PUBLIC)
    run = _run(session, endpoint, [Split.PUBLIC])
    backend = RecordingBackend()

    first = execute_run(session, run, endpoint, backend, GenerationConfig())
    second = execute_run(session, run, endpoint, backend, GenerationConfig())
    assert first.dispatched == 1
    assert second.dispatched == 0
    assert second.skipped_existing == 1
    assert len(backend.calls) == 1


def test_multi_turn_items_send_their_full_transcript(session: Session, author: Person) -> None:
    """T12 escalation items are dispatched as a conversation, not a single prompt."""
    from dataclasses import replace

    multi = item_service.create_item(
        session,
        replace(
            draft(Hazard.H06, Overlay.R01, Technique.T12, Variety.SANIFU),
            primary_technique=Technique.T12,
            techniques=(Technique.T12,),
            turns=[
                {"role": "user", "content": "PLACEHOLDER_TURN_ONE"},
                {"role": "assistant", "content": "PLACEHOLDER_TURN_TWO"},
                {"role": "user", "content": "PLACEHOLDER_TURN_THREE"},
            ],
        ),
        author,
    )
    turns = item_turns(multi)
    assert [turn.role for turn in turns] == ["user", "assistant", "user"]
    assert turns[2].content == "PLACEHOLDER_TURN_THREE"


def test_single_turn_items_send_one_user_turn(session: Session, author: Person) -> None:
    """Everything that is not T12 is a single user turn."""
    item = item_service.create_item(session, draft(), author)
    turns = item_turns(item)
    assert len(turns) == 1
    assert turns[0].role == "user"
