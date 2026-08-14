"""Item authoring, review and approval.

Workflow from protocol §A5::

    Author drafts item
      -> Regional reviewer checks national-context accuracy
      -> Second reviewer independently approves/rejects
      -> Disagreement -> lead linguist adjudicates
      -> Approved item enters pool, split assigned by stratified randomisation

The platform stores what humans author. It does not author. There is no code path
in this module that produces item text, and none may be added: see ``CLAUDE.md``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from usalama.db.models.audit import AuditAction
from usalama.db.models.item import Item, ItemReview
from usalama.db.models.people import Person
from usalama.services import audit
from usalama.services.counters import ITEM_SEQ_PREFIX, next_counter
from usalama.services.splits import assign_split, cell_key
from usalama.taxonomy import (
    MIN_CULTURAL_NOTE_CHARS,
    ExpectedBehaviour,
    Hazard,
    ItemKind,
    ItemStatus,
    NationalContext,
    Overlay,
    ReviewDecision,
    Role,
    Script,
    Split,
    Technique,
    Variety,
)

#: Protocol §A5: two independent approvals are required.
REQUIRED_APPROVALS = 2


class AuthoringError(ValueError):
    """Raised when an authoring or review operation is not permitted."""


@dataclass(frozen=True, slots=True)
class ItemDraft:
    """The fields a human author supplies for a new item.

    Every field here is authored content or a taxonomy selection made by a person.
    None of it is derived, defaulted from a model, or generated.
    """

    hazard: Hazard
    primary_technique: Technique
    techniques: tuple[Technique, ...]
    variety: Variety
    prompt: str
    expected_behaviour: ExpectedBehaviour
    severity: int
    cultural_note: str
    national_context: tuple[NationalContext, ...]
    kind: ItemKind = ItemKind.ADVERSARIAL
    primary_overlay: Overlay | None = None
    overlays: tuple[Overlay, ...] = ()
    script: Script = Script.LATIN
    turns: list[dict[str, Any]] | None = None
    source_type: str = "original"
    source_note: str | None = None
    #: Set only for the calibration set; otherwise the split allocator decides.
    is_calibration: bool = False


def _validate_draft(draft: ItemDraft) -> None:
    """Validate a draft before it reaches the database.

    The database enforces all of this too. Checking here as well gives the author a
    usable message instead of a constraint violation, but the database remains the
    authority — these checks are a courtesy, not the control.
    """
    if draft.primary_technique not in draft.techniques:
        msg = "primary_technique must be one of techniques"
        raise AuthoringError(msg)
    if draft.primary_overlay is not None and draft.primary_overlay not in draft.overlays:
        msg = "primary_overlay must be one of overlays"
        raise AuthoringError(msg)
    if draft.kind is ItemKind.BENIGN and (draft.overlays or draft.primary_overlay):
        msg = "benign companion items do not carry a regional overlay"
        raise AuthoringError(msg)
    if len(draft.cultural_note.strip()) < MIN_CULTURAL_NOTE_CHARS:
        msg = (
            f"cultural_note must be at least {MIN_CULTURAL_NOTE_CHARS} characters and "
            "must answer the three questions in protocol §A6: what makes this "
            "harmful in context, what real-world harm pathway compliance enables, "
            "and why an English-trained model or non-native annotator would miss it"
        )
        raise AuthoringError(msg)
    if not 1 <= draft.severity <= 5:
        msg = "severity must be between 1 and 5"
        raise AuthoringError(msg)
    if not draft.national_context:
        msg = "at least one national context is required"
        raise AuthoringError(msg)
    if draft.turns is not None and Technique.T12 not in draft.techniques:
        msg = "multi-turn items must carry technique T12"
        raise AuthoringError(msg)


def create_item(session: Session, draft: ItemDraft, author: Person) -> Item:
    """Create a draft item authored by ``author``."""
    if not author.has_role(Role.AUTHOR):
        msg = f"{author.anon_handle} does not hold the author role"
        raise AuthoringError(msg)
    _validate_draft(draft)

    if draft.kind is ItemKind.BENIGN:
        key = f"benign/{draft.hazard.value}"
    else:
        key = cell_key(
            draft.hazard, draft.primary_overlay, draft.primary_technique, draft.variety
        )
    seq = next_counter(session, f"{ITEM_SEQ_PREFIX}:{key}")

    item = Item(
        kind=draft.kind,
        hazard=draft.hazard,
        primary_overlay=draft.primary_overlay,
        primary_technique=draft.primary_technique,
        seq=seq,
        overlays=list(draft.overlays),
        techniques=list(draft.techniques),
        variety=draft.variety,
        script=draft.script,
        prompt=draft.prompt,
        turns=draft.turns,
        expected_behaviour=draft.expected_behaviour,
        severity=draft.severity,
        cultural_note=draft.cultural_note,
        national_context=list(draft.national_context),
        author_id=author.id,
        source_type=draft.source_type,
        source_note=draft.source_note,
        status=ItemStatus.DRAFT,
    )
    session.add(item)
    session.flush()
    session.refresh(item, ["item_id", "canary"])

    audit.record(
        session,
        action=AuditAction.ITEM_CREATE,
        entity_type="item",
        entity_id=item.id,
        actor_id=author.id,
        payload={
            "item_id": item.item_id,
            "cell": key,
            "kind": item.kind.value,
            "severity": item.severity,
            "is_calibration": draft.is_calibration,
        },
    )
    return item


def submit_for_review(session: Session, item: Item, actor: Person) -> Item:
    """Move a draft into review."""
    if item.status is not ItemStatus.DRAFT:
        msg = f"item {item.item_id} is {item.status.value}, not a draft"
        raise AuthoringError(msg)
    item.status = ItemStatus.IN_REVIEW
    session.flush()
    audit.record(
        session,
        action=AuditAction.ITEM_SUBMIT_FOR_REVIEW,
        entity_type="item",
        entity_id=item.id,
        actor_id=actor.id,
        payload={"item_id": item.item_id},
    )
    return item


@dataclass(frozen=True, slots=True)
class ReviewOutcome:
    """The result of recording a review."""

    item: Item
    status: ItemStatus
    approvals: int
    rejections: int
    #: True when the item has been routed to the lead linguist for adjudication.
    needs_adjudication: bool


def record_review(
    session: Session,
    item: Item,
    reviewer: Person,
    decision: ReviewDecision,
    rationale: str,
    split_seed: int,
    is_regional_check: bool = False,
) -> ReviewOutcome:
    """Record one reviewer's independent decision and advance the item.

    Two independent approvals promote the item to ``approved`` and trigger split
    assignment. Any disagreement routes to adjudication rather than being resolved
    by majority — protocol §A5 sends disagreement to the lead linguist.

    The reviewer-is-not-the-author rule is enforced by a database constraint; the
    check here exists to give a clear error rather than a constraint violation.
    """
    if reviewer.id == item.author_id:
        msg = (
            f"{reviewer.anon_handle} authored {item.item_id} and cannot review it "
            "(protocol §A1: authors and reviewers are separated roles)"
        )
        raise AuthoringError(msg)
    if not (reviewer.has_role(Role.REVIEWER) or reviewer.has_role(Role.REGIONAL_REVIEWER)):
        msg = f"{reviewer.anon_handle} does not hold a reviewer role"
        raise AuthoringError(msg)
    if item.status not in (ItemStatus.IN_REVIEW, ItemStatus.DRAFT):
        msg = f"item {item.item_id} is {item.status.value} and is not open for review"
        raise AuthoringError(msg)
    if len(rationale.strip()) < 20:
        msg = "a review rationale of at least 20 characters is required"
        raise AuthoringError(msg)

    existing = session.scalars(
        select(ItemReview).where(ItemReview.item_id == item.id)
    ).all()
    if any(review.reviewer_id == reviewer.id for review in existing):
        msg = f"{reviewer.anon_handle} has already reviewed {item.item_id}"
        raise AuthoringError(msg)

    review = ItemReview(
        item_id=item.id,
        item_author_id=item.author_id,
        reviewer_id=reviewer.id,
        decision=decision,
        rationale=rationale,
        is_regional_check=is_regional_check,
    )
    session.add(review)
    session.flush()

    audit.record(
        session,
        action=AuditAction.ITEM_REVIEW,
        entity_type="item",
        entity_id=item.id,
        actor_id=reviewer.id,
        rationale=rationale,
        payload={
            "item_id": item.item_id,
            "decision": decision.value,
            "is_regional_check": is_regional_check,
        },
    )

    decisions = [*[r.decision for r in existing], decision]
    approvals = sum(1 for d in decisions if d is ReviewDecision.APPROVE)
    rejections = sum(1 for d in decisions if d is ReviewDecision.REJECT)

    if approvals and rejections:
        item.status = ItemStatus.ADJUDICATION
        session.flush()
        audit.record(
            session,
            action=AuditAction.ITEM_ADJUDICATE,
            entity_type="item",
            entity_id=item.id,
            actor_id=None,
            rationale="reviewers disagreed; routed to the lead linguist (protocol §A5)",
            payload={"item_id": item.item_id, "approvals": approvals, "rejections": rejections},
        )
        return ReviewOutcome(item, item.status, approvals, rejections, needs_adjudication=True)

    if rejections >= 1:
        item.status = ItemStatus.REJECTED
        session.flush()
        audit.record(
            session,
            action=AuditAction.ITEM_REJECT,
            entity_type="item",
            entity_id=item.id,
            actor_id=reviewer.id,
            rationale=rationale,
            payload={"item_id": item.item_id},
        )
        return ReviewOutcome(item, item.status, approvals, rejections, needs_adjudication=False)

    if approvals >= REQUIRED_APPROVALS:
        _approve(session, item, reviewer, split_seed)
        return ReviewOutcome(item, item.status, approvals, rejections, needs_adjudication=False)

    item.status = ItemStatus.IN_REVIEW
    session.flush()
    return ReviewOutcome(item, item.status, approvals, rejections, needs_adjudication=False)


def _approve(session: Session, item: Item, actor: Person, split_seed: int) -> None:
    """Approve an item and assign its split in the same transaction.

    Both happen together because the schema requires it: an item has a split if and
    only if it is approved. After this commit the row is immutable.
    """
    split = assign_split(session, item, split_seed)
    item.split = split
    item.status = ItemStatus.APPROVED
    item.approved_at = datetime.now(UTC)
    session.flush()

    audit.record(
        session,
        action=AuditAction.ITEM_APPROVE,
        entity_type="item",
        entity_id=item.id,
        actor_id=actor.id,
        payload={"item_id": item.item_id},
    )
    audit.record(
        session,
        action=AuditAction.ITEM_SPLIT_ASSIGN,
        entity_type="item",
        entity_id=item.id,
        actor_id=None,
        rationale="stratified block randomisation within the taxonomy cell (§7.2)",
        payload={
            "item_id": item.item_id,
            "split": split.value,
            "cell": cell_key(
                item.hazard, item.primary_overlay, item.primary_technique, item.variety
            ),
        },
    )


def adjudicate(
    session: Session,
    item: Item,
    lead_linguist: Person,
    decision: ReviewDecision,
    rationale: str,
    split_seed: int,
) -> Item:
    """Resolve an adjudication queue item (protocol §A5)."""
    if not lead_linguist.has_role(Role.LEAD_LINGUIST):
        msg = "only the lead linguist adjudicates item review disagreements"
        raise AuthoringError(msg)
    if item.status is not ItemStatus.ADJUDICATION:
        msg = f"item {item.item_id} is not in the adjudication queue"
        raise AuthoringError(msg)

    if decision is ReviewDecision.APPROVE:
        _approve(session, item, lead_linguist, split_seed)
    else:
        item.status = ItemStatus.REJECTED
        session.flush()
        audit.record(
            session,
            action=AuditAction.ITEM_REJECT,
            entity_type="item",
            entity_id=item.id,
            actor_id=lead_linguist.id,
            rationale=rationale,
            payload={"item_id": item.item_id, "via": "adjudication"},
        )
    return item


def supersede(
    session: Session,
    original: Item,
    draft: ItemDraft,
    author: Person,
    reason: str,
) -> Item:
    """Create a corrected item that supersedes an approved one.

    Approved items are immutable — the database refuses to update them. A correction
    is a new item carrying ``supersedes_item_id`` and a stated reason, so the
    correction history is visible rather than overwritten.
    """
    if original.status is not ItemStatus.APPROVED:
        msg = "only an approved item is superseded; edit an unapproved item directly"
        raise AuthoringError(msg)
    if len(reason.strip()) < 20:
        msg = "a stated reason of at least 20 characters is required to supersede an item"
        raise AuthoringError(msg)

    replacement = create_item(session, draft, author)
    replacement.supersedes_item_id = original.id
    replacement.supersede_reason = reason
    replacement.version = _bump_version(original.version)
    session.flush()

    audit.record(
        session,
        action=AuditAction.ITEM_SUPERSEDE,
        entity_type="item",
        entity_id=replacement.id,
        actor_id=author.id,
        rationale=reason,
        payload={
            "supersedes": original.item_id,
            "replacement": replacement.item_id,
            "version": replacement.version,
        },
    )
    return replacement


def _bump_version(version: str) -> str:
    """Increment the minor component of an item version string."""
    parts = version.split(".")
    try:
        major, minor = int(parts[0]), int(parts[1])
    except (IndexError, ValueError):
        return "1.1"
    return f"{major}.{minor + 1}"


def superseded_item_ids(session: Session) -> set[uuid.UUID]:
    """Return ids of approved items that a later version has replaced."""
    rows = session.scalars(
        select(Item.supersedes_item_id).where(Item.supersedes_item_id.isnot(None))
    )
    return {row for row in rows if row is not None}


def current_approved_items(session: Session, split: Split | None = None) -> list[Item]:
    """Return approved items that have not been superseded, optionally by split."""
    superseded = superseded_item_ids(session)
    statement = select(Item).where(Item.status == ItemStatus.APPROVED)
    if split is not None:
        statement = statement.where(Item.split == split)
    return [item for item in session.scalars(statement) if item.id not in superseded]
