"""Authentication and role-based authorisation.

Governance §B3: role-based access, all access logged. Protocol §A1 separates
authors from annotators, and the build plan adds that **annotators cannot read the
authoring interface** — an annotator who can browse unapproved items is no longer
blind to anything.
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from collections.abc import Callable

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from usalama.api.deps import get_session
from usalama.db.models.people import Person
from usalama.taxonomy import Role

_SCRYPT_N = 2**14
_SCRYPT_R = 8
_SCRYPT_P = 1


def hash_token(token: str) -> str:
    """Return a scrypt hash of an API token."""
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(
        token.encode("utf-8"), salt=salt, n=_SCRYPT_N, r=_SCRYPT_R, p=_SCRYPT_P
    )
    return f"scrypt${salt.hex()}${derived.hex()}"


def verify_token(token: str, stored: str) -> bool:
    """Verify an API token against its stored hash in constant time."""
    try:
        scheme, salt_hex, digest_hex = stored.split("$")
    except ValueError:
        return False
    if scheme != "scrypt":
        return False
    derived = hashlib.scrypt(
        token.encode("utf-8"),
        salt=bytes.fromhex(salt_hex),
        n=_SCRYPT_N,
        r=_SCRYPT_R,
        p=_SCRYPT_P,
    )
    return hmac.compare_digest(derived.hex(), digest_hex)


def current_person(
    authorization: str = Header(default=""),
    session: Session = Depends(get_session),
) -> Person:
    """Resolve the caller from a bearer token."""
    if not authorization.lower().startswith("bearer "):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="a bearer token is required",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token = authorization.split(" ", 1)[1].strip()
    for person in session.scalars(select(Person).where(Person.is_active.is_(True))):
        if person.token_hash and verify_token(token, person.token_hash):
            return person
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="token not recognised")


def require_roles(*roles: Role) -> Callable[[Person], Person]:
    """Build a dependency requiring any one of ``roles``."""

    def dependency(person: Person = Depends(current_person)) -> Person:
        if not any(person.has_role(role) for role in roles):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    f"this endpoint requires one of: "
                    f"{', '.join(sorted(role.value for role in roles))}"
                ),
            )
        return person

    return dependency


def forbid_roles(*roles: Role) -> Callable[[Person], Person]:
    """Build a dependency refusing anyone holding one of ``roles``.

    Used to keep annotators out of the authoring interface. An annotator who can
    read unapproved items and their expected behaviours is no longer blind, and
    blindness is what the agreement statistics are measuring against.
    """

    def dependency(person: Person = Depends(current_person)) -> Person:
        if any(person.has_role(role) for role in roles):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=(
                    "annotators cannot read the authoring interface: seeing "
                    "unapproved items and their expected behaviour would defeat "
                    "blind scoring (protocol §A5)"
                ),
            )
        return person

    return dependency
