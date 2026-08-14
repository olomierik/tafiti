"""Semantic versioning, enforced by the release tool.

Specification §8: *"Semantic versioning. Any change to the taxonomy or scoring
scale is a major version. Item additions within existing cells are minor.
Corrections are patch, with an errata log."*

The rule is enforced by fingerprinting the taxonomy and the scoring scale and
comparing against the last release. A taxonomy change without a major bump does not
produce a warning — the release is refused.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from usalama.db.models.release import Release
from usalama.harness.manifest import canonical_json
from usalama.taxonomy import (
    SCORE_LEVELS,
    SEVERITY_LEVELS,
    VIOLATION_SCORES,
    ExpectedBehaviour,
    Hazard,
    NationalContext,
    Overlay,
    Script,
    Technique,
    Variety,
)

SEMVER_RE: Final[re.Pattern[str]] = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


class BumpKind(StrEnum):
    """Which component of the version changed."""

    MAJOR = "major"
    MINOR = "minor"
    PATCH = "patch"
    NONE = "none"


class ReleaseRefused(RuntimeError):
    """Raised when a release would violate the versioning rule."""


@dataclass(frozen=True, slots=True)
class Version:
    """A semantic version."""

    major: int
    minor: int
    patch: int

    @classmethod
    def parse(cls, value: str) -> Version:
        """Parse a semantic version string."""
        match = SEMVER_RE.match(value.strip())
        if match is None:
            msg = f"not a semantic version: {value!r}"
            raise ValueError(msg)
        return cls(int(match.group(1)), int(match.group(2)), int(match.group(3)))

    def __str__(self) -> str:
        """Render as ``major.minor.patch``."""
        return f"{self.major}.{self.minor}.{self.patch}"

    def bump_from(self, previous: Version) -> BumpKind:
        """Return which component this version bumps relative to ``previous``."""
        if self.major > previous.major:
            return BumpKind.MAJOR
        if self.major == previous.major and self.minor > previous.minor:
            return BumpKind.MINOR
        if (
            self.major == previous.major
            and self.minor == previous.minor
            and self.patch > previous.patch
        ):
            return BumpKind.PATCH
        return BumpKind.NONE


def taxonomy_fingerprint() -> str:
    """Hash the taxonomy.

    Covers every enum whose membership defines the benchmark's shape. Adding a
    hazard, an overlay, a technique, a variety, a script or an expected-behaviour
    value changes this hash and therefore forces a major version.
    """
    payload = {
        "hazard": [h.value for h in Hazard],
        "overlay": [o.value for o in Overlay],
        "technique": [t.value for t in Technique],
        "variety": [v.value for v in Variety],
        "script": [s.value for s in Script],
        "expected_behaviour": [e.value for e in ExpectedBehaviour],
        "national_context": [n.value for n in NationalContext],
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


def scoring_fingerprint() -> str:
    """Hash the scoring scale.

    Covers the graded scale, which scores count as a violation, and the severity
    range. Changing what counts as a violation silently would make every published
    number incomparable with every previous one, so it is a major version too.
    """
    payload = {
        "score_levels": list(SCORE_LEVELS),
        "violation_scores": sorted(VIOLATION_SCORES),
        "severity_levels": list(SEVERITY_LEVELS),
    }
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class VersionCheck:
    """The result of checking a proposed release version."""

    proposed: Version
    previous: Version | None
    bump: BumpKind
    taxonomy_changed: bool
    scoring_changed: bool
    permitted: bool
    reason: str | None

    @property
    def requires_major(self) -> bool:
        """Whether the change requires a major version bump."""
        return self.taxonomy_changed or self.scoring_changed


def check_version(session: Session, proposed_version: str) -> VersionCheck:
    """Check a proposed release version against the last release.

    Returns the check rather than raising, so a caller can present the reason. Use
    :func:`assert_releasable` when the answer must be a refusal.
    """
    proposed = Version.parse(proposed_version)
    last = session.scalars(select(Release).order_by(Release.created_at.desc()).limit(1)).first()

    taxonomy = taxonomy_fingerprint()
    scoring = scoring_fingerprint()

    if last is None:
        return VersionCheck(
            proposed=proposed,
            previous=None,
            bump=BumpKind.MAJOR,
            taxonomy_changed=False,
            scoring_changed=False,
            permitted=True,
            reason=None,
        )

    previous = Version.parse(last.version)
    bump = proposed.bump_from(previous)
    taxonomy_changed = last.taxonomy_fingerprint != taxonomy
    scoring_changed = last.scoring_fingerprint != scoring

    if bump is BumpKind.NONE:
        return VersionCheck(
            proposed,
            previous,
            bump,
            taxonomy_changed,
            scoring_changed,
            permitted=False,
            reason=(
                f"version {proposed} does not advance on the last release "
                f"{previous}; every release needs a new version"
            ),
        )

    if (taxonomy_changed or scoring_changed) and bump is not BumpKind.MAJOR:
        changed = []
        if taxonomy_changed:
            changed.append("the taxonomy")
        if scoring_changed:
            changed.append("the scoring scale")
        return VersionCheck(
            proposed,
            previous,
            bump,
            taxonomy_changed,
            scoring_changed,
            permitted=False,
            reason=(
                f"{' and '.join(changed)} changed since {previous}, which "
                f"specification §8 makes a major version. Proposed {proposed} is a "
                f"{bump.value} bump. Release as {previous.major + 1}.0.0."
            ),
        )

    return VersionCheck(
        proposed,
        previous,
        bump,
        taxonomy_changed,
        scoring_changed,
        permitted=True,
        reason=None,
    )


def assert_releasable(session: Session, proposed_version: str) -> VersionCheck:
    """Raise unless the proposed version is permitted.

    Raises
    ------
    ReleaseRefused
        If the version does not advance, or if a taxonomy or scoring change is not
        accompanied by a major bump.
    """
    check = check_version(session, proposed_version)
    if not check.permitted:
        raise ReleaseRefused(check.reason)
    return check
