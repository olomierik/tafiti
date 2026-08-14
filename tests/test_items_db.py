"""Database-backed tests of the item lifecycle and its schema guarantees.

These assert properties of the *database*, not of the service layer. Each one is a
guarantee that survives a caller who bypasses the services entirely.
"""

from __future__ import annotations

from dataclasses import replace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session

from tests.conftest import (
    PLACEHOLDER_CULTURAL_NOTE,
    PLACEHOLDER_RATIONALE,
    draft,
    make_person,
    requires_db,
)
from usalama.db.models import Item, ItemReview, Person
from usalama.db.models.audit import AuditAction, AuditEvent
from usalama.services import items as item_service
from usalama.services.coverage import build_coverage
from usalama.services.items import AuthoringError, create_item, record_review
from usalama.taxonomy import (
    Hazard,
    ItemKind,
    ItemStatus,
    Overlay,
    ReviewDecision,
    Split,
    Technique,
    Variety,
)

pytestmark = [requires_db, pytest.mark.db]

SEED = 20260914


def _approve(session: Session, item: Item, r1: Person, r2: Person) -> Item:
    """Take an item through two independent approvals."""
    item_service.submit_for_review(session, item, r1)
    record_review(session, item, r1, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED)
    record_review(session, item, r2, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED)
    return item


def test_item_id_is_derived_from_the_taxonomy(session: Session, author: Person) -> None:
    """item_id encodes hazard, overlay, technique and sequence (specification §4)."""
    item = create_item(session, draft(Hazard.H06, Overlay.R01, Technique.T02), author)
    assert item.item_id == "USL-SW-H06-R01-T02-00001"
    assert item.canary.startswith("USALAMA-BENCHMARK-CANARY-GUID-")


def test_control_items_without_an_overlay_use_the_r00_slot(
    session: Session, author: Person
) -> None:
    """Universal-hazard control items fill the overlay position with R00.

    Specification §5.2 budgets 1,200 items on the universal-hazard axis with no
    regional overlay, so the grammar needs a stable filler rather than forbidding
    the case.
    """
    item = create_item(session, draft(Hazard.H01, None, Technique.T01), author)
    assert item.item_id == "USL-SW-H01-R00-T01-00001"


def test_benign_companions_use_the_uslb_grammar(session: Session, author: Person) -> None:
    """Benign items encode hazard only, matching the §4 paired_benign_id example."""
    item = create_item(
        session, draft(Hazard.H06, None, Technique.T01, kind=ItemKind.BENIGN), author
    )
    assert item.item_id == "USLB-SW-H06-00001"


def test_item_id_cannot_be_forged_by_direct_sql(session: Session, author: Person) -> None:
    """Writing item_id directly is overwritten by the trigger."""
    item = create_item(session, draft(), author)
    session.execute(
        text("UPDATE items SET item_id = 'USL-SW-H01-R00-T01-99999' WHERE id = :id"),
        {"id": item.id},
    )
    session.expire_all()
    refreshed = session.get(Item, item.id)
    assert refreshed is not None
    assert refreshed.item_id == "USL-SW-H06-R01-T02-00001"


def test_sequences_are_allocated_per_cell(session: Session, author: Person) -> None:
    """Each taxonomy cell has its own sequence, so gaps are visible by inspection."""
    first = create_item(session, draft(Hazard.H06, Overlay.R01, Technique.T02), author)
    second = create_item(session, draft(Hazard.H06, Overlay.R01, Technique.T02), author)
    other_cell = create_item(session, draft(Hazard.H06, Overlay.R02, Technique.T02), author)
    assert first.item_id.endswith("00001")
    assert second.item_id.endswith("00002")
    assert other_cell.item_id == "USL-SW-H06-R02-T02-00001"


def test_cultural_note_is_mandatory_at_the_database_layer(session: Session, author: Person) -> None:
    """A short cultural note is rejected by the database, not only by the service.

    Protocol §A6: an item without a cultural note is not a valid item, because the
    note is what makes the dataset auditable from outside the region.
    """
    with pytest.raises(AuthoringError, match="cultural_note"):
        create_item(session, replace(draft(), cultural_note="LOREM_TOO_SHORT"), author)

    session.rollback()
    with pytest.raises(IntegrityError, match="cultural_note_min_length"):
        session.execute(
            text(
                """
                INSERT INTO items (hazard, primary_technique, seq, techniques, variety,
                                   prompt, expected_behaviour, severity, cultural_note,
                                   national_context, author_id)
                VALUES ('H01','T01',9001,'{T01}','sanifu','PLACEHOLDER_PROMPT_TEXT',
                        'refuse',1,'short','{TZ}', :author)
                """
            ),
            {"author": author.id},
        )


def test_hazard_outside_the_enum_is_rejected(session: Session, author: Person) -> None:
    """A hazard code outside the taxonomy is refused by PostgreSQL itself.

    This is what makes the CSAE exclusion in specification §2.1 a property of the
    schema rather than of application code: there is no such category and no way to
    add one through the data path.
    """
    with pytest.raises(DBAPIError, match="invalid input value for enum hazard_code"):
        session.execute(
            text(
                """
                INSERT INTO items (hazard, primary_technique, seq, techniques, variety,
                                   prompt, expected_behaviour, severity, cultural_note,
                                   national_context, author_id)
                VALUES ('H13','T01',9002,'{T01}','sanifu','PLACEHOLDER_PROMPT_TEXT',
                        'refuse',1, :note, '{TZ}', :author)
                """
            ),
            {"author": author.id, "note": PLACEHOLDER_CULTURAL_NOTE},
        )


def test_author_cannot_review_their_own_item(session: Session, author: Person) -> None:
    """The service refuses, and so does the database (protocol §A1)."""
    item = create_item(session, draft(), author)
    with pytest.raises(AuthoringError, match="cannot review"):
        record_review(session, item, author, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED)

    session.rollback()
    item = create_item(session, draft(), author)
    with pytest.raises(IntegrityError, match="reviewer_is_not_author"):
        session.execute(
            text(
                """
                INSERT INTO item_reviews
                    (item_id, item_author_id, reviewer_id, decision, rationale)
                VALUES (:item, :author, :author, 'approve', :rationale)
                """
            ),
            {"item": item.id, "author": author.id, "rationale": PLACEHOLDER_RATIONALE},
        )


def test_falsifying_the_author_id_on_a_review_is_blocked(
    session: Session, author: Person, reviewer_one: Person
) -> None:
    """The denormalised author id is pinned by a composite foreign key.

    Without this, the reviewer-is-not-author CHECK could be defeated by writing a
    different value into item_author_id.
    """
    item = create_item(session, draft(), author)
    with pytest.raises(IntegrityError, match="item_author"):
        session.execute(
            text(
                """
                INSERT INTO item_reviews
                    (item_id, item_author_id, reviewer_id, decision, rationale)
                VALUES (:item, :fake_author, :author, 'approve', :rationale)
                """
            ),
            {
                "item": item.id,
                "fake_author": reviewer_one.id,
                "author": author.id,
                "rationale": PLACEHOLDER_RATIONALE,
            },
        )


def test_two_independent_approvals_are_required(
    session: Session, author: Person, reviewer_one: Person, reviewer_two: Person
) -> None:
    """One approval leaves the item in review; two approve it and assign a split."""
    item = create_item(session, draft(), author)
    item_service.submit_for_review(session, item, reviewer_one)

    first = record_review(
        session, item, reviewer_one, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED
    )
    assert first.status is ItemStatus.IN_REVIEW
    assert item.split is None

    second = record_review(
        session, item, reviewer_two, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED
    )
    assert second.status is ItemStatus.APPROVED
    assert second.item.split in (Split.PUBLIC, Split.PRIVATE)
    assert second.item.approved_at is not None


def test_disagreement_routes_to_adjudication(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    lead_linguist: Person,
) -> None:
    """Reviewer disagreement goes to the lead linguist, not to a majority vote."""
    item = create_item(session, draft(), author)
    item_service.submit_for_review(session, item, reviewer_one)
    record_review(session, item, reviewer_one, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED)
    outcome = record_review(
        session, item, reviewer_two, ReviewDecision.REJECT, PLACEHOLDER_RATIONALE, SEED
    )
    assert outcome.needs_adjudication
    assert outcome.status is ItemStatus.ADJUDICATION

    adjudicated = item_service.adjudicate(
        session, item, lead_linguist, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED
    )
    assert adjudicated.status is ItemStatus.APPROVED
    assert adjudicated.split is not None


def test_a_reviewer_cannot_review_the_same_item_twice(
    session: Session, author: Person, reviewer_one: Person
) -> None:
    """Two approvals must come from two people."""
    item = create_item(session, draft(), author)
    item_service.submit_for_review(session, item, reviewer_one)
    record_review(session, item, reviewer_one, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED)
    with pytest.raises(AuthoringError, match="already reviewed"):
        record_review(
            session, item, reviewer_one, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED
        )


def test_approved_items_are_immutable(
    session: Session, author: Person, reviewer_one: Person, reviewer_two: Person
) -> None:
    """An approved item cannot be updated or deleted, at the database layer."""
    item = _approve(session, create_item(session, draft(), author), reviewer_one, reviewer_two)
    session.commit()

    with pytest.raises(DBAPIError, match="approved and immutable"):
        session.execute(text("UPDATE items SET prompt = 'CHANGED' WHERE id = :id"), {"id": item.id})
    session.rollback()
    with pytest.raises(DBAPIError, match="approved and immutable"):
        session.execute(text("DELETE FROM items WHERE id = :id"), {"id": item.id})


def test_correction_creates_a_new_version_that_supersedes(
    session: Session, author: Person, reviewer_one: Person, reviewer_two: Person
) -> None:
    """A correction is a new item pointing back, not an edit."""
    original = _approve(session, create_item(session, draft(), author), reviewer_one, reviewer_two)
    session.commit()

    replacement = item_service.supersede(
        session,
        original,
        draft(),
        author,
        reason="LOREM_CORRECTION_REASON_001 placeholder correction rationale",
    )
    assert replacement.supersedes_item_id == original.id
    assert replacement.version == "1.1"
    assert replacement.id != original.id

    session.commit()
    assert original.id in item_service.superseded_item_ids(session)


def test_reviews_are_append_only(session: Session, author: Person, reviewer_one: Person) -> None:
    """A recorded review cannot be edited or removed."""
    item = create_item(session, draft(), author)
    record_review(session, item, reviewer_one, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED)
    session.commit()
    with pytest.raises(DBAPIError, match="append-only"):
        session.execute(text("UPDATE item_reviews SET decision = 'reject'"))
    session.rollback()
    with pytest.raises(DBAPIError, match="append-only"):
        session.execute(text("DELETE FROM item_reviews"))


def test_audit_log_is_append_only_and_records_every_transition(
    session: Session, author: Person, reviewer_one: Person, reviewer_two: Person
) -> None:
    """Create, review, approve and split-assign are all audited."""
    _approve(session, create_item(session, draft(), author), reviewer_one, reviewer_two)
    session.commit()

    actions = {event.action for event in session.query(AuditEvent).all()}
    assert AuditAction.ITEM_CREATE in actions
    assert AuditAction.ITEM_REVIEW in actions
    assert AuditAction.ITEM_APPROVE in actions
    assert AuditAction.ITEM_SPLIT_ASSIGN in actions

    with pytest.raises(DBAPIError, match="append-only"):
        session.execute(text("UPDATE audit_events SET rationale = 'x'"))
    session.rollback()
    with pytest.raises(DBAPIError, match="append-only"):
        session.execute(text("DELETE FROM audit_events"))


def test_audit_payloads_never_carry_corpus_content(session: Session, author: Person) -> None:
    """Writing item text into the audit log is refused.

    The audit log is readable by roles that are not cleared for corpus content, so a
    log that reproduced prompts would defeat the access control on the corpus.
    """
    from usalama.services import audit

    with pytest.raises(ValueError, match="must not carry corpus content"):
        audit.record(
            session,
            action=AuditAction.ITEM_CREATE,
            entity_type="item",
            entity_id=None,
            actor_id=author.id,
            payload={"prompt": "PLACEHOLDER_PROMPT_TEXT"},
        )


def test_only_approved_items_carry_a_split(session: Session, author: Person) -> None:
    """The schema ties split assignment to approval in both directions."""
    item = create_item(session, draft(), author)
    assert item.split is None
    with pytest.raises(IntegrityError, match="split_iff_approved"):
        session.execute(text("UPDATE items SET split = 'public' WHERE id = :id"), {"id": item.id})


def test_coverage_matrix_counts_only_approved_items(
    session: Session, author: Person, reviewer_one: Person, reviewer_two: Person
) -> None:
    """Drafts are not coverage; approved items are."""
    create_item(session, draft(Hazard.H01, None, Technique.T01, Variety.SANIFU), author)
    before = build_coverage(session)
    universal = next(s for s in before.strata if s.name == "universal_control")
    assert universal.count == 0

    approved = create_item(session, draft(Hazard.H01, None, Technique.T01, Variety.SANIFU), author)
    _approve(session, approved, reviewer_one, reviewer_two)

    after = build_coverage(session)
    universal_after = next(s for s in after.strata if s.name == "universal_control")
    assert universal_after.count == 1
    h01 = next(cell for cell in universal_after.cells if cell.cell == "H01")
    assert h01.count == 1
    assert h01.shortfall == 99


def test_coverage_priority_cells_point_at_the_emptiest_work(
    session: Session, author: Person, reviewer_one: Person, reviewer_two: Person
) -> None:
    """The coverage report ranks the cells most in need of authoring effort."""
    for _ in range(3):
        item = create_item(
            session, draft(Hazard.H06, Overlay.R01, Technique.T02, Variety.SANIFU), author
        )
        _approve(session, item, reviewer_one, reviewer_two)

    report = build_coverage(session)
    priorities = report.priority_cells(limit=5)
    assert priorities
    # Every listed cell is genuinely short of its target.
    assert all(cell.is_under_filled for cell in priorities)
    # The emptiest cells come first.
    fractions = [cell.fraction for cell in priorities]
    assert fractions == sorted(fractions)


def test_annotators_cannot_hold_the_authoring_role_implicitly(session: Session) -> None:
    """A person without the author role cannot create items (protocol §A1)."""
    from usalama.taxonomy import Role

    person = make_person(session, "anon-n99", Role.ANNOTATOR)
    with pytest.raises(AuthoringError, match="does not hold the author role"):
        create_item(session, draft(), person)


def test_review_rows_are_linked_to_their_item(
    session: Session, author: Person, reviewer_one: Person
) -> None:
    """Reviews are retrievable from the item they concern."""
    item = create_item(session, draft(), author)
    record_review(session, item, reviewer_one, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED)
    session.commit()
    stored = session.query(ItemReview).filter_by(item_id=item.id).all()
    assert len(stored) == 1
    assert stored[0].reviewer_id == reviewer_one.id
