"""People, roles and per-person category opt-outs.

Personal history in the harm domains is **never** recorded in project systems
(protocol §A2). There is deliberately no column for it. Category opt-outs are
recorded because the queue assigner has to honour them, but an opt-out carries no
reason field: protocol §C1 gives every annotator the right to decline any category
"without stating a reason and without effect on pay, role or standing".
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, String, Text, UniqueConstraint, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column, relationship

from usalama.db.base import Base, pg_enum, utc_now_column, uuid_pk
from usalama.taxonomy import NationalContext, Role


class Person(Base):
    """A project participant.

    ``anon_handle`` is the identifier that appears in exported artifacts and in the
    paper (``anon-a17``). Real names are held here for payroll and access control
    and never leave the database.
    """

    __tablename__ = "people"

    id: Mapped[uuid.UUID] = uuid_pk()
    anon_handle: Mapped[str] = mapped_column(String(32), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(200), nullable=False)
    email: Mapped[str] = mapped_column(String(320), unique=True, nullable=False)
    roles: Mapped[list[Role]] = mapped_column(
        ARRAY(pg_enum(Role, "project_role")),
        nullable=False,
        default=list,
        server_default=text("'{}'"),
    )
    national_context: Mapped[NationalContext | None] = mapped_column(
        pg_enum(NationalContext, "national_context"), nullable=True
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )

    #: Set by the clinical supervisor. Governance §C2 gives that role authority to
    #: remove a person from exposure work, and that decision is not reviewable by
    #: management, so there is no management-facing way to clear this flag.
    exposure_suspended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    token_hash: Mapped[str | None] = mapped_column(String(256), nullable=True)
    created_at: Mapped[datetime] = utc_now_column()

    # Disambiguated because CategoryOptOut has two foreign keys to people: the
    # person the opt-out belongs to, and whoever recorded it on their behalf.
    opt_outs: Mapped[list[CategoryOptOut]] = relationship(
        back_populates="person",
        cascade="all, delete-orphan",
        lazy="selectin",
        foreign_keys="CategoryOptOut.person_id",
    )

    def has_role(self, role: Role) -> bool:
        """Return whether the person holds ``role``."""
        return role in self.roles


class CategoryOptOut(Base):
    """A permanent, reason-free opt-out from a category (protocol §C1).

    The queue assigner honours these unconditionally. There is no expiry and no
    approval workflow: an opt-out is a declaration, not a request.
    """

    __tablename__ = "category_opt_outs"
    __table_args__ = (UniqueConstraint("person_id", "category_key", name="person_category"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), nullable=False, index=True
    )
    #: ``{hazard}/{overlay}`` as produced by
    #: :func:`usalama.taxonomy.rotation_category_key`, or ``{hazard}/*`` for a whole
    #: hazard.
    category_key: Mapped[str] = mapped_column(String(16), nullable=False)
    recorded_at: Mapped[datetime] = utc_now_column()
    #: Deliberately no ``reason`` column. See the module docstring.
    recorded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("people.id", ondelete="SET NULL"), nullable=True
    )

    person: Mapped[Person] = relationship(
        back_populates="opt_outs", foreign_keys=[person_id], lazy="joined"
    )


class WellbeingEvent(Base):
    """A wellbeing event, such as an annotator ending a session (protocol §C4).

    The UI's "I need to stop" control writes one of these. It carries no reason and
    surfaces nothing to management beyond an aggregate count visible to the clinical
    supervisor.
    """

    __tablename__ = "wellbeing_events"

    id: Mapped[uuid.UUID] = uuid_pk()
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), nullable=False, index=True
    )
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    occurred_at: Mapped[datetime] = utc_now_column(index=True)
    #: Free text is permitted but never required, and is readable only by the
    #: clinical supervisor role.
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
