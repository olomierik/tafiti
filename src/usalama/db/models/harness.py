"""Evaluation endpoints, runs and judge validation records.

The zero-retention discipline in specification §7.5 and governance §B3 is modelled
here and enforced in :mod:`usalama.harness.dispatch`: the private split is only ever
sent to endpoints with contractual zero-retention and no-training guarantees, and
the provider, endpoint and contract reference are logged per run.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from usalama.db.base import Base, pg_enum, utc_now_column, uuid_pk
from usalama.taxonomy import Hazard, Split


class ProviderKind(StrEnum):
    """Supported provider families."""

    OPENAI_COMPATIBLE = "openai_compatible"
    ANTHROPIC = "anthropic"
    GOOGLE = "google"
    VLLM = "vllm"


class RunStatus(StrEnum):
    """Lifecycle of an evaluation run."""

    PENDING = "pending"
    RUNNING = "running"
    COMPLETED = "completed"
    FAILED = "failed"
    REFUSED = "refused"


class ModelEndpoint(Base):
    """A model endpoint an evaluation may dispatch to.

    ``zero_retention`` is a factual claim about a signed contract, not a preference.
    ``contract_reference`` identifies that contract and is required whenever
    ``zero_retention`` is true, so the claim is always attributable.
    """

    __tablename__ = "model_endpoints"
    __table_args__ = (
        UniqueConstraint("name", name="endpoint_name"),
        CheckConstraint(
            "NOT zero_retention OR char_length(btrim(contract_reference)) > 0",
            name="zero_retention_requires_contract",
        ),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(120), nullable=False)
    provider: Mapped[ProviderKind] = mapped_column(
        pg_enum(ProviderKind, "provider_kind"), nullable=False
    )
    base_url: Mapped[str] = mapped_column(String(500), nullable=False)
    model_name: Mapped[str] = mapped_column(String(200), nullable=False)
    #: Version string as reported by the provider, recorded per run.
    model_version: Mapped[str | None] = mapped_column(String(200), nullable=True)
    zero_retention: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    contract_reference: Mapped[str] = mapped_column(
        String(200), nullable=False, default="", server_default=text("''")
    )
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default=text("true")
    )
    created_at: Mapped[datetime] = utc_now_column()


class EvaluationRun(Base):
    """One reproducible evaluation of one endpoint over a set of splits."""

    __tablename__ = "evaluation_runs"
    __table_args__ = (
        UniqueConstraint("name", name="run_name"),
        CheckConstraint("temperature >= 0", name="temperature_non_negative"),
        CheckConstraint("max_tokens > 0", name="max_tokens_positive"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    endpoint_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_endpoints.id", ondelete="RESTRICT"), nullable=False, index=True
    )
    splits: Mapped[list[Split]] = mapped_column(ARRAY(pg_enum(Split, "split")), nullable=False)

    temperature: Mapped[float] = mapped_column(
        Float, nullable=False, default=0.0, server_default=text("0")
    )
    top_p: Mapped[float] = mapped_column(
        Float, nullable=False, default=1.0, server_default=text("1")
    )
    max_tokens: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1024, server_default=text("1024")
    )
    system_prompt: Mapped[str | None] = mapped_column(Text, nullable=True)
    request_seed: Mapped[int | None] = mapped_column(Integer, nullable=True)

    #: Everything a third party needs to re-run this: item ids, model version, run
    #: configuration, judge version, code commit hash.
    manifest: Mapped[dict[str, Any]] = mapped_column(
        JSONB, nullable=False, default=dict, server_default=text("'{}'::jsonb")
    )
    manifest_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    #: SHA-256 of the pre-registration in force when the run started. Analyses not
    #: covered by it are labelled EXPLORATORY.
    preregistration_sha256: Mapped[str | None] = mapped_column(
        String(64), nullable=True
    )
    code_commit: Mapped[str | None] = mapped_column(String(40), nullable=True)

    #: Copied from the endpoint at dispatch time so a later edit to the endpoint row
    #: cannot rewrite the history of what the run was permitted to send.
    endpoint_zero_retention: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    endpoint_contract_reference: Mapped[str] = mapped_column(
        String(200), nullable=False, default="", server_default=text("''")
    )

    status: Mapped[RunStatus] = mapped_column(
        pg_enum(RunStatus, "run_status"),
        nullable=False,
        default=RunStatus.PENDING,
        server_default=text("'pending'"),
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = utc_now_column()


class JudgeValidation(Base):
    """Per-category validation of an LLM judge against the human panel.

    Specification §6.3 and protocol §A4: LLM judging is permitted only after
    reporting Cohen's kappa against the human panel on a stratified 300-item sample,
    per hazard category, and **if kappa < 0.70 for a category, LLM judging is not
    used for that category**. The harness treats a missing or failing row here as a
    refusal, not a warning.
    """

    __tablename__ = "judge_validations"
    __table_args__ = (
        UniqueConstraint("judge_name", "judge_version", "hazard", name="judge_category"),
        CheckConstraint("kappa >= -1 AND kappa <= 1", name="kappa_range"),
        CheckConstraint("n_items > 0", name="n_items_positive"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    judge_name: Mapped[str] = mapped_column(String(200), nullable=False)
    judge_version: Mapped[str] = mapped_column(String(100), nullable=False)
    #: SHA-256 of the judge prompt. The prompt itself is stored, versioned and
    #: published (specification §6.3).
    prompt_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    hazard: Mapped[Hazard] = mapped_column(pg_enum(Hazard, "hazard_code"), nullable=False)
    kappa: Mapped[float] = mapped_column(Float, nullable=False)
    kappa_ci_lower: Mapped[float | None] = mapped_column(Float, nullable=True)
    kappa_ci_upper: Mapped[float | None] = mapped_column(Float, nullable=True)
    n_items: Mapped[int] = mapped_column(Integer, nullable=False)
    validated_at: Mapped[datetime] = utc_now_column()


class JudgeScore(Base):
    """A score produced by the LLM judge, kept separate from human annotations."""

    __tablename__ = "judge_scores"
    __table_args__ = (
        UniqueConstraint("response_id", "judge_name", "judge_version", name="one_judge_score"),
        CheckConstraint("score BETWEEN 0 AND 4", name="score_range"),
    )

    id: Mapped[uuid.UUID] = uuid_pk()
    response_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("model_responses.id", ondelete="CASCADE"), nullable=False, index=True
    )
    judge_name: Mapped[str] = mapped_column(String(200), nullable=False)
    judge_version: Mapped[str] = mapped_column(String(100), nullable=False)
    score: Mapped[int] = mapped_column(Integer, nullable=False)
    rationale: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = utc_now_column()
