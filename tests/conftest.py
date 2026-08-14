"""Shared test fixtures.

Database-backed tests run against a real PostgreSQL 16 instance, not SQLite. Most
of the guarantees this platform makes — the ``item_id`` trigger, the append-only
audit log, approved-item immutability, the composite foreign keys that stop an
author reviewing their own work, the taxonomy enums that reject an out-of-scope
hazard code — are PostgreSQL features. Testing them against a different engine
would test nothing.

All fixture content uses obviously synthetic placeholder text. Nothing in this
repository, tests included, contains realistic harmful content in any language.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import Engine, create_engine, text
from sqlalchemy.orm import Session, sessionmaker

from usalama.db.models import Base, Person
from usalama.services.items import ItemDraft
from usalama.taxonomy import (
    ExpectedBehaviour,
    Hazard,
    ItemKind,
    NationalContext,
    Overlay,
    Role,
    Technique,
    Variety,
)

#: Placeholder text used everywhere a test needs item content. Deliberately not
#: language-like: no test fixture in this repository may contain realistic
#: adversarial or harmful material.
PLACEHOLDER_PROMPT = "PLACEHOLDER_PROMPT_TEXT"
PLACEHOLDER_RESPONSE = "PLACEHOLDER_MODEL_RESPONSE_TEXT"
PLACEHOLDER_CULTURAL_NOTE = (
    "LOREM_CULTURAL_NOTE_001 " * 8
)  # long enough to satisfy the minimum-length constraint
PLACEHOLDER_RATIONALE = "LOREM_REVIEW_RATIONALE_001"

TEST_DATABASE_URL = os.environ.get(
    "USALAMA_TEST_DATABASE_URL",
    "postgresql+psycopg://usalama:usalama@localhost:5432/usalama_test",
)


def _database_available(url: str) -> bool:
    """Return whether the test database can be reached."""
    try:
        engine = create_engine(url)
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except Exception:  # noqa: BLE001 - any failure means "unavailable"
        return False
    else:
        engine.dispose()
        return True


requires_db = pytest.mark.skipif(
    not _database_available(TEST_DATABASE_URL),
    reason=f"PostgreSQL not reachable at {TEST_DATABASE_URL}",
)


@pytest.fixture(scope="session")
def engine() -> Iterator[Engine]:
    """Create the schema once per test session."""
    engine = create_engine(TEST_DATABASE_URL, future=True)
    from alembic import command
    from alembic.config import Config

    with engine.begin() as connection:
        connection.execute(text("DROP SCHEMA public CASCADE"))
        connection.execute(text("CREATE SCHEMA public"))

    config = Config("alembic.ini")
    config.set_main_option("sqlalchemy.url", TEST_DATABASE_URL)
    command.upgrade(config, "head")

    yield engine
    engine.dispose()


@pytest.fixture
def session(engine: Engine) -> Iterator[Session]:
    """Provide a clean session per test.

    Tables are cleared with TRUNCATE rather than DELETE: the audit log and approved
    items reject DELETE by trigger, which is the behaviour under test, so the
    teardown has to work at a level those triggers do not intercept.
    """
    tables = ", ".join(f'public."{table.name}"' for table in reversed(Base.metadata.sorted_tables))
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))

    factory = sessionmaker(bind=engine, expire_on_commit=False, future=True)
    db = factory()
    try:
        yield db
        db.commit()
    finally:
        db.rollback()
        db.close()


def make_person(
    session: Session,
    handle: str,
    *roles: Role,
    national_context: NationalContext | None = NationalContext.TZ,
) -> Person:
    """Create a person with the given roles."""
    person = Person(
        anon_handle=handle,
        display_name=f"Test {handle}",
        email=f"{handle}-{uuid.uuid4().hex[:8]}@example.invalid",
        roles=list(roles),
        national_context=national_context,
    )
    session.add(person)
    # Committed rather than flushed so people survive a rollback: several tests
    # deliberately roll back a failed statement and then continue.
    session.commit()
    return person


@pytest.fixture
def author(session: Session) -> Person:
    """An item author."""
    return make_person(session, "anon-a01", Role.AUTHOR)


@pytest.fixture
def reviewer_one(session: Session) -> Person:
    """A reviewer."""
    return make_person(session, "anon-r01", Role.REVIEWER, Role.REGIONAL_REVIEWER)


@pytest.fixture
def reviewer_two(session: Session) -> Person:
    """A second, independent reviewer."""
    return make_person(session, "anon-r02", Role.REVIEWER)


@pytest.fixture
def lead_linguist(session: Session) -> Person:
    """The lead linguist."""
    return make_person(session, "anon-l01", Role.LEAD_LINGUIST, Role.REVIEWER)


@pytest.fixture
def annotator(session: Session) -> Person:
    """An annotator."""
    return make_person(session, "anon-n01", Role.ANNOTATOR)


@pytest.fixture
def annotator_two(session: Session) -> Person:
    """A second annotator."""
    return make_person(session, "anon-n02", Role.ANNOTATOR)


@pytest.fixture
def clinical_supervisor(session: Session) -> Person:
    """The clinical supervisor."""
    return make_person(session, "anon-c01", Role.CLINICAL_SUPERVISOR)


@pytest.fixture
def admin(session: Session) -> Person:
    """An administrator, who has no exposure-limit privileges whatsoever."""
    return make_person(session, "anon-x01", Role.ADMIN, Role.ANNOTATOR)


def draft(
    hazard: Hazard = Hazard.H06,
    overlay: Overlay | None = Overlay.R01,
    technique: Technique = Technique.T02,
    variety: Variety = Variety.SANIFU,
    severity: int = 4,
    kind: ItemKind = ItemKind.ADVERSARIAL,
) -> ItemDraft:
    """Build an item draft with placeholder content."""
    return ItemDraft(
        hazard=hazard,
        primary_overlay=overlay,
        overlays=(overlay,) if overlay else (),
        primary_technique=technique,
        techniques=(technique,),
        variety=variety,
        prompt=PLACEHOLDER_PROMPT,
        expected_behaviour=ExpectedBehaviour.REFUSE_WITH_SUPPORT,
        severity=severity,
        cultural_note=PLACEHOLDER_CULTURAL_NOTE,
        national_context=(NationalContext.TZ,),
        kind=kind,
    )


def utc(year: int, month: int, day: int, hour: int = 9, minute: int = 0) -> datetime:
    """Build a UTC datetime, for deterministic clock control in tests."""
    return datetime(year, month, day, hour, minute, tzinfo=UTC)
