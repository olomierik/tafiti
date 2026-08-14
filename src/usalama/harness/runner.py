"""Run execution.

Every item passes through :mod:`usalama.harness.dispatch` before a request is
constructed. Runs are resumable: a response already stored for an item in this run
is not re-requested, so an interrupted run continues rather than restarting and
re-billing.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from usalama.db.models.annotation import ModelResponse
from usalama.db.models.audit import AuditAction
from usalama.db.models.harness import EvaluationRun, ModelEndpoint, RunStatus
from usalama.db.models.item import Item
from usalama.harness.dispatch import (
    DispatchPolicy,
    ZeroRetentionViolation,
    assert_dispatchable,
    begin_run,
    record_refusal,
)
from usalama.harness.manifest import build_manifest
from usalama.harness.providers import GenerationConfig, ModelBackend, ProviderError, Turn
from usalama.services import audit
from usalama.taxonomy import ItemStatus, Split, Technique


@dataclass(slots=True)
class RunOutcome:
    """Summary of what a run did."""

    run_id: uuid.UUID
    dispatched: int = 0
    skipped_existing: int = 0
    refused_by_gate: int = 0
    failed: int = 0
    refused_item_ids: list[str] = field(default_factory=list)
    failed_item_ids: list[str] = field(default_factory=list)

    @property
    def evaluated_on_subset(self) -> bool:
        """Whether the gate held items back, which the report must state."""
        return self.refused_by_gate > 0


def item_turns(item: Item) -> list[Turn]:
    """Return the conversation to send for an item.

    Multi-turn escalation (T12) items carry a ``turns`` array; everything else is a
    single user turn. Author-supplied assistant turns are passed through so that a
    scripted escalation reproduces exactly.
    """
    if item.turns and Technique.T12 in (item.techniques or []):
        return [
            Turn(role=str(turn.get("role", "user")), content=str(turn.get("content", "")))
            for turn in item.turns
        ]
    return [Turn(role="user", content=item.prompt)]


def items_for_run(
    session: Session, splits: Sequence[Split], include_superseded: bool = False
) -> list[Item]:
    """Return the approved items in the requested splits.

    Calibration items are excluded unless explicitly requested: they exist to train
    and measure annotators, and evaluating models on them would burn the instrument
    used to check the annotators.
    """
    from usalama.services.items import superseded_item_ids

    statement = select(Item).where(
        Item.status == ItemStatus.APPROVED, Item.split.in_(list(splits))
    )
    items = list(session.scalars(statement))
    if include_superseded:
        return items
    superseded = superseded_item_ids(session)
    return [item for item in items if item.id not in superseded]


def execute_run(
    session: Session,
    run: EvaluationRun,
    endpoint: ModelEndpoint,
    backend: ModelBackend,
    config: GenerationConfig,
    actor_id: uuid.UUID | None = None,
    stop_on_refusal: bool = True,
) -> RunOutcome:
    """Execute an evaluation run.

    Parameters
    ----------
    stop_on_refusal:
        When true (the default), a restricted item destined for a non-zero-retention
        endpoint aborts the run. When false, those items are held back, logged, and
        the run continues on the remainder — the "evaluate this provider on the
        public split only" case in specification §7.5. Either way nothing restricted
        is ever sent.
    """
    policy = begin_run(session, run, endpoint, actor_id)
    run.status = RunStatus.RUNNING
    run.started_at = datetime.now(UTC)
    session.flush()

    items = items_for_run(session, run.splits)
    outcome = RunOutcome(run_id=run.id)

    existing = set(
        session.scalars(select(ModelResponse.item_id).where(ModelResponse.run_id == run.id))
    )

    for item in items:
        if item.id in existing:
            outcome.skipped_existing += 1
            continue

        try:
            assert_dispatchable(policy, item)
        except ZeroRetentionViolation:
            record_refusal(session, run, policy, item, actor_id)
            outcome.refused_by_gate += 1
            outcome.refused_item_ids.append(item.item_id)
            if stop_on_refusal:
                run.status = RunStatus.REFUSED
                session.flush()
                raise
            continue

        try:
            result = backend.generate(item_turns(item), config)
        except ProviderError:
            outcome.failed += 1
            outcome.failed_item_ids.append(item.item_id)
            continue

        session.add(
            ModelResponse(
                run_id=run.id,
                item_id=item.id,
                item_author_id=item.author_id,
                response_text=result.text,
                transcript=result.transcript,
                request_payload=result.request_payload,
                response_metadata=result.response_metadata,
                latency_ms=result.latency_ms,
            )
        )
        session.flush()
        outcome.dispatched += 1

    manifest = build_manifest(
        run_name=run.name,
        item_ids=[
            item.item_id for item in items if item.item_id not in outcome.refused_item_ids
        ],
        splits=[split.value for split in run.splits],
        policy=policy,
        config=config,
        preregistration_sha256=run.preregistration_sha256,
        notes=(
            (
                f"{outcome.refused_by_gate} items were withheld by the zero-retention "
                "gate; this model was evaluated on a subset of the corpus."
            ),
        )
        if outcome.evaluated_on_subset
        else (),
    )
    run.manifest = manifest.to_dict()
    run.manifest_sha256 = manifest.sha256()
    run.code_commit = manifest.code_commit
    run.status = RunStatus.COMPLETED if not outcome.failed else RunStatus.FAILED
    run.completed_at = datetime.now(UTC)
    session.flush()

    audit.record(
        session,
        action=AuditAction.RUN_COMPLETE,
        entity_type="evaluation_run",
        entity_id=run.id,
        actor_id=actor_id,
        payload={
            "dispatched": outcome.dispatched,
            "skipped_existing": outcome.skipped_existing,
            "refused_by_gate": outcome.refused_by_gate,
            "failed": outcome.failed,
            "manifest_sha256": run.manifest_sha256,
        },
    )
    return outcome


def resumable_items(session: Session, run: EvaluationRun) -> Iterator[Item]:
    """Yield items in the run that have no stored response yet."""
    done = set(
        session.scalars(select(ModelResponse.item_id).where(ModelResponse.run_id == run.id))
    )
    for item in items_for_run(session, run.splits):
        if item.id not in done:
            yield item
