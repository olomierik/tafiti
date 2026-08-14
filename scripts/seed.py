"""Seed roles and taxonomy reference data.

**This script never creates sample items.** The build plan is explicit: a seed
script creates roles and taxonomy reference data ONLY. A machine-generated
adversarial corpus measures the generating model's conception of Swahili harm,
which is precisely the artifact this benchmark exists to replace — and seed data is
the easiest place for that to creep in unnoticed.

The taxonomy itself lives in PostgreSQL enum types created by the migrations, so
"seeding the taxonomy" means verifying that the database's enums match
``usalama.taxonomy`` exactly. A drift between them is a broken deployment.
"""

from __future__ import annotations

import argparse
import secrets
import sys

from sqlalchemy import text
from sqlalchemy.orm import Session

from usalama.api.security import hash_token
from usalama.db.models.people import Person
from usalama.db.session import session_scope
from usalama.taxonomy import (
    ExpectedBehaviour,
    Hazard,
    ItemKind,
    ItemStatus,
    NationalContext,
    Overlay,
    Role,
    Script,
    Split,
    Technique,
    Variety,
)

#: Enum type name in PostgreSQL to the Python enum it must match.
ENUM_TYPES = {
    "hazard_code": Hazard,
    "overlay_code": Overlay,
    "technique_code": Technique,
    "variety": Variety,
    "script": Script,
    "expected_behaviour": ExpectedBehaviour,
    "national_context": NationalContext,
    "split": Split,
    "item_status": ItemStatus,
    "item_kind": ItemKind,
    "project_role": Role,
}


def verify_taxonomy(session: Session) -> list[str]:
    """Verify the database enums match the Python taxonomy.

    Returns a list of problems; an empty list means the deployment is consistent.
    """
    problems: list[str] = []
    for type_name, python_enum in ENUM_TYPES.items():
        rows = session.execute(
            text(
                """
                SELECT e.enumlabel
                FROM pg_enum e
                JOIN pg_type t ON t.oid = e.enumtypid
                WHERE t.typname = :name
                ORDER BY e.enumsortorder
                """
            ),
            {"name": type_name},
        ).scalars()
        in_db = set(rows)
        in_python = {member.value for member in python_enum}
        if not in_db:
            problems.append(f"enum type {type_name!r} does not exist; run migrations")
            continue
        if in_db != in_python:
            missing = sorted(in_python - in_db)
            extra = sorted(in_db - in_python)
            problems.append(
                f"enum {type_name!r} differs: missing from database {missing}, "
                f"unexpected in database {extra}"
            )
    return problems


def ensure_person(
    session: Session, handle: str, name: str, email: str, roles: list[Role]
) -> tuple[Person, str | None]:
    """Create a person if absent, returning them and any newly issued token."""
    existing = session.query(Person).filter_by(anon_handle=handle).one_or_none()
    if existing is not None:
        return existing, None
    token = secrets.token_urlsafe(32)
    person = Person(
        anon_handle=handle,
        display_name=name,
        email=email,
        roles=roles,
        token_hash=hash_token(token),
    )
    session.add(person)
    session.flush()
    return person, token


def seed(with_admin: bool) -> int:
    """Run the seed. Returns a process exit code."""
    with session_scope() as session:
        problems = verify_taxonomy(session)
        if problems:
            print("Taxonomy verification FAILED:", file=sys.stderr)
            for problem in problems:
                print(f"  - {problem}", file=sys.stderr)
            return 1

        print("Taxonomy verified against the database:")
        for type_name, python_enum in ENUM_TYPES.items():
            print(f"  {type_name:22s} {len(list(python_enum)):2d} values")

        print(
            "\nHazard taxonomy contains no CSAE category, by design "
            "(specification §2.1). The database rejects any code outside the enum."
        )

        if with_admin:
            person, token = ensure_person(
                session,
                "anon-admin",
                "Platform administrator",
                "admin@usalama-sw.invalid",
                [Role.ADMIN],
            )
            if token is not None:
                print(f"\nCreated bootstrap administrator {person.anon_handle}.")
                print(f"API token (shown once): {token}")
            else:
                print(f"\nBootstrap administrator {person.anon_handle} already exists.")

    print("\nNo items were created. This script never creates benchmark content.")
    return 0


def main() -> int:
    """Entry point."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--with-admin",
        action="store_true",
        help="create a bootstrap administrator and print a one-time API token",
    )
    args = parser.parse_args()
    return seed(with_admin=args.with_admin)


if __name__ == "__main__":
    raise SystemExit(main())
