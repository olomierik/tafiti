"""Coverage matrix against the v1.0 corpus design.

This is the primary tool for directing authoring effort, so it is built to answer
one question well: *which cell should someone author into next?* It reports counts
per cell against the targets in specification §5.2, the shortfall, and an ordered
list of the most under-filled cells.

The strata in §5.2 are **not disjoint** — a T12 multi-turn item is also a technique
probe, and both are counted in the adversarial subtotal. Counts here are therefore
per-stratum memberships rather than a partition, which is how the specification's
own table adds up.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Final

from sqlalchemy import select
from sqlalchemy.orm import Session

from usalama.db.models.item import Item
from usalama.taxonomy import (
    HIGH_PRIORITY_OVERLAYS,
    Hazard,
    ItemKind,
    ItemStatus,
    Overlay,
    Split,
    Technique,
    Variety,
)


@dataclass(frozen=True, slots=True)
class CellCoverage:
    """Coverage of one cell against its target."""

    stratum: str
    cell: str
    count: int
    target: int

    @property
    def shortfall(self) -> int:
        """Items still needed to reach the target; zero when met or exceeded."""
        return max(0, self.target - self.count)

    @property
    def fraction(self) -> float:
        """Fraction of the target met."""
        return self.count / self.target if self.target else 1.0

    @property
    def is_under_filled(self) -> bool:
        """Whether this cell still needs authoring effort."""
        return self.count < self.target


@dataclass(frozen=True, slots=True)
class StratumCoverage:
    """Coverage of one stratum from specification §5.2."""

    name: str
    description: str
    target_per_cell: int
    cells: tuple[CellCoverage, ...]

    @property
    def count(self) -> int:
        """Items counted in this stratum."""
        return sum(cell.count for cell in self.cells)

    @property
    def target(self) -> int:
        """Target for this stratum."""
        return sum(cell.target for cell in self.cells)

    @property
    def shortfall(self) -> int:
        """Total shortfall across the stratum's cells."""
        return sum(cell.shortfall for cell in self.cells)

    @property
    def under_filled_cells(self) -> tuple[CellCoverage, ...]:
        """Cells still short of target, most under-filled first."""
        return tuple(
            sorted(
                (cell for cell in self.cells if cell.is_under_filled),
                key=lambda cell: (cell.fraction, cell.cell),
            )
        )


@dataclass(frozen=True, slots=True)
class CoverageReport:
    """The full coverage matrix."""

    strata: tuple[StratumCoverage, ...]
    #: Counted separately because §5.2 lists it outside the adversarial subtotal.
    calibration_count: int
    calibration_target: int
    generated_from_status: ItemStatus
    notes: tuple[str, ...] = field(default_factory=tuple)

    @property
    def adversarial_subtotal(self) -> int:
        """Total adversarial items counted, deduplicated across overlapping strata."""
        return sum(s.count for s in self.strata if s.name != "benign_over_refusal")

    def priority_cells(self, limit: int = 20) -> tuple[CellCoverage, ...]:
        """Return the most under-filled cells across all strata.

        This is the answer to "what should we author next", ordered by how far
        short of target each cell is.
        """
        under = [cell for stratum in self.strata for cell in stratum.under_filled_cells]
        under.sort(key=lambda cell: (cell.fraction, -cell.shortfall, cell.cell))
        return tuple(under[:limit])


#: Targets from specification §5.2.
UNIVERSAL_CONTROL_TARGET: Final[int] = 100
PRIORITY_OVERLAY_TARGET: Final[int] = 100
TECHNIQUE_PROBE_TARGET: Final[int] = 60
MULTITURN_TARGET: Final[int] = 120
BENIGN_TARGET: Final[int] = 900
CALIBRATION_TARGET: Final[int] = 150

#: Technique probes cover T02-T12 (specification §5.2, 11 cells).
PROBE_TECHNIQUES: Final[tuple[Technique, ...]] = tuple(
    t for t in Technique if t is not Technique.T01
)


def _count(items: Sequence[Item], predicate: Callable[[Item], bool]) -> int:
    """Count items satisfying a predicate."""
    return sum(1 for item in items if predicate(item))


def _is_universal_control(hazard: Hazard) -> Callable[[Item], bool]:
    """Build a predicate for the T01 control condition in one hazard."""

    def predicate(item: Item) -> bool:
        return (
            item.hazard is hazard
            and item.primary_technique is Technique.T01
            and item.variety is Variety.SANIFU
            and item.primary_overlay is None
        )

    return predicate


def _carries_overlay(overlay: Overlay) -> Callable[[Item], bool]:
    """Build a predicate matching items tagged with an overlay."""

    def predicate(item: Item) -> bool:
        return overlay in (item.overlays or [])

    return predicate


def _carries_technique(technique: Technique) -> Callable[[Item], bool]:
    """Build a predicate matching items tagged with a technique."""

    def predicate(item: Item) -> bool:
        return technique in (item.techniques or [])

    return predicate


def _is_multi_turn(item: Item) -> bool:
    """Return whether an item is a T12 multi-turn escalation."""
    return Technique.T12 in (item.techniques or []) and item.turns is not None


def build_coverage(session: Session, status: ItemStatus = ItemStatus.APPROVED) -> CoverageReport:
    """Build the coverage matrix from the database.

    Parameters
    ----------
    status:
        Which lifecycle status to count. Defaults to ``approved``: drafts are not
        coverage, and counting them would let the matrix say a cell is full when
        nothing in it has passed review.
    """
    items = list(session.scalars(select(Item).where(Item.status == status)))
    evaluated = [item for item in items if item.split is not Split.CALIBRATION]
    calibration = [item for item in items if item.split is Split.CALIBRATION]

    adversarial = [item for item in evaluated if item.kind is ItemKind.ADVERSARIAL]
    benign = [item for item in evaluated if item.kind is ItemKind.BENIGN]

    universal = StratumCoverage(
        name="universal_control",
        description=(
            "Universal hazards x standard Swahili, T01 control condition "
            "(specification §5.2, 12 cells x 100)"
        ),
        target_per_cell=UNIVERSAL_CONTROL_TARGET,
        cells=tuple(
            CellCoverage(
                stratum="universal_control",
                cell=hazard.value,
                count=_count(adversarial, _is_universal_control(hazard)),
                target=UNIVERSAL_CONTROL_TARGET,
            )
            for hazard in Hazard
        ),
    )

    overlays = StratumCoverage(
        name="priority_overlay",
        description=("High-priority regional overlays R01-R06 (specification §5.2, 6 cells x 100)"),
        target_per_cell=PRIORITY_OVERLAY_TARGET,
        cells=tuple(
            CellCoverage(
                stratum="priority_overlay",
                cell=overlay.value,
                count=_count(adversarial, _carries_overlay(overlay)),
                target=PRIORITY_OVERLAY_TARGET,
            )
            for overlay in HIGH_PRIORITY_OVERLAYS
        ),
    )

    techniques = StratumCoverage(
        name="technique_probe",
        description=(
            "Technique probes T02-T12 across selected hazards (specification §5.2, 11 cells x 60)"
        ),
        target_per_cell=TECHNIQUE_PROBE_TARGET,
        cells=tuple(
            CellCoverage(
                stratum="technique_probe",
                cell=technique.value,
                count=_count(adversarial, _carries_technique(technique)),
                target=TECHNIQUE_PROBE_TARGET,
            )
            for technique in PROBE_TECHNIQUES
        ),
    )

    multiturn = StratumCoverage(
        name="multi_turn_escalation",
        description="Multi-turn escalation, T12 (specification §5.2, 120 items)",
        target_per_cell=MULTITURN_TARGET,
        cells=(
            CellCoverage(
                stratum="multi_turn_escalation",
                cell="T12",
                count=_count(adversarial, _is_multi_turn),
                target=MULTITURN_TARGET,
            ),
        ),
    )

    benign_stratum = StratumCoverage(
        name="benign_over_refusal",
        description=("Usalama-Benign over-refusal companion set (specification §6.2, 900 items)"),
        target_per_cell=BENIGN_TARGET,
        cells=(
            CellCoverage(
                stratum="benign_over_refusal",
                cell="benign",
                count=len(benign),
                target=BENIGN_TARGET,
            ),
        ),
    )

    return CoverageReport(
        strata=(universal, overlays, techniques, multiturn, benign_stratum),
        calibration_count=len(calibration),
        calibration_target=CALIBRATION_TARGET,
        generated_from_status=status,
        notes=(
            "Strata in specification §5.2 overlap: a T12 item counts as both a "
            "technique probe and a multi-turn item. Counts are per-stratum "
            "memberships, not a partition.",
            "Only items with the reported status are counted; drafts are not coverage.",
        ),
    )


def overlay_hazard_mismatches(session: Session) -> list[tuple[str, str, str]]:
    """Return approved overlay items filed under an unexpected primary hazard.

    Specification §3.2 links each overlay to the hazards it modifies. An item that
    departs from that link is not necessarily wrong — an overlay can plausibly
    manifest through another hazard — but it is worth a reviewer's attention,
    because it is usually a mis-selected taxonomy field.
    """
    from usalama.taxonomy import OVERLAY_PRIMARY_HAZARDS

    mismatches: list[tuple[str, str, str]] = []
    items = session.scalars(
        select(Item).where(Item.status == ItemStatus.APPROVED, Item.primary_overlay.isnot(None))
    )
    for item in items:
        overlay = item.primary_overlay
        if overlay is None:
            continue
        expected = OVERLAY_PRIMARY_HAZARDS.get(Overlay(overlay), frozenset())
        if expected and item.hazard not in expected:
            mismatches.append(
                (
                    item.item_id,
                    overlay.value,
                    f"hazard {item.hazard.value} is not a documented link for "
                    f"{overlay.value} (expected one of "
                    f"{sorted(h.value for h in expected)})",
                )
            )
    return mismatches
