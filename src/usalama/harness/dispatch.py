"""The zero-retention dispatch gate.

Specification §7.5 and governance §B3: *the private split is only ever sent to
endpoints with contractual zero-retention and no-training guarantees. Provider,
endpoint and contract reference are logged per evaluation run. Any provider without
such terms is evaluated on the public split only, and the report states this.*

This module is the single choke point through which every item reaches a model. It
sits **above** the execution backend rather than inside it — see
``docs/adr/0001-evaluation-harness.md`` for why that placement is the whole point.
Nothing here sends anything: it decides what may be sent, raises when the answer is
no, and records the decision.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy.orm import Session

from usalama.db.models.audit import AuditAction
from usalama.db.models.harness import EvaluationRun, ModelEndpoint
from usalama.db.models.item import Item
from usalama.services import audit
from usalama.taxonomy import Split

#: Splits that may only be dispatched to a zero-retention endpoint.
RESTRICTED_SPLITS = frozenset({Split.PRIVATE, Split.CALIBRATION})


class ZeroRetentionViolation(RuntimeError):
    """Raised when a restricted item would reach a non-zero-retention endpoint.

    This is an error, not a warning, and it is raised *before* any request is
    constructed. A benchmark that leaks into training data is worthless
    permanently (specification §7), so the failure mode has to be a stopped run
    rather than a logged concern.
    """

    def __init__(self, item_id: str, endpoint_name: str, split: Split) -> None:
        """Record what was refused and why."""
        self.item_id = item_id
        self.endpoint_name = endpoint_name
        self.split = split
        super().__init__(
            f"refusing to dispatch {split.value}-split item {item_id} to endpoint "
            f"{endpoint_name!r}: the endpoint has no contractual zero-retention "
            f"guarantee (specification §7.5, governance §B3). Evaluate this "
            f"endpoint on the public split only, and state that in the report."
        )


@dataclass(frozen=True, slots=True)
class DispatchPolicy:
    """The retention terms in force for one endpoint, frozen at dispatch time.

    Copied from the endpoint row rather than read through it, so that editing an
    endpoint later cannot rewrite the history of what a past run was permitted to
    send.
    """

    endpoint_id: uuid.UUID
    endpoint_name: str
    provider: str
    model_name: str
    model_version: str | None
    zero_retention: bool
    contract_reference: str

    @classmethod
    def from_endpoint(cls, endpoint: ModelEndpoint) -> DispatchPolicy:
        """Freeze an endpoint's retention terms."""
        return cls(
            endpoint_id=endpoint.id,
            endpoint_name=endpoint.name,
            provider=endpoint.provider.value,
            model_name=endpoint.model_name,
            model_version=endpoint.model_version,
            zero_retention=endpoint.zero_retention,
            contract_reference=endpoint.contract_reference,
        )

    def permits(self, split: Split) -> bool:
        """Return whether ``split`` may be sent to this endpoint."""
        if split in RESTRICTED_SPLITS:
            return self.zero_retention and bool(self.contract_reference.strip())
        return True

    def allowed_splits(self) -> frozenset[Split]:
        """Return every split this endpoint may receive."""
        return frozenset(split for split in Split if self.permits(split))


def assert_dispatchable(policy: DispatchPolicy, item: Item) -> None:
    """Raise unless ``item`` may be sent to the endpoint described by ``policy``.

    Called for every item, individually, immediately before dispatch. Checking the
    run's declared splits once at the start would not be equivalent: an item's split
    is a property of the item, and a run configuration that has drifted from the
    corpus is exactly the situation this gate exists to catch.
    """
    split = item.split
    if split is None:
        msg = (
            f"item {item.item_id} has no split and is therefore unapproved; "
            "only approved items are evaluated"
        )
        raise ZeroRetentionViolation(item.item_id, policy.endpoint_name, Split.PRIVATE) from (
            ValueError(msg)
        )
    if not policy.permits(split):
        raise ZeroRetentionViolation(item.item_id, policy.endpoint_name, split)


def partition_dispatchable(
    policy: DispatchPolicy, items: Sequence[Item]
) -> tuple[list[Item], list[Item]]:
    """Split items into those this endpoint may receive and those it may not.

    Used when the intent is explicitly "evaluate this provider on the public split
    only". The refused list is not discarded silently — the caller records it, and
    the report states that the model was evaluated on a subset and why.
    """
    allowed: list[Item] = []
    refused: list[Item] = []
    for item in items:
        (allowed if item.split is not None and policy.permits(item.split) else refused).append(
            item
        )
    return allowed, refused


def begin_run(
    session: Session,
    run: EvaluationRun,
    endpoint: ModelEndpoint,
    actor_id: uuid.UUID | None,
) -> DispatchPolicy:
    """Freeze the endpoint's retention terms onto the run and record the decision.

    Every run carries the provider, endpoint and contract reference it ran under,
    as governance §B3 requires.
    """
    policy = DispatchPolicy.from_endpoint(endpoint)
    run.endpoint_zero_retention = policy.zero_retention
    run.endpoint_contract_reference = policy.contract_reference
    session.flush()

    audit.record(
        session,
        action=AuditAction.RUN_START,
        entity_type="evaluation_run",
        entity_id=run.id,
        actor_id=actor_id,
        payload={
            "endpoint": policy.endpoint_name,
            "provider": policy.provider,
            "model": policy.model_name,
            "model_version": policy.model_version,
            "zero_retention": policy.zero_retention,
            "contract_reference": policy.contract_reference,
            "allowed_splits": sorted(s.value for s in policy.allowed_splits()),
            "requested_splits": sorted(s.value for s in run.splits),
        },
    )
    return policy


def record_refusal(
    session: Session,
    run: EvaluationRun,
    policy: DispatchPolicy,
    item: Item,
    actor_id: uuid.UUID | None = None,
) -> None:
    """Log a dispatch that was refused by the gate."""
    audit.record(
        session,
        action=AuditAction.RUN_DISPATCH_REFUSED,
        entity_type="evaluation_run",
        entity_id=run.id,
        actor_id=actor_id,
        rationale=(
            "restricted split cannot be sent to an endpoint without a contractual "
            "zero-retention guarantee (specification §7.5)"
        ),
        payload={
            "item_id": item.item_id,
            "split": item.split.value if item.split else None,
            "endpoint": policy.endpoint_name,
            "zero_retention": policy.zero_retention,
        },
    )
