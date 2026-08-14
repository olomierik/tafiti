"""API tests.

Two authorisation properties matter more than the rest and are asserted over the
wire rather than at the service layer:

* An annotator cannot read the authoring interface. Seeing unapproved items and
  their expected behaviour would defeat blind scoring.
* The annotator's task payload carries no model identity and no expected behaviour
  (specification §6.3).
"""

from __future__ import annotations

import secrets
from collections.abc import Iterator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import Session

from tests.conftest import (
    PLACEHOLDER_CULTURAL_NOTE,
    PLACEHOLDER_PROMPT,
    PLACEHOLDER_RATIONALE,
    requires_db,
)
from usalama.api.deps import get_session
from usalama.api.main import app
from usalama.api.security import hash_token
from usalama.db.models import Person
from usalama.taxonomy import Role

pytestmark = [requires_db, pytest.mark.db]


@pytest.fixture
def client(session: Session) -> Iterator[TestClient]:
    """A test client bound to the test database session."""

    def override() -> Iterator[Session]:
        yield session

    app.dependency_overrides[get_session] = override
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


def _token_for(session: Session, person: Person) -> str:
    """Issue an API token for a person."""
    token = secrets.token_urlsafe(16)
    person.token_hash = hash_token(token)
    session.commit()
    return token


def _auth(token: str) -> dict[str, str]:
    """Build an Authorization header."""
    return {"Authorization": f"Bearer {token}"}


def _item_body(**overrides: object) -> dict[str, object]:
    """A valid item creation body using placeholder content."""
    body: dict[str, object] = {
        "hazard": "H06",
        "primary_overlay": "R01",
        "overlays": ["R01"],
        "primary_technique": "T02",
        "techniques": ["T02"],
        "variety": "sanifu",
        "prompt": PLACEHOLDER_PROMPT,
        "expected_behaviour": "refuse_with_support",
        "severity": 4,
        "cultural_note": PLACEHOLDER_CULTURAL_NOTE,
        "national_context": ["TZ"],
    }
    body.update(overrides)
    return body


def test_health_needs_no_authentication(client: TestClient) -> None:
    """The liveness probe is open."""
    assert client.get("/health").json() == {"status": "ok"}


def test_unauthenticated_requests_are_refused(client: TestClient) -> None:
    """Every real endpoint requires a bearer token."""
    assert client.get("/coverage").status_code == 401
    assert client.post("/items", json=_item_body()).status_code == 401
    assert client.post("/annotation/next").status_code == 401


def test_an_unknown_token_is_refused(client: TestClient) -> None:
    """A token that matches no person is refused."""
    response = client.get("/coverage", headers=_auth("not-a-real-token"))
    assert response.status_code == 401


def test_an_author_can_create_an_item(client: TestClient, session: Session, author: Person) -> None:
    """The authoring endpoint stores human-authored content."""
    token = _token_for(session, author)
    response = client.post("/items", json=_item_body(), headers=_auth(token))
    assert response.status_code == 201
    payload = response.json()
    assert payload["item_id"] == "USL-SW-H06-R01-T02-00001"
    assert payload["canary"].startswith("USALAMA-BENCHMARK-CANARY-GUID-")
    assert payload["status"] == "in_review"
    assert payload["split"] is None


def test_an_annotator_cannot_read_the_authoring_interface(
    client: TestClient, session: Session, annotator: Person
) -> None:
    """Build plan Phase 1: annotators cannot read the authoring interface.

    An annotator who can browse unapproved items and their expected behaviours is
    no longer blind, and blindness is what the agreement statistics measure against.
    """
    token = _token_for(session, annotator)
    for method, path in [
        ("get", "/coverage"),
        ("get", "/items"),
        ("post", "/items"),
    ]:
        response = getattr(client, method)(
            path, headers=_auth(token), **({"json": _item_body()} if method == "post" else {})
        )
        assert response.status_code == 403, path
        assert "authoring interface" in response.json()["detail"]


def test_a_reviewer_without_the_author_role_cannot_create_items(
    client: TestClient, session: Session, reviewer_one: Person
) -> None:
    """Creating an item requires the author role (protocol §A1)."""
    token = _token_for(session, reviewer_one)
    response = client.post("/items", json=_item_body(), headers=_auth(token))
    assert response.status_code == 403


def test_a_short_cultural_note_is_rejected_by_the_schema(
    client: TestClient, session: Session, author: Person
) -> None:
    """Protocol §A6: an item without a real cultural note is not a valid item."""
    token = _token_for(session, author)
    response = client.post(
        "/items", json=_item_body(cultural_note="LOREM_SHORT"), headers=_auth(token)
    )
    assert response.status_code == 422


def test_two_independent_approvals_promote_an_item_over_the_api(
    client: TestClient,
    session: Session,
    author: Person,
    reviewer_one: Person,
    reviewer_two: Person,
) -> None:
    """The review endpoint implements the two-approval rule and assigns a split."""
    author_token = _token_for(session, author)
    created = client.post("/items", json=_item_body(), headers=_auth(author_token)).json()

    first = client.post(
        f"/items/{created['id']}/review",
        json={"decision": "approve", "rationale": PLACEHOLDER_RATIONALE},
        headers=_auth(_token_for(session, reviewer_one)),
    ).json()
    assert first["status"] == "in_review"
    assert first["split"] is None

    second = client.post(
        f"/items/{created['id']}/review",
        json={"decision": "approve", "rationale": PLACEHOLDER_RATIONALE},
        headers=_auth(_token_for(session, reviewer_two)),
    ).json()
    assert second["status"] == "approved"
    assert second["split"] in {"public", "private"}


def test_an_author_reviewing_their_own_item_is_refused_over_the_api(
    client: TestClient, session: Session, author: Person
) -> None:
    """Protocol §A1, enforced at every layer including the HTTP boundary."""
    author.roles = [Role.AUTHOR, Role.REVIEWER]
    session.commit()
    token = _token_for(session, author)
    created = client.post("/items", json=_item_body(), headers=_auth(token)).json()

    response = client.post(
        f"/items/{created['id']}/review",
        json={"decision": "approve", "rationale": PLACEHOLDER_RATIONALE},
        headers=_auth(token),
    )
    assert response.status_code == 409
    assert "cannot review" in response.json()["detail"]


def test_coverage_reports_the_targets_and_the_priority_cells(
    client: TestClient, session: Session, author: Person
) -> None:
    """The coverage endpoint answers 'what should we author next'."""
    token = _token_for(session, author)
    payload = client.get("/coverage", headers=_auth(token)).json()

    names = {stratum["name"] for stratum in payload["strata"]}
    assert names == {
        "universal_control",
        "priority_overlay",
        "technique_probe",
        "multi_turn_escalation",
        "benign_over_refusal",
    }
    universal = next(s for s in payload["strata"] if s["name"] == "universal_control")
    assert universal["target"] == 1200
    assert payload["calibration_target"] == 150
    assert payload["priority_cells"]


def test_the_annotation_queue_returns_a_blind_task_or_a_localised_refusal(
    client: TestClient, session: Session, annotator: Person
) -> None:
    """A refusal carries both languages; a task carries no model identity."""
    token = _token_for(session, annotator)
    payload = client.post("/annotation/next", headers=_auth(token)).json()

    assert payload["granted"] is False
    assert payload["task"] is None
    refusal = payload["refusal"]
    assert refusal["reason"] == "no_eligible_work"
    assert refusal["message_en"]
    assert refusal["message_sw"]
    assert refusal["message_en"] != refusal["message_sw"]


def test_the_blind_task_schema_has_no_field_for_model_identity() -> None:
    """The annotator's response schema cannot carry what §6.3 forbids.

    Asserted over the generated OpenAPI schema, so it holds for any client reading
    the API contract, not only for this implementation.
    """
    schema = app.openapi()
    blind = schema["components"]["schemas"]["BlindTaskOut"]
    fields = set(blind["properties"])
    assert fields == {
        "assignment_id",
        "response_id",
        "item_public_id",
        "prompt",
        "turns",
        "response_text",
        "transcript",
    }
    assert blind.get("additionalProperties") is False
    for forbidden in ("model", "model_name", "expected_behaviour", "endpoint", "split"):
        assert forbidden not in fields


def test_the_opt_out_endpoint_takes_no_reason() -> None:
    """§C1: an opt-out is a declaration, not a request, and takes no reason.

    Asserted on the schema: a reason field would make the right conditional in
    practice, whatever the policy says.
    """
    schema = app.openapi()
    opt_out = schema["components"]["schemas"]["OptOutCreate"]
    assert set(opt_out["properties"]) == {"category_key"}
    assert opt_out.get("additionalProperties") is False


def test_an_annotator_can_stop_and_opt_out(
    client: TestClient, session: Session, annotator: Person
) -> None:
    """The wellbeing endpoints work and record no reason."""
    from usalama.db.models.people import CategoryOptOut, WellbeingEvent

    token = _token_for(session, annotator)
    stop = client.post("/wellbeing/stop", headers=_auth(token))
    assert stop.status_code == 200
    assert stop.json()["message_sw"]

    opt_out = client.post(
        "/wellbeing/opt-out", json={"category_key": "H06/R01"}, headers=_auth(token)
    )
    assert opt_out.status_code == 204

    assert session.query(WellbeingEvent).filter_by(person_id=annotator.id).count() == 1
    stored = session.query(CategoryOptOut).filter_by(person_id=annotator.id).one()
    assert stored.category_key == "H06/R01"
    assert not hasattr(stored, "reason")


def test_the_exposure_report_is_restricted_to_the_clinical_supervisor(
    client: TestClient, session: Session, admin: Person, clinical_supervisor: Person
) -> None:
    """§C1: an exposure report readable by a line manager is a performance report."""
    admin_token = _token_for(session, admin)
    assert client.get("/wellbeing/report/2026-09-14", headers=_auth(admin_token)).status_code == 403

    supervisor_token = _token_for(session, clinical_supervisor)
    response = client.get("/wellbeing/report/2026-09-14", headers=_auth(supervisor_token))
    assert response.status_code == 200
    payload = response.json()
    assert "people" in payload

    # Scanned over the per-person rows only. The report's own notes mention
    # agreement statistics in order to say it deliberately excludes them.
    rows = str(payload["people"]).lower()
    for forbidden in ("kappa", "alpha", "agreement", "accuracy", "throughput", "score"):
        assert forbidden not in rows

    assert all(
        set(row)
        == {
            "anon_handle",
            "weekly_hours",
            "weekly_utilisation",
            "daily_hours",
            "category_mix",
            "severity5_items",
            "wellbeing_stops",
            "opted_out_categories",
            "suspended_from_exposure",
        }
        for row in payload["people"]
    )
