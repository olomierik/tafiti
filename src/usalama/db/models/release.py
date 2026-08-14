"""Releases, errata and private-split access control.

Specification §8 and build plan Phase 5. Semantic versioning is enforced by the
release tooling: any change to the taxonomy or the scoring scale is a major
version, item additions within existing cells are minor, corrections are patch with
an errata log.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from usalama.db.base import Base, utc_now_column, uuid_pk


class Release(Base):
    """A published release of the benchmark."""

    __tablename__ = "releases"
    __table_args__ = (
        UniqueConstraint("version", name="release_version"),
        CheckConstraint(r"version ~ '^[0-9]+\.[0-9]+\.[0-9]+$'", name="semver_format"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    #: SHA-256 over the sorted taxonomy enum values. A change here forces a major
    #: version bump; the release tool refuses otherwise.
    taxonomy_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    #: SHA-256 over the scoring scale definition, for the same reason.
    scoring_fingerprint: Mapped[str] = mapped_column(String(64), nullable=False)
    code_commit: Mapped[str | None] = mapped_column(String(40), nullable=True)
    #: Filename to SHA-256 for every exported artifact.
    artifact_digests: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = utc_now_column()


class Erratum(Base):
    """A public correction to a released artifact (specification §8)."""

    __tablename__ = "errata"
    __table_args__ = (Index("ix_errata_release", "release_version"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    release_version: Mapped[str] = mapped_column(String(32), nullable=False)
    #: The public ``item_id`` affected, where the erratum concerns a single item.
    item_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    detail: Mapped[str] = mapped_column(Text, nullable=False)
    #: Errata are published (specification §8). This flag exists only to stage an
    #: entry before the release goes out, never to suppress one afterwards.
    is_published: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    recorded_by_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("people.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = utc_now_column()


class PrivateAccessGrant(Base):
    """Time-limited access to the private split under contract (governance §B3).

    Access is granted to *named individuals*, is logged, and expires automatically.
    Revocation is a timestamp rather than a deletion so the access history survives.
    """

    __tablename__ = "private_access_grants"
    __table_args__ = (
        CheckConstraint("expires_at > granted_at", name="expiry_after_grant"),
        CheckConstraint(
            "char_length(btrim(contract_reference)) > 0", name="contract_reference_required"
        ),
        Index("ix_grants_expiry", "expires_at"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    organisation: Mapped[str] = mapped_column(String(200), nullable=False)
    #: Named individuals, not a role or a distribution list.
    grantee_name: Mapped[str] = mapped_column(String(200), nullable=False)
    grantee_email: Mapped[str] = mapped_column(String(320), nullable=False)
    contract_reference: Mapped[str] = mapped_column(String(200), nullable=False)
    #: scrypt hash of the issued credential. The credential itself is shown once.
    token_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    granted_by_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="RESTRICT"), nullable=False
    )
    granted_at: Mapped[datetime] = utc_now_column()
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    revocation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)


class PrivateAccessLog(Base):
    """Every access made under a grant (governance §B3: "all access logged")."""

    __tablename__ = "private_access_log"
    __table_args__ = (Index("ix_access_log_grant_time", "grant_id", "occurred_at"),)

    id: Mapped[uuid.UUID] = uuid_pk()
    grant_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("private_access_grants.id", ondelete="RESTRICT"), nullable=False
    )
    occurred_at: Mapped[datetime] = utc_now_column()
    action: Mapped[str] = mapped_column(String(64), nullable=False)
    detail: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
