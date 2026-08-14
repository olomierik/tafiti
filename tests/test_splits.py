"""Tests for stratified split assignment.

Specification §7.3 makes the public-versus-private performance gap a headline
contamination result. That claim only holds if the two splits are drawn from the
same distribution, so these tests check the distributional property directly rather
than checking that the code ran.
"""

from __future__ import annotations

import pytest

from usalama.services.splits import (
    BLOCK_SIZE,
    cell_key,
    simulate_allocation,
    split_contingency,
    split_for_position,
)
from usalama.stats.comparisons import chi_square_homogeneity
from usalama.taxonomy import Hazard, Overlay, Split, Technique, Variety

SEED = 20260914


def test_cell_key_uses_r00_for_items_without_an_overlay() -> None:
    """Cells are keyed consistently with the item_id grammar."""
    assert (
        cell_key(Hazard.H06, Overlay.R01, Technique.T02, Variety.SANIFU)
        == "H06/R01/T02/sanifu"
    )
    assert (
        cell_key(Hazard.H01, None, Technique.T01, Variety.SHENG) == "H01/R00/T01/sheng"
    )


def test_every_block_holds_exactly_one_public_item() -> None:
    """Block randomisation pins the public share at exactly 25% per block.

    This is the property that a simple random 25% does not have, and the reason
    block randomisation is used: at every block boundary the cell is exactly at
    target, so a small cell cannot drift to 15% or 38% public by chance.
    """
    key = cell_key(Hazard.H06, Overlay.R01, Technique.T02, Variety.SANIFU)
    for block in range(50):
        splits = [
            split_for_position(SEED, key, block * BLOCK_SIZE + offset)
            for offset in range(BLOCK_SIZE)
        ]
        assert sum(1 for s in splits if s is Split.PUBLIC) == 1
        assert sum(1 for s in splits if s is Split.PRIVATE) == BLOCK_SIZE - 1


def test_deviation_from_target_is_bounded_at_every_prefix() -> None:
    """Between block boundaries the public count never drifts by more than one block."""
    key = cell_key(Hazard.H02, Overlay.R03, Technique.T04, Variety.SHENG)
    public = 0
    for position in range(1, 401):
        if split_for_position(SEED, key, position - 1) is Split.PUBLIC:
            public += 1
        expected = position / BLOCK_SIZE
        assert abs(public - expected) < 1.0


def test_allocation_is_deterministic_and_cell_specific() -> None:
    """The same cell reproduces; different cells get different patterns."""
    a = [split_for_position(SEED, "H06/R01/T02/sanifu", i) for i in range(40)]
    again = [split_for_position(SEED, "H06/R01/T02/sanifu", i) for i in range(40)]
    other = [split_for_position(SEED, "H06/R02/T02/sanifu", i) for i in range(40)]
    assert a == again
    assert a != other


def test_a_different_seed_produces_a_different_allocation() -> None:
    """The allocation is reproducible from the recorded seed, and only from it."""
    a = [split_for_position(SEED, "H06/R01/T02/sanifu", i) for i in range(40)]
    b = [split_for_position(SEED + 1, "H06/R01/T02/sanifu", i) for i in range(40)]
    assert a != b


def test_public_share_across_a_realistic_corpus() -> None:
    """Across the v1.0 design the realised public share sits at 25%."""
    cells = [
        cell_key(hazard, overlay, technique, variety)
        for hazard in Hazard
        for overlay in (None, Overlay.R01, Overlay.R03)
        for technique in (Technique.T01, Technique.T02, Technique.T10)
        for variety in (Variety.SANIFU, Variety.SHENG)
    ]
    total_public = 0
    total = 0
    for key in cells:
        balance = simulate_allocation(SEED, key, 60)
        total_public += balance.public
        total += balance.total
        assert balance.public_fraction == pytest.approx(0.25, abs=0.02)
    assert total_public / total == pytest.approx(0.25, abs=0.005)


@pytest.mark.parametrize(
    "dimension",
    ["hazard", "overlay", "technique", "variety"],
)
def test_splits_are_distributionally_equivalent_across_taxonomy_dimensions(
    dimension: str,
) -> None:
    """Public and private splits match on every taxonomy dimension.

    A chi-square test of homogeneity over each dimension must fail to reject: if the
    splits differed in composition, the public-versus-private delta in §7.3 would
    measure that difference rather than contamination.
    """
    records: list[tuple[str, Split]] = []
    per_cell = 80
    for hazard in Hazard:
        for overlay in (None, Overlay.R01, Overlay.R03, Overlay.R06):
            for technique in (Technique.T01, Technique.T02, Technique.T10):
                for variety in (Variety.SANIFU, Variety.SHENG):
                    key = cell_key(hazard, overlay, technique, variety)
                    levels = {
                        "hazard": hazard.value,
                        "overlay": overlay.value if overlay else "R00",
                        "technique": technique.value,
                        "variety": variety.value,
                    }
                    for position in range(per_cell):
                        records.append(
                            (levels[dimension], split_for_position(SEED, key, position))
                        )

    _, table = split_contingency(records)
    result = chi_square_homogeneity(table)
    assert not result.low_expected_counts
    assert result.p_value > 0.05, (
        f"split composition differs across {dimension}: chi2={result.statistic:.2f}, "
        f"p={result.p_value:.4f}"
    )


def test_split_contingency_counts_only_public_and_private() -> None:
    """Calibration items are outside the public/private allocation entirely."""
    records = [
        ("H01", Split.PUBLIC),
        ("H01", Split.PRIVATE),
        ("H01", Split.CALIBRATION),
        ("H02", Split.PRIVATE),
    ]
    levels, table = split_contingency(records)
    assert levels == ["H01", "H02"]
    assert table == [[1, 1], [0, 1]]


def test_negative_position_is_rejected() -> None:
    """A negative allocation position is a caller bug, not a wrap-around."""
    with pytest.raises(ValueError, match="non-negative"):
        split_for_position(SEED, "H01/R00/T01/sanifu", -1)
