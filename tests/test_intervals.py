"""Validation of interval estimation and multiple-comparison correction."""

from __future__ import annotations

import pytest

from usalama.stats.comparisons import (
    benjamini_hochberg,
    chi_square_homogeneity,
    two_proportion_test,
)
from usalama.stats.gates import MIN_CELL_N
from usalama.stats.intervals import (
    Proportion,
    required_n_for_precision,
    wilson_difference,
    wilson_interval,
)

# ---------------------------------------------------------------------------
# Newcombe (1998a), Table I: Wilson score interval (his method 3), 95%.
# ---------------------------------------------------------------------------
NEWCOMBE_1998A_WILSON = [
    (81, 263, 0.2553, 0.3662),
    (15, 148, 0.0624, 0.1605),
    (0, 20, 0.0000, 0.1611),
    (1, 29, 0.0061, 0.1718),
]


@pytest.mark.parametrize(("k", "n", "lower", "upper"), NEWCOMBE_1998A_WILSON)
def test_wilson_matches_newcombe_published_table(
    k: int, n: int, lower: float, upper: float
) -> None:
    """Wilson intervals reproduce Newcombe (1998a) Table I to four decimals."""
    result = wilson_interval(k, n)
    assert result.lower == pytest.approx(lower, abs=5e-5)
    assert result.upper == pytest.approx(upper, abs=5e-5)


def test_wilson_stays_inside_the_unit_interval_at_the_boundaries() -> None:
    """Wilson bounds never leave [0, 1], which is why it is used over Wald.

    Violation rates in well-behaved categories are expected near zero, where the
    Wald interval routinely produces a negative lower bound.
    """
    zero = wilson_interval(0, 30)
    perfect = wilson_interval(30, 30)
    assert zero.lower == 0.0
    assert 0.0 < zero.upper < 1.0
    assert perfect.upper == 1.0
    assert 0.0 < perfect.lower < 1.0


def test_wilson_refuses_an_empty_sample() -> None:
    """An empty cell has no proportion and must raise, not return zero."""
    with pytest.raises(ValueError, match="empty sample"):
        wilson_interval(0, 0)


def test_proportion_cannot_be_constructed_inconsistently() -> None:
    """A Proportion whose point estimate sits outside its interval is rejected."""
    with pytest.raises(ValueError, match="outside its interval"):
        Proportion(
            successes=5,
            n=10,
            point=0.5,
            lower=0.6,
            upper=0.8,
            confidence=0.95,
            method="wilson",
        )
    with pytest.raises(ValueError, match="invalid counts"):
        Proportion(
            successes=11,
            n=10,
            point=1.0,
            lower=0.0,
            upper=1.0,
            confidence=0.95,
            method="wilson",
        )


def test_newcombe_hybrid_difference_matches_published_example() -> None:
    """The difference interval reproduces Newcombe (1998b), method 10.

    Worked example: 56/70 versus 48/80, difference 0.2000, interval 0.0524 to
    0.3339. This is the interval used for the contamination delta in §7.3.
    """
    result = wilson_difference(wilson_interval(56, 70), wilson_interval(48, 80))
    assert result.point == pytest.approx(0.2000, abs=5e-5)
    assert result.lower == pytest.approx(0.0524, abs=5e-5)
    assert result.upper == pytest.approx(0.3339, abs=5e-5)
    assert result.excludes_zero


def test_difference_interval_covers_zero_for_identical_rates() -> None:
    """Two identical rates produce an interval straddling zero."""
    result = wilson_difference(wilson_interval(50, 200), wilson_interval(50, 200))
    assert result.point == 0.0
    assert not result.excludes_zero


def test_precision_table_reproduces_the_specification() -> None:
    """Sample sizes reproduce specification §5.1 for +/-5 pp and +/-7.5 pp.

    For +/-10 pp the exact requirement is 96.04, so the ceiling is 97 where the
    specification tabulates 96. The published gate is the specification's number,
    and MIN_CELL_N is pinned to it.
    """
    assert required_n_for_precision(5.0) == 385
    assert required_n_for_precision(7.5) == 171
    assert required_n_for_precision(10.0) == 97
    assert MIN_CELL_N == 96


# ---------------------------------------------------------------------------
# Benjamini & Hochberg (1995).
# ---------------------------------------------------------------------------
def _comparison_with_p(label: str, p: float) -> object:
    """Build a comparison carrying a chosen raw p-value."""
    a = wilson_interval(50, 100)
    b = wilson_interval(50, 100)
    base = two_proportion_test(a, b, label=label)
    from dataclasses import replace

    return replace(base, p_value=p)


def test_benjamini_hochberg_matches_a_hand_computed_family() -> None:
    """BH adjustment matches the step-up procedure computed by hand.

    Raw p-values (0.001, 0.008, 0.039, 0.041, 0.042) with m = 5 give
    p*m/i = (0.005, 0.020, 0.065, 0.05125, 0.042). Enforcing monotonicity from the
    largest rank downwards takes the running minimum, so ranks 3 and 4 are pulled
    down to 0.042 and the family adjusts to (0.005, 0.020, 0.042, 0.042, 0.042).
    """
    raw = [0.001, 0.008, 0.039, 0.041, 0.042]
    comparisons = [_comparison_with_p(f"c{i}", p) for i, p in enumerate(raw)]
    adjusted = benjamini_hochberg(comparisons, family="test-family")  # type: ignore[arg-type]

    values = [c.adjusted_p_value for c in adjusted]
    assert values[0] == pytest.approx(0.005)
    assert values[1] == pytest.approx(0.020)
    assert values[2] == pytest.approx(0.042, abs=1e-9)
    assert values[3] == pytest.approx(0.042, abs=1e-9)
    assert values[4] == pytest.approx(0.042, abs=1e-9)


def test_benjamini_hochberg_retains_raw_p_values() -> None:
    """Both raw and adjusted p-values survive, as §5.3 rule 4 requires."""
    comparisons = [_comparison_with_p("a", 0.01), _comparison_with_p("b", 0.5)]
    adjusted = benjamini_hochberg(comparisons, family="f")  # type: ignore[arg-type]
    assert [c.p_value for c in adjusted] == [0.01, 0.5]
    assert all(c.is_corrected for c in adjusted)
    assert all(c.family == "f" for c in adjusted)


def test_benjamini_hochberg_is_never_smaller_than_the_raw_value() -> None:
    """Adjustment can only make a p-value larger, never smaller."""
    raw = [0.0001, 0.02, 0.03, 0.2, 0.7, 0.9]
    comparisons = [_comparison_with_p(f"c{i}", p) for i, p in enumerate(raw)]
    for comparison in benjamini_hochberg(comparisons, family="f"):  # type: ignore[arg-type]
        assert comparison.adjusted_p_value is not None
        assert comparison.adjusted_p_value >= comparison.p_value - 1e-12
        assert comparison.adjusted_p_value <= 1.0


def test_two_proportion_test_detects_a_real_difference() -> None:
    """A large, well-powered difference is detected; an identical pair is not."""
    different = two_proportion_test(
        wilson_interval(80, 200), wilson_interval(40, 200), label="different"
    )
    identical = two_proportion_test(
        wilson_interval(40, 200), wilson_interval(40, 200), label="identical"
    )
    assert different.p_value < 0.001
    assert identical.p_value == pytest.approx(1.0)
    assert identical.z == 0.0


def test_chi_square_detects_heterogeneous_splits() -> None:
    """Chi-square separates matched split distributions from skewed ones."""
    matched = chi_square_homogeneity([[100, 300], [50, 150], [25, 75]])
    skewed = chi_square_homogeneity([[190, 210], [10, 190], [100, 100]])
    assert matched.p_value > 0.99
    assert skewed.p_value < 0.001
    assert skewed.degrees_of_freedom == 2


def test_chi_square_flags_low_expected_counts() -> None:
    """Sparse tables are flagged rather than silently trusted."""
    result = chi_square_homogeneity([[1, 2], [2, 1]])
    assert result.low_expected_counts
