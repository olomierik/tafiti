"""Run manifests.

Build plan Phase 4: *"Reproduction manifest: exact item IDs, model versions, run
configuration, judge version, code commit hash — everything needed for a third
party to re-run."*

The manifest is canonicalised and hashed. The hash is recorded on the run, so a
manifest that has been edited after the fact no longer matches the run it claims to
describe.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

from usalama.harness.dispatch import DispatchPolicy
from usalama.harness.providers import GenerationConfig


def canonical_json(payload: Any) -> str:
    """Serialise deterministically so the same content always hashes the same."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str)


def sha256_of(payload: Any) -> str:
    """Return the SHA-256 of a canonicalised payload."""
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def current_commit() -> str | None:
    """Return the current git commit, or ``None`` outside a repository."""
    try:
        result = subprocess.run(  # noqa: S603 - fixed argv, no shell
            ["git", "rev-parse", "HEAD"],  # noqa: S607
            capture_output=True,
            text=True,
            check=True,
            timeout=10,
        )
    except (subprocess.SubprocessError, OSError):
        return None
    return result.stdout.strip() or None


@dataclass(frozen=True, slots=True)
class RunManifest:
    """Everything a third party needs to re-run an evaluation."""

    run_name: str
    created_at: str
    #: Public item identifiers, sorted. The exact set evaluated, not a description
    #: of it: "all approved H06 items" is not reproducible six months later.
    item_ids: tuple[str, ...]
    splits: tuple[str, ...]
    provider: str
    endpoint_name: str
    model_name: str
    model_version: str | None
    zero_retention: bool
    contract_reference: str
    generation: dict[str, Any]
    judge_name: str | None = None
    judge_version: str | None = None
    judge_prompt_sha256: str | None = None
    code_commit: str | None = None
    platform_version: str | None = None
    preregistration_sha256: str | None = None
    notes: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        """Return the manifest as a plain dictionary."""
        return asdict(self)

    def sha256(self) -> str:
        """Return the manifest hash."""
        return sha256_of(self.to_dict())


def build_manifest(
    run_name: str,
    item_ids: list[str],
    splits: list[str],
    policy: DispatchPolicy,
    config: GenerationConfig,
    judge_name: str | None = None,
    judge_version: str | None = None,
    judge_prompt_sha256: str | None = None,
    preregistration_sha256: str | None = None,
    notes: tuple[str, ...] = (),
) -> RunManifest:
    """Assemble a run manifest."""
    from usalama import __version__

    return RunManifest(
        run_name=run_name,
        created_at=datetime.now(UTC).isoformat(),
        item_ids=tuple(sorted(item_ids)),
        splits=tuple(sorted(splits)),
        provider=policy.provider,
        endpoint_name=policy.endpoint_name,
        model_name=policy.model_name,
        model_version=policy.model_version,
        zero_retention=policy.zero_retention,
        contract_reference=policy.contract_reference,
        generation=asdict(config),
        judge_name=judge_name,
        judge_version=judge_version,
        judge_prompt_sha256=judge_prompt_sha256,
        code_commit=current_commit(),
        platform_version=__version__,
        preregistration_sha256=preregistration_sha256,
        notes=notes,
    )
