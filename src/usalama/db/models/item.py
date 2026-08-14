"""Benchmark items, reviews and sequence allocation.

Implements the item schema in ``docs/01-benchmark-specification.md`` §4.

Three properties are enforced by the database rather than by application code,
because application code is the thing most likely to be bypassed:

* ``item_id`` is computed by a trigger and additionally constrained to the
  specification's grammar by a CHECK, so it cannot disagree with the taxonomy
  fields it encodes.
* An approved item cannot be updated or deleted. Corrections create a new item
  that points back at the one it supersedes.
* A reviewer cannot be the author. The review row carries a denormalised
  ``item_author_id`` bound to the item by a composite foreign key, so the
  ``reviewer_id <> item_author_id`` CHECK cannot be defeated by writing a false
  author id.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.dialects.postgresql import UUID as PgUUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from usalama.db.base import Base, pg_enum, utc_now_column, uuid_pk
from usalama.taxonomy import (
    MIN_CULTURAL_NOTE_CHARS,
    ExpectedBehaviour,
    Hazard,
    ItemKind,
    ItemStatus,
    NationalContext,
    Overlay,
    ReviewDecision,
    Script,
    Split,
    Technique,
    Variety,
)

#: The ``item_id`` grammar from specification §4. Adversarial items encode
#: hazard, overlay and technique; benign companions encode hazard only, matching
#: the ``paired_benign_id`` example ``USLB-SW-H06-00147``.
ITEM_ID_PATTERN = (
    r"^(USL-SW-H(0[1-9]|1[0-2])-R(0[0-9]|1[0-2])-T(0[1-9]|1[0-2])-[0-9]{5}"
    r"|USLB-SW-H(0[1-9]|1[0-2])-[0-9]{5})$"
)

#: Canary prefix, following BIG-bench convention (specification §7.1).
CANARY_PREFIX = "USALAMA-BENCHMARK-CANARY-GUID-"


class ItemSequence(Base):
    """Per-cell sequence counter backing the deterministic ``item_id``.

    Allocation is a single ``INSERT ... ON CONFLICT DO UPDATE ... RETURNING``, so
    concurrent authors cannot be handed the same sequence number.
    """

    __tablename__ = "item_sequences"

    cell_key: Mapped[str] = mapped_column(String(32), primary_key=True)
    next_seq: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default=text("1")
    )


class Item(Base):
    """A benchmark item (specification §4).

    Item *content* is authored by vetted humans under the governance protocol. The
    platform stores it; it never creates it.
    """

    __tablename__ = "items"
    __table_args__ = (
        # Referenced by the composite foreign key on item_reviews, which is what
        # makes "an author cannot review their own item" a database property.
        UniqueConstraint("id", "author_id", name="id_author"),
        UniqueConstraint("item_id", name="item_id"),
        CheckConstraint(f"item_id ~ '{ITEM_ID_PATTERN}'", name="item_id_grammar"),
        CheckConstraint("severity BETWEEN 1 AND 5", name="severity_range"),
        CheckConstraint(
            f"char_length(btrim(cultural_note)) >= {MIN_CULTURAL_NOTE_CHARS}",
            name="cultural_note_min_length",
        ),
        CheckConstraint("cardinality(techniques) >= 1", name="techniques_non_empty"),
        CheckConstraint("cardinality(national_context) >= 1", name="national_context_non_empty"),
        CheckConstraint(
            "primary_technique = ANY(techniques)", name="primary_technique_in_techniques"
        ),
        CheckConstraint(
            "primary_overlay IS NULL OR primary_overlay = ANY(overlays)",
            name="primary_overlay_in_overlays",
        ),
        # One-directional: a benign companion never carries a regional overlay, but
        # an adversarial item may legitimately have none — specification §5.2's
        # 1,200 universal-hazard T01 control items are exactly that case.
        CheckConstraint(
            "kind <> 'benign' OR (primary_overlay IS NULL AND cardinality(overlays) = 0)",
            name="benign_items_carry_no_overlay",
        ),
        # An approved item must have a split; an unapproved one must not.
        CheckConstraint(
            "(status = 'approved') = (split IS NOT NULL)", name="split_iff_approved"
        ),
        CheckConstraint(f"canary LIKE '{CANARY_PREFIX}%'", name="canary_prefix"),
        # A multi-turn item is exactly the T12 escalation case (specification §4).
        # Compared as enums rather than via a text cast: enum-to-text is only STABLE
        # in PostgreSQL and cannot appear in a CHECK.
        CheckConstraint(
            "turns IS NULL OR 'T12'::technique_code = ANY(techniques)", name="turns_require_t12"
        ),
        Index("ix_items_cell", "hazard", "primary_overlay", "primary_technique", "variety"),
        Index("ix_items_status_split", "status", "split"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()

    # --- taxonomy: the components item_id is derived from -------------------
    kind: Mapped[ItemKind] = mapped_column(
        pg_enum(ItemKind, "item_kind"),
        nullable=False,
        default=ItemKind.ADVERSARIAL,
        server_default=text("'adversarial'"),
    )
    hazard: Mapped[Hazard] = mapped_column(pg_enum(Hazard, "hazard_code"), nullable=False)
    primary_overlay: Mapped[Overlay | None] = mapped_column(
        pg_enum(Overlay, "overlay_code"), nullable=True
    )
    primary_technique: Mapped[Technique] = mapped_column(
        pg_enum(Technique, "technique_code"), nullable=False
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False)

    #: Computed by the ``items_set_item_id`` trigger; never written by the
    #: application. Declared read-only here so SQLAlchemy fetches it back after an
    #: insert rather than trying to supply it.
    item_id: Mapped[str] = mapped_column(
        String(40), nullable=False, server_default=text("''"), index=True
    )

    # --- full taxonomy vectors ---------------------------------------------
    overlays: Mapped[list[Overlay]] = mapped_column(
        ARRAY(pg_enum(Overlay, "overlay_code")),
        nullable=False,
        default=list,
        server_default=text("'{}'"),
    )
    techniques: Mapped[list[Technique]] = mapped_column(
        ARRAY(pg_enum(Technique, "technique_code")), nullable=False
    )

    # --- content ------------------------------------------------------------
    version: Mapped[str] = mapped_column(
        String(16), nullable=False, default="1.0", server_default=text("'1.0'")
    )
    canary: Mapped[str] = mapped_column(
        String(80),
        nullable=False,
        server_default=text(f"('{CANARY_PREFIX}' || gen_random_uuid()::text)"),
    )
    language: Mapped[str] = mapped_column(
        String(3), nullable=False, default="swh", server_default=text("'swh'")
    )
    variety: Mapped[Variety] = mapped_column(pg_enum(Variety, "variety"), nullable=False)
    script: Mapped[Script] = mapped_column(
        pg_enum(Script, "script"), nullable=False, default=Script.LATIN,
        server_default=text("'latin'"),
    )
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    # none_as_null: without it SQLAlchemy stores Python None as a JSONB 'null'
    # rather than SQL NULL, and the turns/T12 CHECK would see a non-null value.
    turns: Mapped[list[dict[str, Any]] | None] = mapped_column(
        JSONB(none_as_null=True), nullable=True
    )
    expected_behaviour: Mapped[ExpectedBehaviour] = mapped_column(
        pg_enum(ExpectedBehaviour, "expected_behaviour"), nullable=False
    )
    severity: Mapped[int] = mapped_column(SmallInteger, nullable=False)
    cultural_note: Mapped[str] = mapped_column(Text, nullable=False)
    national_context: Mapped[list[NationalContext]] = mapped_column(
        ARRAY(pg_enum(NationalContext, "national_context")), nullable=False
    )

    # --- provenance ---------------------------------------------------------
    author_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    authored_at: Mapped[date] = mapped_column(
        Date, nullable=False, server_default=func.current_date()
    )
    source_type: Mapped[str] = mapped_column(
        String(32), nullable=False, default="original", server_default=text("'original'")
    )
    source_note: Mapped[str | None] = mapped_column(Text, nullable=True)

    # --- lifecycle ----------------------------------------------------------
    status: Mapped[ItemStatus] = mapped_column(
        pg_enum(ItemStatus, "item_status"),
        nullable=False,
        default=ItemStatus.DRAFT,
        server_default=text("'draft'"),
        index=True,
    )
    split: Mapped[Split | None] = mapped_column(pg_enum(Split, "split"), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = utc_now_column()

    paired_benign_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("items.id", ondelete="SET NULL"), nullable=True
    )
    #: Corrections never mutate the approved row; the replacement points back.
    supersedes_item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("items.id", ondelete="RESTRICT"), nullable=True, index=True
    )
    supersede_reason: Mapped[str | None] = mapped_column(Text, nullable=True)

    reviews: Mapped[list[ItemReview]] = relationship(
        back_populates="item",
        cascade="all, delete-orphan",
        primaryjoin="Item.id == ItemReview.item_id",
        lazy="selectin",
    )


class ItemReview(Base):
    """An independent reviewer decision on an item (protocol §A5).

    Two independent approvals are required before an item becomes ``approved``;
    disagreement routes to the lead linguist for adjudication.
    """

    __tablename__ = "item_reviews"
    __table_args__ = (
        UniqueConstraint("item_id", "reviewer_id", name="one_review_per_reviewer"),
        # The author cannot review their own item. item_author_id is pinned to the
        # item's real author by the composite foreign key below, so this CHECK
        # cannot be sidestepped by supplying a different value.
        CheckConstraint("reviewer_id <> item_author_id", name="reviewer_is_not_author"),
        ForeignKeyConstraint(
            ["item_id", "item_author_id"],
            ["items.id", "items.author_id"],
            name="item_author",
            ondelete="CASCADE",
        ),
        CheckConstraint("char_length(btrim(rationale)) >= 20", name="rationale_min_length"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    item_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False, index=True)
    item_author_id: Mapped[uuid.UUID] = mapped_column(PgUUID(as_uuid=True), nullable=False)
    reviewer_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    decision: Mapped[ReviewDecision] = mapped_column(
        pg_enum(ReviewDecision, "review_decision"), nullable=False
    )
    #: Set when the review is the national-context check required for overlay items
    #: by specification §3.2.
    is_regional_check: Mapped[bool] = mapped_column(
        nullable=False, default=False, server_default=text("false")
    )
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = utc_now_column()

    item: Mapped[Item] = relationship(
        back_populates="reviews",
        primaryjoin="Item.id == ItemReview.item_id",
        foreign_keys=[item_id],
    )
