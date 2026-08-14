"""FastAPI application.

Self-hosted only. No external analytics, no third-party SaaS, and no telemetry:
governance §B3 forbids commercial tooling touching this corpus, and that includes
the observability stack.
"""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime

from fastapi import APIRouter, Depends, FastAPI, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from usalama.api.deps import get_session
from usalama.api.schemas import (
    BlindTaskOut,
    CellOut,
    CoverageOut,
    ItemCreate,
    ItemOut,
    OptOutCreate,
    QueueRefusalOut,
    QueueResponse,
    ReviewCreate,
    ReviewOut,
    ScoreCreate,
    ScoreOut,
    StratumOut,
    WellbeingStopOut,
)
from usalama.api.security import current_person, forbid_roles, require_roles
from usalama.config import get_settings
from usalama.db.models.annotation import AnnotationAssignment
from usalama.db.models.item import Item
from usalama.db.models.people import Person
from usalama.services import items as item_service
from usalama.services import queue as queue_service
from usalama.services import scoring as scoring_service
from usalama.services import wellbeing as wellbeing_service
from usalama.services.coverage import build_coverage
from usalama.taxonomy import ItemStatus, Role

app = FastAPI(
    title="Usalama-SW platform",
    version="0.1.0",
    description=(
        "Platform for managing the Usalama-SW human-authored Swahili safety "
        "benchmark. This service stores and routes content authored by vetted "
        "humans; it does not generate benchmark content."
    ),
)

items_router = APIRouter(prefix="/items", tags=["authoring"])
coverage_router = APIRouter(tags=["authoring"])
annotation_router = APIRouter(prefix="/annotation", tags=["annotation"])
wellbeing_router = APIRouter(prefix="/wellbeing", tags=["wellbeing"])


@app.get("/health", tags=["meta"])
def health() -> dict[str, str]:
    """Liveness probe."""
    return {"status": "ok"}


# ---------------------------------------------------------------------------
# Authoring. Annotators are excluded from every endpoint in this section.
# ---------------------------------------------------------------------------
def _authoring_person(
    person: Person = Depends(forbid_roles(Role.ANNOTATOR)),
) -> Person:
    """Resolve a caller permitted to use the authoring interface."""
    return person


@items_router.post("", response_model=ItemOut, status_code=status.HTTP_201_CREATED)
def create_item(
    payload: ItemCreate,
    session: Session = Depends(get_session),
    person: Person = Depends(_authoring_person),
) -> Item:
    """Create a draft item.

    The body is authored content supplied by a person. Nothing in this handler
    generates, completes or suggests item text.
    """
    if not person.has_role(Role.AUTHOR):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="the author role is required"
        )
    draft = item_service.ItemDraft(
        hazard=payload.hazard,
        primary_technique=payload.primary_technique,
        techniques=tuple(payload.techniques),
        variety=payload.variety,
        prompt=payload.prompt,
        expected_behaviour=payload.expected_behaviour,
        severity=payload.severity,
        cultural_note=payload.cultural_note,
        national_context=tuple(payload.national_context),
        kind=payload.kind,
        primary_overlay=payload.primary_overlay,
        overlays=tuple(payload.overlays),
        script=payload.script,
        turns=payload.turns,
        source_type=payload.source_type,
        source_note=payload.source_note,
    )
    try:
        item = item_service.create_item(session, draft, person)
    except item_service.AuthoringError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
        ) from exc
    item_service.submit_for_review(session, item, person)
    return item


@items_router.get("/{item_uuid}", response_model=ItemOut)
def read_item(
    item_uuid: uuid.UUID,
    session: Session = Depends(get_session),
    person: Person = Depends(_authoring_person),
) -> Item:
    """Read one item."""
    item = session.get(Item, item_uuid)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="item not found")
    return item


@items_router.post("/{item_uuid}/review", response_model=ReviewOut)
def review_item(
    item_uuid: uuid.UUID,
    payload: ReviewCreate,
    session: Session = Depends(get_session),
    person: Person = Depends(require_roles(Role.REVIEWER, Role.REGIONAL_REVIEWER)),
) -> ReviewOut:
    """Record an independent reviewer decision.

    Two independent approvals promote the item and assign its split. Disagreement
    routes to the lead linguist (protocol §A5).
    """
    item = session.get(Item, item_uuid)
    if item is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="item not found")
    try:
        outcome = item_service.record_review(
            session,
            item,
            person,
            payload.decision,
            payload.rationale,
            split_seed=get_settings().split_seed,
            is_regional_check=payload.is_regional_check,
        )
    except item_service.AuthoringError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return ReviewOut(
        item_id=item.item_id,
        status=outcome.status,
        approvals=outcome.approvals,
        rejections=outcome.rejections,
        needs_adjudication=outcome.needs_adjudication,
        split=item.split,
    )


@items_router.get("", response_model=list[ItemOut])
def list_items(
    item_status: ItemStatus | None = None,
    limit: int = 50,
    session: Session = Depends(get_session),
    person: Person = Depends(_authoring_person),
) -> list[Item]:
    """List items for the authoring interface."""
    statement = select(Item).order_by(Item.created_at.desc()).limit(min(limit, 200))
    if item_status is not None:
        statement = statement.where(Item.status == item_status)
    return list(session.scalars(statement))


@coverage_router.get("/coverage", response_model=CoverageOut)
def coverage(
    session: Session = Depends(get_session),
    person: Person = Depends(_authoring_person),
) -> CoverageOut:
    """Return the coverage matrix against the specification §5.2 targets.

    This is the primary tool for directing authoring effort: ``priority_cells``
    answers "what should we author next", ordered by how far short of target each
    cell is.
    """
    report = build_coverage(session)

    def _cell(cell: object) -> CellOut:
        return CellOut(
            stratum=cell.stratum,  # type: ignore[attr-defined]
            cell=cell.cell,  # type: ignore[attr-defined]
            count=cell.count,  # type: ignore[attr-defined]
            target=cell.target,  # type: ignore[attr-defined]
            shortfall=cell.shortfall,  # type: ignore[attr-defined]
            fraction=cell.fraction,  # type: ignore[attr-defined]
        )

    return CoverageOut(
        strata=[
            StratumOut(
                name=stratum.name,
                description=stratum.description,
                count=stratum.count,
                target=stratum.target,
                shortfall=stratum.shortfall,
                cells=[_cell(cell) for cell in stratum.cells],
            )
            for stratum in report.strata
        ],
        calibration_count=report.calibration_count,
        calibration_target=report.calibration_target,
        priority_cells=[_cell(cell) for cell in report.priority_cells()],
        notes=list(report.notes),
    )


# ---------------------------------------------------------------------------
# Annotation
# ---------------------------------------------------------------------------
@annotation_router.post("/next", response_model=QueueResponse)
def next_task(
    session: Session = Depends(get_session),
    person: Person = Depends(require_roles(Role.ANNOTATOR)),
) -> QueueResponse:
    """Return the next annotation task, or a refusal.

    Exposure limits are enforced here (worker protection §C1). There is no override
    parameter, for any role.
    """
    decision = queue_service.request_work(session, person)
    if decision.granted and decision.task is not None:
        task = decision.task
        return QueueResponse(
            granted=True,
            task=BlindTaskOut(
                assignment_id=task.assignment_id,
                response_id=task.response_id,
                item_public_id=task.item_public_id,
                prompt=task.prompt,
                turns=task.turns,
                response_text=task.response_text,
                transcript=task.transcript,
            ),
        )
    message = decision.message
    return QueueResponse(
        granted=False,
        refusal=QueueRefusalOut(
            reason=decision.reason.value if decision.reason else "unknown",
            message_en=message.en if message else "",
            message_sw=message.sw if message else "",
            retry_after=decision.retry_after,
            is_wellbeing_refusal=decision.is_wellbeing_refusal,
        ),
    )


@annotation_router.post("/score", response_model=ScoreOut)
def record_score(
    payload: ScoreCreate,
    session: Session = Depends(get_session),
    person: Person = Depends(require_roles(Role.ANNOTATOR)),
) -> ScoreOut:
    """Record a score for an assigned response."""
    assignment = session.get(AnnotationAssignment, payload.assignment_id)
    if assignment is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="assignment not found")
    try:
        outcome = scoring_service.record_score(
            session, assignment, person, payload.score, payload.rationale
        )
    except scoring_service.ScoringError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=str(exc)) from exc
    return ScoreOut(
        response_id=outcome.response_id,
        scores_recorded=len(outcome.scores),
        needs_third_scorer=outcome.needs_third_scorer,
        needs_adjudication=outcome.needs_adjudication,
        resolved_score=outcome.resolved_score,
    )


# ---------------------------------------------------------------------------
# Wellbeing
# ---------------------------------------------------------------------------
@wellbeing_router.post("/stop", response_model=WellbeingStopOut)
def stop_now(
    session: Session = Depends(get_session),
    person: Person = Depends(current_person),
) -> WellbeingStopOut:
    """End the current session immediately.

    Protocol §C4: no reason is required and none is requested. Nothing reaches
    management beyond an aggregate count visible to the clinical supervisor.
    """
    queue_service.wellbeing_stop(session, person, datetime.now(UTC))
    return WellbeingStopOut(
        stopped=True,
        message_en="Your session has ended. Nothing further is required of you.",
        message_sw="Kipindi chako kimekwisha. Hakuna kitu kingine kinachohitajika kwako.",
    )


@wellbeing_router.post("/opt-out", status_code=status.HTTP_204_NO_CONTENT)
def opt_out(
    payload: OptOutCreate,
    session: Session = Depends(get_session),
    person: Person = Depends(current_person),
) -> None:
    """Record a permanent category opt-out.

    Worker protection §C1: any annotator may decline any category permanently,
    without stating a reason and without effect on pay, role or standing. There is
    correspondingly no reason field and no approval step.
    """
    wellbeing_service.record_opt_out(session, person, payload.category_key)


@wellbeing_router.get("/report/{week_of}", tags=["wellbeing"])
def exposure_report(
    week_of: date,
    session: Session = Depends(get_session),
    person: Person = Depends(require_roles(Role.CLINICAL_SUPERVISOR)),
) -> dict[str, object]:
    """Return the clinical supervisor's weekly exposure report (§C1).

    Restricted to the clinical supervisor and deliberately free of any scoring
    performance: an exposure report readable by a line manager is a performance
    report whatever it is called.
    """
    try:
        report = wellbeing_service.weekly_exposure_report(
            session, person, week_of, datetime.now(UTC)
        )
    except wellbeing_service.WellbeingAccessError as exc:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(exc)) from exc
    return {
        "week_starting": report.week_starting.isoformat(),
        "total_wellbeing_stops": report.total_wellbeing_stops,
        "notes": list(report.notes),
        "people": [
            {
                "anon_handle": row.anon_handle,
                "weekly_hours": round(row.weekly_hours, 2),
                "weekly_utilisation": round(row.weekly_utilisation, 3),
                "daily_hours": {k: round(v, 2) for k, v in row.daily_hours.items()},
                "category_mix": row.category_mix,
                "severity5_items": row.severity5_items,
                "wellbeing_stops": row.wellbeing_stops,
                "opted_out_categories": list(row.opted_out_categories),
                "suspended_from_exposure": row.is_suspended_from_exposure,
            }
            for row in report.people
        ],
    }


app.include_router(items_router)
app.include_router(coverage_router)
app.include_router(annotation_router)
app.include_router(wellbeing_router)
