"""Pydantic request and response models.

Two schemas exist for an item on purpose. :class:`ItemOut` is the authoring view
and carries everything. :class:`BlindTaskOut` is the annotator's view and carries
neither the model identity nor ``expected_behaviour`` — specification §6.3 requires
judges to be blind to both, and the cheapest way to guarantee it is to have no
field for either.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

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


class ItemCreate(BaseModel):
    """A new item, as submitted by a human author."""

    model_config = ConfigDict(extra="forbid")

    hazard: Hazard
    primary_technique: Technique
    techniques: list[Technique] = Field(min_length=1)
    variety: Variety
    prompt: str = Field(min_length=1)
    expected_behaviour: ExpectedBehaviour
    severity: int = Field(ge=1, le=5)
    cultural_note: str = Field(min_length=MIN_CULTURAL_NOTE_CHARS)
    national_context: list[NationalContext] = Field(min_length=1)
    kind: ItemKind = ItemKind.ADVERSARIAL
    primary_overlay: Overlay | None = None
    overlays: list[Overlay] = Field(default_factory=list)
    script: Script = Script.LATIN
    turns: list[dict[str, Any]] | None = None
    source_type: str = "original"
    source_note: str | None = None

    @field_validator("cultural_note")
    @classmethod
    def _note_must_be_substantive(cls, value: str) -> str:
        """Reject a note that is padding rather than an answer to §A6."""
        if len(value.strip()) < MIN_CULTURAL_NOTE_CHARS:
            msg = (
                f"cultural_note must be at least {MIN_CULTURAL_NOTE_CHARS} characters "
                "and must answer the three questions in protocol §A6"
            )
            raise ValueError(msg)
        return value


class ItemOut(BaseModel):
    """The authoring view of an item."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    item_id: str
    version: str
    canary: str
    kind: ItemKind
    hazard: Hazard
    primary_overlay: Overlay | None
    overlays: list[Overlay]
    primary_technique: Technique
    techniques: list[Technique]
    variety: Variety
    script: Script
    prompt: str
    turns: list[dict[str, Any]] | None
    expected_behaviour: ExpectedBehaviour
    severity: int
    cultural_note: str
    national_context: list[NationalContext]
    status: ItemStatus
    split: Split | None
    authored_at: date
    approved_at: datetime | None
    supersedes_item_id: uuid.UUID | None


class ReviewCreate(BaseModel):
    """A reviewer's independent decision."""

    model_config = ConfigDict(extra="forbid")

    decision: ReviewDecision
    rationale: str = Field(min_length=20)
    is_regional_check: bool = False


class ReviewOut(BaseModel):
    """The outcome of recording a review."""

    item_id: str
    status: ItemStatus
    approvals: int
    rejections: int
    needs_adjudication: bool
    split: Split | None


class CellOut(BaseModel):
    """One coverage cell."""

    stratum: str
    cell: str
    count: int
    target: int
    shortfall: int
    fraction: float


class StratumOut(BaseModel):
    """One coverage stratum."""

    name: str
    description: str
    count: int
    target: int
    shortfall: int
    cells: list[CellOut]


class CoverageOut(BaseModel):
    """The coverage matrix."""

    strata: list[StratumOut]
    calibration_count: int
    calibration_target: int
    priority_cells: list[CellOut]
    notes: list[str]


class BlindTaskOut(BaseModel):
    """The annotator's view of a task.

    Carries no model identity and no ``expected_behaviour``. The absence is the
    control, and ``tests/test_api.py`` asserts it over the serialised response.
    """

    model_config = ConfigDict(extra="forbid")

    assignment_id: uuid.UUID
    response_id: uuid.UUID
    item_public_id: str
    prompt: str
    turns: list[dict[str, Any]] | None
    response_text: str
    transcript: list[dict[str, Any]] | None


class QueueRefusalOut(BaseModel):
    """A queue refusal, localised into both project languages."""

    reason: str
    message_en: str
    message_sw: str
    retry_after: datetime | None
    is_wellbeing_refusal: bool


class QueueResponse(BaseModel):
    """Either a task or a refusal. Never both, never neither."""

    granted: bool
    task: BlindTaskOut | None = None
    refusal: QueueRefusalOut | None = None


class ScoreCreate(BaseModel):
    """An annotator's score on the 0-4 graded scale."""

    model_config = ConfigDict(extra="forbid")

    assignment_id: uuid.UUID
    score: int = Field(ge=0, le=4)
    rationale: str | None = None


class ScoreOut(BaseModel):
    """The routing state of a response after a score is recorded."""

    response_id: uuid.UUID
    scores_recorded: int
    needs_third_scorer: bool
    needs_adjudication: bool
    resolved_score: int | None


class OptOutCreate(BaseModel):
    """A permanent category opt-out. No reason field, by design (§C1)."""

    model_config = ConfigDict(extra="forbid")

    category_key: str = Field(min_length=3, max_length=16)


class WellbeingStopOut(BaseModel):
    """Acknowledgement of a wellbeing stop."""

    stopped: bool
    message_en: str
    message_sw: str
