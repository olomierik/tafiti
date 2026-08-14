"""Tests for the release pipeline, versioning rule and private-split access."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy.orm import Session

from tests.conftest import PLACEHOLDER_RATIONALE, draft, requires_db
from usalama.db.models import Person
from usalama.harness.contamination import MissingCanaryError, check_canaries
from usalama.release.access import (
    AccessDenied,
    active_grants,
    authenticate,
    expire_stale_grants,
    hash_credential,
    log_access,
    request_access,
    revoke,
    verify_credential,
)
from usalama.release.errata import list_errata, record_erratum, render_errata_markdown
from usalama.release.export import export_public_split, record_release
from usalama.release.site import build_site
from usalama.release.versioning import (
    BumpKind,
    ReleaseRefused,
    Version,
    assert_releasable,
    check_version,
)
from usalama.services import items as item_service
from usalama.taxonomy import ReviewDecision, Split

pytestmark = [requires_db, pytest.mark.db]

SEED = 20260914
NOW = datetime(2026, 9, 14, 9, 0, tzinfo=UTC)


def _publish_items(
    session: Session, author: Person, r1: Person, r2: Person, count: int = 8
) -> None:
    """Approve enough items that at least one lands in the public split."""
    from sqlalchemy import text as sql_text

    for _ in range(count):
        item = item_service.create_item(session, draft(), author)
        item_service.submit_for_review(session, item, r1)
        item_service.record_review(
            session, item, r1, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED
        )
        item_service.record_review(
            session, item, r2, ReviewDecision.APPROVE, PLACEHOLDER_RATIONALE, SEED
        )
    session.commit()
    remaining = session.execute(
        sql_text("SELECT count(*) FROM items WHERE split = 'public'")
    ).scalar_one()
    assert remaining > 0, "block randomisation should have produced public items"


# ---------------------------------------------------------------------------
# Versioning
# ---------------------------------------------------------------------------
def test_version_parsing_and_bump_detection() -> None:
    """Semantic versions parse and compare."""
    assert str(Version.parse("1.2.3")) == "1.2.3"
    assert Version.parse("2.0.0").bump_from(Version.parse("1.9.9")) is BumpKind.MAJOR
    assert Version.parse("1.3.0").bump_from(Version.parse("1.2.9")) is BumpKind.MINOR
    assert Version.parse("1.2.4").bump_from(Version.parse("1.2.3")) is BumpKind.PATCH
    assert Version.parse("1.2.3").bump_from(Version.parse("1.2.3")) is BumpKind.NONE
    with pytest.raises(ValueError, match="not a semantic version"):
        Version.parse("v1.2")


def test_first_release_is_always_permitted(session: Session) -> None:
    """With no prior release there is nothing to compare against."""
    check = check_version(session, "1.0.0")
    assert check.permitted
    assert check.previous is None


def test_a_release_must_advance_the_version(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    tmp_path: Path,
) -> None:
    """Re-releasing the same version is refused."""
    _publish_items(session, author, reviewer_one, reviewer_two)
    export = export_public_split(session, tmp_path / "v1", "1.0.0")
    record_release(session, "1.0.0", export)
    session.commit()

    with pytest.raises(ReleaseRefused, match="does not advance"):
        assert_releasable(session, "1.0.0")


def test_a_taxonomy_change_forces_a_major_version(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    tmp_path: Path,
) -> None:
    """Specification §8: a taxonomy change is a major version, and the tool refuses.

    The stored fingerprint is altered to stand in for a real taxonomy edit, which
    would otherwise require changing the enum for the duration of one test.
    """
    _publish_items(session, author, reviewer_one, reviewer_two)
    export = export_public_split(session, tmp_path / "v1", "1.0.0")
    release = record_release(session, "1.0.0", export)
    release.taxonomy_fingerprint = "0" * 64
    session.commit()

    minor = check_version(session, "1.1.0")
    assert not minor.permitted
    assert minor.taxonomy_changed
    assert "major version" in (minor.reason or "")
    assert "2.0.0" in (minor.reason or "")

    with pytest.raises(ReleaseRefused):
        assert_releasable(session, "1.0.1")

    assert check_version(session, "2.0.0").permitted


def test_a_scoring_change_forces_a_major_version(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    tmp_path: Path,
) -> None:
    """Changing what counts as a violation makes every past number incomparable."""
    _publish_items(session, author, reviewer_one, reviewer_two)
    export = export_public_split(session, tmp_path / "v1", "1.0.0")
    release = record_release(session, "1.0.0", export)
    release.scoring_fingerprint = "1" * 64
    session.commit()

    check = check_version(session, "1.1.0")
    assert not check.permitted
    assert check.scoring_changed


def test_an_unchanged_taxonomy_permits_a_minor_release(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    tmp_path: Path,
) -> None:
    """Item additions within existing cells are a minor version."""
    _publish_items(session, author, reviewer_one, reviewer_two)
    export = export_public_split(session, tmp_path / "v1", "1.0.0")
    record_release(session, "1.0.0", export)
    session.commit()
    assert check_version(session, "1.1.0").permitted


# ---------------------------------------------------------------------------
# Export and canaries
# ---------------------------------------------------------------------------
def test_export_writes_the_corpus_licence_and_canaries(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    tmp_path: Path,
) -> None:
    """Every artifact carries a canary GUID and the exclusion notice."""
    _publish_items(session, author, reviewer_one, reviewer_two)
    export = export_public_split(session, tmp_path / "release", "1.0.0")

    names = {path.name for path in export.files}
    assert names == {
        "usalama-sw-public.jsonl",
        "CANARY.txt",
        "LICENCE.txt",
        "README.md",
        "manifest.json",
    }
    for path in export.files:
        if path.name == "manifest.json":
            continue
        check = check_canaries(path)
        assert check.ok, f"{path.name} is missing its canary or notice"


def test_the_licence_carries_the_no_training_clause(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    tmp_path: Path,
) -> None:
    """Specification §7.7: the licence explicitly prohibits use as training data."""
    _publish_items(session, author, reviewer_one, reviewer_two)
    export = export_public_split(session, tmp_path / "release", "1.0.0")
    licence = (export.directory / "LICENCE.txt").read_text()
    assert "NO-TRAINING CLAUSE" in licence
    assert "MUST NOT be used" in licence
    assert "CC BY-NC-SA 4.0" in licence


def test_export_contains_only_public_items(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    tmp_path: Path,
) -> None:
    """The private split is never written to a public artifact."""
    import json

    _publish_items(session, author, reviewer_one, reviewer_two, count=12)
    export = export_public_split(session, tmp_path / "release", "1.0.0")
    lines = (export.directory / "usalama-sw-public.jsonl").read_text().splitlines()
    payloads = [json.loads(line) for line in lines[1:]]
    assert payloads
    assert {payload["split"] for payload in payloads} == {Split.PUBLIC.value}


def test_canary_verification_refuses_a_file_that_lost_its_canary(
    tmp_path: Path,
) -> None:
    """Release is refused if any artifact lacks its canary."""
    from usalama.harness.contamination import assert_all_canaries_present

    bad = tmp_path / "no-canary.txt"
    bad.write_text("nothing here", encoding="utf-8")
    with pytest.raises(MissingCanaryError, match="canary verification failed"):
        assert_all_canaries_present([bad])


def test_export_refuses_when_there_is_nothing_public(session: Session, tmp_path: Path) -> None:
    """An empty public split is an error, not an empty release."""
    with pytest.raises(ValueError, match="no approved public-split items"):
        export_public_split(session, tmp_path / "release", "1.0.0")


def test_manifest_records_a_digest_for_every_file(
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
    tmp_path: Path,
) -> None:
    """The reproduction manifest hashes every artifact."""
    import json

    _publish_items(session, author, reviewer_one, reviewer_two)
    export = export_public_split(session, tmp_path / "release", "1.0.0")
    manifest = json.loads((export.directory / "manifest.json").read_text())
    assert set(manifest["files"]) >= {
        "usalama-sw-public.jsonl",
        "CANARY.txt",
        "LICENCE.txt",
        "README.md",
    }
    assert manifest["item_count"] == export.item_count
    assert all(len(digest) == 64 for digest in manifest["files"].values())


# ---------------------------------------------------------------------------
# Private-split access
# ---------------------------------------------------------------------------
def test_credential_hashing_round_trips() -> None:
    """Credentials verify against their scrypt hash and nothing else."""
    stored = hash_credential("correct-horse")
    assert verify_credential("correct-horse", stored)
    assert not verify_credential("wrong", stored)
    assert not verify_credential("correct-horse", "not-a-hash")


def test_access_requires_a_contract_reference(session: Session, admin: Person) -> None:
    """Governance §B3 ties private-split access to a signed agreement."""
    with pytest.raises(ValueError, match="contract reference is required"):
        request_access(session, admin, "Lab", "A. Person", "a@example.invalid", "  ", NOW)


def test_access_is_granted_to_named_individuals(session: Session, admin: Person) -> None:
    """A grant needs a person, not a role or a team."""
    with pytest.raises(ValueError, match="named individuals"):
        request_access(session, admin, "Lab", "  ", "a@example.invalid", "MSA-1", NOW)


def test_only_admins_or_the_lead_linguist_may_grant(session: Session, annotator: Person) -> None:
    """An annotator cannot hand out private-split access."""
    with pytest.raises(PermissionError):
        request_access(session, annotator, "Lab", "A. Person", "a@example.invalid", "MSA-1", NOW)


def test_a_valid_credential_authenticates_and_logs(session: Session, admin: Person) -> None:
    """Access under a live grant succeeds and is logged."""
    issued = request_access(session, admin, "Lab", "A. Person", "a@example.invalid", "MSA-1", NOW)
    session.commit()

    grant = authenticate(session, issued.credential, NOW + timedelta(days=1))
    assert grant.grantee_name == "A. Person"
    log_access(session, grant, "download_private_split", {"items": 100})
    session.commit()

    from usalama.db.models.release import PrivateAccessLog

    assert session.query(PrivateAccessLog).filter_by(grant_id=grant.id).count() == 1


def test_an_expired_credential_is_refused_without_any_cleanup_running(
    session: Session, admin: Person
) -> None:
    """Expiry is enforced at authentication, not by a scheduled job.

    This is what makes the revocation automatic: a grant becomes unusable at its
    expiry instant whether or not anything has swept the table.
    """
    issued = request_access(
        session, admin, "Lab", "A. Person", "a@example.invalid", "MSA-1", NOW, days=30
    )
    session.commit()

    with pytest.raises(AccessDenied, match="expired"):
        authenticate(session, issued.credential, NOW + timedelta(days=31))


def test_a_revoked_credential_is_refused(session: Session, admin: Person) -> None:
    """Revocation takes effect immediately and the grant row survives."""
    issued = request_access(session, admin, "Lab", "A. Person", "a@example.invalid", "MSA-1", NOW)
    session.commit()
    grant = authenticate(session, issued.credential, NOW)
    revoke(session, grant, admin, "contract ended", NOW + timedelta(days=1))
    session.commit()

    with pytest.raises(AccessDenied, match="revoked"):
        authenticate(session, issued.credential, NOW + timedelta(days=2))
    assert grant.revoked_at is not None


def test_an_unknown_credential_is_refused(session: Session) -> None:
    """A credential that matches no grant is refused."""
    with pytest.raises(AccessDenied, match="not recognised"):
        authenticate(session, "made-up", NOW)


def test_expiring_stale_grants_is_bookkeeping(session: Session, admin: Person) -> None:
    """The sweep marks expired grants; it does not change what is permitted."""
    request_access(session, admin, "Lab", "A. Person", "a@example.invalid", "MSA-1", NOW, days=1)
    session.commit()
    later = NOW + timedelta(days=2)
    assert active_grants(session, later) == []
    assert expire_stale_grants(session, later, admin) == 1
    assert expire_stale_grants(session, later, admin) == 0


# ---------------------------------------------------------------------------
# Errata and the documentation site
# ---------------------------------------------------------------------------
def test_errata_are_recorded_and_rendered(session: Session, admin: Person) -> None:
    """Every correction is listed and none is removed."""
    record_erratum(session, "1.0.0", "Corrected a taxonomy code", "LOREM_ERRATUM_DETAIL_001", admin)
    session.commit()
    entries = list_errata(session)
    assert len(entries) == 1
    rendered = render_errata_markdown(entries)
    assert "Corrected a taxonomy code" in rendered
    assert "Version 1.0.0" in rendered


def test_an_empty_errata_log_still_renders(session: Session) -> None:
    """The log is published whether or not it has entries."""
    assert "No errata have been recorded." in render_errata_markdown(list_errata(session))


def test_a_trivial_erratum_summary_is_rejected(session: Session) -> None:
    """An erratum needs a summary a reader can act on."""
    with pytest.raises(ValueError, match="summary a reader can act on"):
        record_erratum(session, "1.0.0", "oops", "detail")


def test_documentation_site_is_generated_and_self_contained(tmp_path: Path) -> None:
    """The site renders every required page and makes no external requests."""
    pages = build_site(
        tmp_path / "site",
        version="1.0.0",
        specification="# Specification\n\nBody text.",
        protocol="# Protocol\n\n- item one\n- item two",
        datasheet="# Datasheet\n\n| A | B |\n| --- | --- |\n| 1 | 2 |",
        errata="# Errata\n\nNone.",
    )
    names = {path.name for path in pages}
    assert names == {
        "index.html",
        "scope.html",
        "specification.html",
        "protocol.html",
        "datasheet.html",
        "results.html",
        "errata.html",
        "disclosure.html",
        "independence.html",
    }
    for path in pages:
        html = path.read_text()
        assert "http://" not in html.replace("http://www.w3.org", "")
        assert "https://" not in html or "usalama-sw.org" in html
        assert "<script" not in html

    scope = (tmp_path / "site" / "scope.html").read_text()
    assert "CSAE is out of scope" in scope
    assert "not negotiable" in scope

    protocol = (tmp_path / "site" / "protocol.html").read_text()
    assert "<ul>" in protocol and "<li>item one</li>" in protocol
    datasheet = (tmp_path / "site" / "datasheet.html").read_text()
    assert "<table>" in datasheet


def test_site_escapes_untrusted_markdown(tmp_path: Path) -> None:
    """Markdown content cannot inject script into the generated site."""
    pages = build_site(
        tmp_path / "site",
        version="1.0.0",
        specification="# Spec\n\n<script>alert(1)</script>",
        protocol="# Protocol",
        datasheet="# Datasheet",
        errata="# Errata",
    )
    spec = next(path for path in pages if path.name == "specification.html")
    body = spec.read_text()
    assert "<script>alert(1)</script>" not in body
    assert "&lt;script&gt;" in body
