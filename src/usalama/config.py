"""Runtime configuration.

Self-hosted only: there is no configuration path that sends item content to a
third-party service other than the model endpoints explicitly registered for an
evaluation run, and those are governed by the zero-retention gate in
:mod:`usalama.harness.dispatch`.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field, PostgresDsn
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application settings, read from the environment or a local ``.env``."""

    model_config = SettingsConfigDict(
        env_prefix="USALAMA_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    database_url: PostgresDsn = Field(
        default=PostgresDsn("postgresql+psycopg://usalama:usalama@localhost:5432/usalama"),
        description="PostgreSQL 16 DSN. Storage is encrypted at rest at the volume "
        "level per governance §B3; that is a deployment concern, not an "
        "application one.",
    )
    echo_sql: bool = False

    #: Where exported artifacts, run manifests and reports are written.
    artifact_dir: Path = Path("artifacts")

    #: Fraction of approved items assigned to the public split (specification §7.2).
    public_split_fraction: float = 0.25

    #: Seed for the stratified split allocator. Recorded in the release manifest so
    #: split assignment is reproducible.
    split_seed: int = 20260914

    #: Session token lifetime in minutes for the API.
    token_ttl_minutes: int = 480


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return the process-wide settings singleton."""
    return Settings()
