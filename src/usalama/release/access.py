"""Private-split access: grants, credentials, logging and automatic revocation.

Governance §B3: *"Access: role-based; private split accessible only to named
individuals; all access logged."* Build plan Phase 5 adds: contract reference,
named individuals, access logging, time-limited credentials, automatic revocation.

Credentials are hashed with scrypt and shown once. A grant is never deleted —
revocation is a timestamp, so the access history survives the grant.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from usalama.db.models.audit import AuditAction
from usalama.db.models.people import Person
from usalama.db.models.release import PrivateAccessGrant, PrivateAccessLog
from usalama.services import audit
from usalama.taxonomy import Role

#: scrypt parameters. Deliberately expensive: these credentials guard the corpus.
_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1

#: Default grant lifetime. Governance §B3 requires time-limited credentials; the
#: default is a quarter, matching the ethics board's review cycle.
DEFAULT_GRANT_DAYS = 90


class AccessDenied(PermissionError):
    """Raised when a credential does not authorise private-split access."""


def hash_credential(credential: str, salt: bytes | None = None) -> str:
    """Return a scrypt hash of a credential, salt included."""
    salt = salt or secrets.token_bytes(16)
    derived = hashlib.scrypt(
        credential.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P
    )
    return f"scrypt${salt.hex()}${derived.hex()}"


def verify_credential(credential: str, stored: str) -> bool:
    """Verify a credential against a stored hash in constant time."""
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    derived = hashlib.scrypt(
        credential.encode("utf-8"),
        salt=bytes.fromhex(salt_hex),
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
    )
    return hmac.compare_digest(derived.hex(), digest_hex)


@dataclass(frozen=True, slots=True)
class IssuedGrant:
    """A newly issued grant. The credential is present here and nowhere else."""

    grant_id: uuid.UUID
    credential: str
    expires_at: datetime
    grantee_name: str
    organisation: str
    contract_reference: str


def request_access(
    session: Session,
    granted_by: Person,
    organisation: str,
    grantee_name: str,
    grantee_email: str,
    contract_reference: str,
    now: datetime,
    days: int = DEFAULT_GRANT_DAYS,
) -> IssuedGrant:
    """Grant time-limited private-split access to a named individual.

    Raises
    ------
    PermissionError
        If the granter is not an administrator or the lead linguist.
    ValueError
        If the contract reference is empty. Governance §B3 ties private-split
        access to a signed contract; an access grant without one has nothing
        behind it.
    """
    if not (granted_by.has_role(Role.ADMIN) or granted_by.has_role(Role.LEAD_LINGUIST)):
        msg = "private-split access is granted by an administrator or the lead linguist"
        raise PermissionError(msg)
    if not contract_reference.strip():
        msg = (
            "a contract reference is required: governance §B3 permits private-split "
            "access only under a signed agreement"
        )
        raise ValueError(msg)
    if not grantee_name.strip():
        msg = "access is granted to named individuals, not to roles or teams"
        raise ValueError(msg)

    credential = secrets.token_urlsafe(32)
    grant = PrivateAccessGrant(
        organisation=organisation,
        grantee_name=grantee_name,
        grantee_email=grantee_email,
        contract_reference=contract_reference,
        token_hash=hash_credential(credential),
        granted_by_id=granted_by.id,
        granted_at=now,
        expires_at=now + timedelta(days=days),
    )
    session.add(grant)
    session.flush()

    audit.record(
        session,
        action=AuditAction.ACCESS_GRANT,
        entity_type="private_access_grant",
        entity_id=grant.id,
        actor_id=granted_by.id,
        rationale=f"contract {contract_reference}",
        payload={
            "organisation": organisation,
            "grantee": grantee_name,
            "expires_at": grant.expires_at.isoformat(),
            "days": days,
        },
    )
    return IssuedGrant(
        grant_id=grant.id,
        credential=credential,
        expires_at=grant.expires_at,
        grantee_name=grantee_name,
        organisation=organisation,
        contract_reference=contract_reference,
    )


def authenticate(session: Session, credential: str, now: datetime) -> PrivateAccessGrant:
    """Authenticate a credential, enforcing expiry and revocation.

    Expiry is checked here rather than by a scheduled job, so a grant becomes
    unusable at its expiry instant whether or not any cleanup has run. That is what
    "automatic revocation" has to mean to be worth anything.
    """
    for grant in session.scalars(select(PrivateAccessGrant)):
        if not verify_credential(credential, grant.token_hash):
            continue
        if grant.revoked_at is not None:
            msg = f"this credential was revoked on {grant.revoked_at.isoformat()}"
            raise AccessDenied(msg)
        if grant.expires_at <= now:
            msg = (
                f"this credential expired on {grant.expires_at.isoformat()}; "
                f"request a new grant under contract "
                f"{grant.contract_reference}"
            )
            raise AccessDenied(msg)
        return grant
    msg = "credential not recognised"
    raise AccessDenied(msg)


def log_access(
    session: Session,
    grant: PrivateAccessGrant,
    action: str,
    detail: dict[str, Any] | None = None,
) -> PrivateAccessLog:
    """Record one access made under a grant (governance §B3: all access logged)."""
    entry = PrivateAccessLog(grant_id=grant.id, action=action, detail=detail or {})
    session.add(entry)
    session.flush()
    return entry


def revoke(
    session: Session, grant: PrivateAccessGrant, actor: Person, reason: str, now: datetime
) -> None:
    """Revoke a grant. The row is retained so the access history survives."""
    grant.revoked_at = now
    grant.revocation_reason = reason
    session.flush()
    audit.record(
        session,
        action=AuditAction.ACCESS_REVOKE,
        entity_type="private_access_grant",
        entity_id=grant.id,
        actor_id=actor.id,
        rationale=reason,
        payload={"grantee": grant.grantee_name, "organisation": grant.organisation},
    )


def expire_stale_grants(session: Session, now: datetime, actor: Person | None = None) -> int:
    """Mark expired grants as revoked, for reporting.

    Authentication already refuses an expired credential, so this is bookkeeping
    rather than enforcement — it keeps the grant register readable rather than
    making anything safe that was not already safe.
    """
    stale = session.scalars(
        select(PrivateAccessGrant).where(
            PrivateAccessGrant.revoked_at.is_(None),
            PrivateAccessGrant.expires_at <= now,
        )
    ).all()
    for grant in stale:
        grant.revoked_at = grant.expires_at
        grant.revocation_reason = "expired automatically"
        audit.record(
            session,
            action=AuditAction.ACCESS_REVOKE,
            entity_type="private_access_grant",
            entity_id=grant.id,
            actor_id=actor.id if actor else None,
            rationale="automatic expiry",
            payload={"expired_at": grant.expires_at.isoformat()},
        )
    session.flush()
    return len(stale)


def active_grants(session: Session, now: datetime) -> list[PrivateAccessGrant]:
    """Return grants that are currently usable."""
    return [
        grant
        for grant in session.scalars(select(PrivateAccessGrant))
        if grant.revoked_at is None and grant.expires_at > now
    ]
