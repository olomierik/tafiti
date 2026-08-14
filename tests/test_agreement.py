"""Validation of the agreement coefficients against published worked examples.

Protocol §A4 and the build plan both require this: "a statistical function without
a validated test is not finished". Each test names its source and the value that
source publishes. Where an independent implementation is available it is used as a
second, redundant check — agreement statistics are easy to implement in a way that
is self-consistently wrong.
"""

from __future__ import annotations

import math

import numpy as np
import pytest

from usalama.stats.agreement import (
    DifferenceMetric,
    ReliabilityMatrix,
    alpha_by_group,
    cohen_kappa,
    coincidence_matrix,
    fleiss_kappa,
    krippendorff_alpha,
    landis_koch_label,
    pairwise_cohen_kappa,
)

# ---------------------------------------------------------------------------
# Krippendorff (2011), Computing Krippendorff's Alpha-Reliability.
#
# The canonical worked example: three observers, fifteen units, with substantial
# missing data. Units 1 and 5 carry a single value and are unpairable; units 2 and
# 14 carry none at all. The paper publishes alpha for each difference metric, and
# the matrix below reproduces all of them simultaneously.
# ---------------------------------------------------------------------------
N = None
KRIPPENDORFF_2011 = ReliabilityMatrix(
    coders=("A", "B", "C"),
    units=tuple(f"u{i:02d}" for i in range(1, 16)),
    values=(
        (N, N, N, N, N, 3, 4, 1, 2, 1, 1, 3, 3, N, 3),
        (1, N, 2, 1, 3, 3, 4, 3, N, N, N, N, N, N, N),
        (N, N, 2, 1, 3, 4, 4, N, 2, 1, 1, 3, 3, N, 4),
    ),
)

#: Values published by Krippendorff (2011) for the matrix above.
KRIPPENDORFF_2011_EXPECTED = {
    DifferenceMetric.NOMINAL: 0.691,
    DifferenceMetric.ORDINAL: 0.807,
    DifferenceMetric.INTERVAL: 0.811,
}


@pytest.mark.parametrize(("metric", "expected"), KRIPPENDORFF_2011_EXPECTED.items())
def test_krippendorff_alpha_matches_published_example(
    metric: DifferenceMetric, expected: float
) -> None:
    """Alpha reproduces Krippendorff (2011)'s published values to three decimals."""
    assert krippendorff_alpha(KRIPPENDORFF_2011, metric=metric) == pytest.approx(
        expected, abs=5e-4
    )


def test_ordinal_and_nominal_alpha_differ_on_the_graded_scale() -> None:
    """Ordinal alpha exceeds nominal alpha here, which is why §A4 mandates ordinal.

    Nominal alpha treats a one-point disagreement on the 0-4 scale as being as bad
    as a four-point one, and so understates agreement. This test exists to make a
    regression that silently swaps the metric visible.
    """
    nominal = krippendorff_alpha(KRIPPENDORFF_2011, metric=DifferenceMetric.NOMINAL)
    ordinal = krippendorff_alpha(KRIPPENDORFF_2011, metric=DifferenceMetric.ORDINAL)
    assert ordinal > nominal


def test_coincidence_matrix_is_symmetric_and_totals_pairable_values() -> None:
    """The coincidence matrix is symmetric and sums to the pairable value count.

    Krippendorff (2011) §2: each unit contributes ``m_u`` values weighted by
    ``1/(m_u - 1)`` across ``m_u * (m_u - 1)`` ordered pairs, so the grand total is
    the number of pairable values. In this example 27 values are recorded; unit 1
    holds a single value and units 2 and 14 hold none, so 26 values are pairable.
    """
    o, domain = coincidence_matrix(KRIPPENDORFF_2011)
    assert domain == (1.0, 2.0, 3.0, 4.0)
    assert np.allclose(o, o.T)

    recorded = sum(1 for row in KRIPPENDORFF_2011.values for v in row if v is not None)
    assert recorded == 27
    assert o.sum() == pytest.approx(26.0)


def test_krippendorff_handles_missing_data_without_dropping_units() -> None:
    """Incomplete units are used, not deleted (§A4 rationale for choosing alpha).

    Dropping every unit that is not fully coded would discard the 20%
    triple-annotation design entirely. Adding a third coder who codes only some
    units must change alpha, which it cannot do if incomplete units are dropped.
    """
    two_coders = ReliabilityMatrix(
        coders=("A", "B"),
        units=("u1", "u2", "u3", "u4"),
        values=((0, 1, 2, 3), (0, 1, 2, 3)),
    )
    with_partial_third = ReliabilityMatrix(
        coders=("A", "B", "C"),
        units=("u1", "u2", "u3", "u4"),
        values=((0, 1, 2, 3), (0, 1, 2, 3), (4, None, None, None)),
    )
    assert krippendorff_alpha(two_coders, metric=DifferenceMetric.ORDINAL) == 1.0
    assert krippendorff_alpha(with_partial_third, metric=DifferenceMetric.ORDINAL) < 1.0


def test_krippendorff_perfect_and_chance_agreement() -> None:
    """Alpha is 1 for perfect agreement and 0 for systematic disagreement."""
    perfect = ReliabilityMatrix(
        coders=("A", "B"), units=("u1", "u2", "u3"), values=((0, 2, 4), (0, 2, 4))
    )
    assert krippendorff_alpha(perfect, metric=DifferenceMetric.NOMINAL) == pytest.approx(1.0)

    # Two coders, two units, each coder using each value once in opposition: the
    # observed disagreement exactly equals the expected disagreement.
    chance = ReliabilityMatrix(
        coders=("A", "B"), units=("u1", "u2"), values=((0, 1), (1, 0))
    )
    assert krippendorff_alpha(chance, metric=DifferenceMetric.NOMINAL) < 0.0


def test_krippendorff_raises_rather_than_returning_zero_when_undefined() -> None:
    """An unpairable cell raises; it must never render as a measured zero."""
    unpairable = ReliabilityMatrix(
        coders=("A", "B"), units=("u1",), values=((3,), (None,))
    )
    with pytest.raises(ValueError, match="undefined"):
        krippendorff_alpha(unpairable)


def test_unobserved_scale_levels_do_not_change_alpha() -> None:
    """Declaring the full 0-4 scale leaves alpha unchanged, by construction.

    Krippendorff's ordinal difference function weights each level by its marginal
    frequency in the coincidence matrix, so a level nobody used carries zero weight
    and contributes nothing. That makes ordinal alpha robust to which levels a small
    cell happens to exercise — worth pinning down, because the obvious alternative
    (spacing levels by their nominal distance) does not have this property and would
    give a different answer here.
    """
    data = ReliabilityMatrix(
        coders=("A", "B"),
        units=("u1", "u2", "u3", "u4"),
        values=((0, 1, 1, 2), (0, 1, 2, 2)),
    )
    observed = krippendorff_alpha(data, metric=DifferenceMetric.ORDINAL)
    pinned = krippendorff_alpha(data, metric=DifferenceMetric.ORDINAL, value_domain=range(5))
    assert observed == pytest.approx(pinned)


def test_value_domain_rejects_out_of_scale_values() -> None:
    """A declared domain rejects values outside it rather than silently widening.

    This is what the parameter is for: a score of 5 on a 0-4 scale is a bug in the
    caller, and the coefficient must refuse it rather than quietly extend the scale
    and return a plausible number.
    """
    data = ReliabilityMatrix(
        coders=("A", "B"), units=("u1", "u2"), values=((0, 5), (0, 4))
    )
    with pytest.raises(ValueError, match="outside the declared value domain"):
        krippendorff_alpha(data, metric=DifferenceMetric.ORDINAL, value_domain=range(5))


def test_alpha_by_group_reports_none_for_unmeasurable_cells() -> None:
    """A cell that cannot be measured returns None, never a number."""
    groups = {
        "H01": ReliabilityMatrix(
            coders=("A", "B"), units=("u1", "u2"), values=((0, 3), (0, 3))
        ),
        "H02": ReliabilityMatrix(coders=("A", "B"), units=("u1",), values=((1,), (None,))),
    }
    result = alpha_by_group(groups, metric=DifferenceMetric.NOMINAL)
    assert result["H01"] == pytest.approx(1.0)
    assert result["H02"] is None


# ---------------------------------------------------------------------------
# Cohen (1960), A coefficient of agreement for nominal scales.
#
# The paper's worked example: two judges, three categories, 200 units.
# Published result: kappa = 0.492.
# ---------------------------------------------------------------------------
COHEN_1960_TABLE = ((88, 14, 18), (10, 40, 10), (2, 6, 12))
COHEN_1960_KAPPA = 0.492


def _expand_contingency(table: tuple[tuple[int, ...], ...]) -> tuple[list[int], list[int]]:
    """Expand a contingency table into paired per-unit rating vectors."""
    a: list[int] = []
    b: list[int] = []
    for i, row in enumerate(table):
        for j, count in enumerate(row):
            a.extend([i] * count)
            b.extend([j] * count)
    return a, b


def test_cohen_kappa_matches_published_example() -> None:
    """Cohen's kappa reproduces the worked example in Cohen (1960).

    Two judges classify 200 units into three categories: p_o = 0.70, p_e = 0.41,
    kappa = 0.29 / 0.59 = 0.492.
    """
    a, b = _expand_contingency(COHEN_1960_TABLE)
    assert len(a) == 200
    assert cohen_kappa(a, b) == pytest.approx(COHEN_1960_KAPPA, abs=5e-4)


def test_cohen_kappa_arithmetic_is_reproducible_by_hand() -> None:
    """The intermediate quantities match a hand computation of the same table."""
    table = np.array(COHEN_1960_TABLE, dtype=float)
    total = table.sum()
    p_o = np.trace(table) / total
    p_e = float(np.dot(table.sum(axis=1) / total, table.sum(axis=0) / total))
    assert p_o == pytest.approx(0.70)
    assert p_e == pytest.approx(0.41)
    assert (p_o - p_e) / (1 - p_e) == pytest.approx(COHEN_1960_KAPPA, abs=5e-4)


def test_cohen_kappa_perfect_and_empty() -> None:
    """Perfect agreement is 1; an empty sample raises rather than returning 0."""
    assert cohen_kappa([0, 1, 2, 3], [0, 1, 2, 3]) == pytest.approx(1.0)
    with pytest.raises(ValueError, match="empty"):
        cohen_kappa([], [])
    with pytest.raises(ValueError, match="same number"):
        cohen_kappa([1, 2], [1])


# ---------------------------------------------------------------------------
# Fleiss (1971), Measuring nominal scale agreement among many raters.
#
# The paper's worked example: 30 subjects, 6 raters each, 5 diagnostic categories.
# Published result: kappa = 0.430.
# ---------------------------------------------------------------------------
FLEISS_1971_COUNTS = (
    (0, 0, 0, 6, 0), (0, 3, 0, 0, 3), (0, 1, 4, 0, 1), (0, 0, 0, 0, 6),
    (0, 3, 0, 3, 0), (2, 0, 4, 0, 0), (0, 0, 4, 0, 2), (2, 0, 3, 1, 0),
    (2, 0, 0, 4, 0), (0, 0, 0, 0, 6), (1, 0, 0, 5, 0), (1, 1, 0, 4, 0),
    (0, 3, 3, 0, 0), (1, 0, 0, 5, 0), (0, 2, 0, 3, 1), (0, 0, 5, 0, 1),
    (3, 0, 0, 1, 2), (5, 1, 0, 0, 0), (0, 2, 0, 4, 0), (1, 0, 2, 0, 3),
    (0, 0, 0, 0, 6), (0, 1, 0, 5, 0), (0, 2, 0, 1, 3), (2, 0, 0, 4, 0),
    (1, 0, 0, 4, 1), (0, 5, 0, 1, 0), (4, 0, 0, 0, 2), (0, 2, 0, 4, 0),
    (1, 0, 5, 0, 0), (0, 0, 0, 0, 6),
)
FLEISS_1971_KAPPA = 0.430


def test_fleiss_kappa_matches_published_example() -> None:
    """Fleiss' kappa reproduces the 30-subject worked example in Fleiss (1971)."""
    assert all(sum(row) == 6 for row in FLEISS_1971_COUNTS)
    assert len(FLEISS_1971_COUNTS) == 30
    assert fleiss_kappa(FLEISS_1971_COUNTS) == pytest.approx(FLEISS_1971_KAPPA, abs=5e-4)


def test_fleiss_kappa_rejects_unequal_rater_counts() -> None:
    """Unequal rater counts raise, pointing the caller at alpha instead.

    Fleiss' kappa assumes a fixed number of raters per subject. Silently accepting
    ragged input would produce a plausible-looking number with no defined meaning,
    and the annotation design here is deliberately ragged.
    """
    with pytest.raises(ValueError, match="Krippendorff"):
        fleiss_kappa([(2, 0), (1, 0)])


def test_landis_koch_labels() -> None:
    """Benchmark labels follow Landis & Koch (1977), Table 2."""
    assert landis_koch_label(0.0) == "poor"
    assert landis_koch_label(0.30) == "fair"
    assert landis_koch_label(0.50) == "moderate"
    assert landis_koch_label(0.70) == "substantial"
    assert landis_koch_label(0.90) == "almost perfect"


def test_pairwise_kappa_uses_only_commonly_coded_units() -> None:
    """Pairwise kappa is computed over the units both coders actually coded."""
    data = ReliabilityMatrix(
        coders=("a1", "a2", "a3"),
        units=("u1", "u2", "u3", "u4"),
        values=((0, 1, 3, 4), (0, 1, 3, 4), (4, 4, None, None)),
    )
    pairs = pairwise_cohen_kappa(data)
    assert pairs[("a1", "a2")] == pytest.approx(1.0)
    assert pairs[("a1", "a3")] < 1.0


# ---------------------------------------------------------------------------
# Cross-validation against independent implementations.
#
# These are dev-only oracles. They are not a substitute for the published examples
# above — they guard against the case where this implementation and the published
# example agree by coincidence on one matrix.
# ---------------------------------------------------------------------------
krippendorff_lib = pytest.importorskip("krippendorff", reason="dev-only test oracle")
inter_rater = pytest.importorskip(
    "statsmodels.stats.inter_rater", reason="dev-only test oracle"
)


@pytest.mark.parametrize(
    "metric",
    [
        DifferenceMetric.NOMINAL,
        DifferenceMetric.ORDINAL,
        DifferenceMetric.INTERVAL,
        DifferenceMetric.RATIO,
    ],
)
def test_alpha_agrees_with_independent_implementation(metric: DifferenceMetric) -> None:
    """Alpha matches the `krippendorff` package on the canonical matrix."""
    array = np.array(
        [[np.nan if v is None else float(v) for v in row] for row in KRIPPENDORFF_2011.values]
    )
    reference = float(
        krippendorff_lib.alpha(reliability_data=array, level_of_measurement=metric.value)
    )
    assert krippendorff_alpha(KRIPPENDORFF_2011, metric=metric) == pytest.approx(
        reference, abs=1e-9
    )


def test_alpha_agrees_with_independent_implementation_on_random_data() -> None:
    """Alpha matches the reference implementation across randomised matrices.

    A single fixed example can be reproduced by a wrong implementation; a hundred
    random ones with varying missingness cannot.
    """
    rng = np.random.default_rng(20260914)
    for _ in range(100):
        n_coders = int(rng.integers(2, 5))
        n_units = int(rng.integers(6, 30))
        array = rng.integers(0, 5, size=(n_coders, n_units)).astype(float)
        array[rng.random(array.shape) < 0.3] = np.nan
        pairable = (~np.isnan(array)).sum(axis=0) >= 2
        if pairable.sum() < 2 or len({v for v in array.ravel() if not math.isnan(v)}) < 2:
            continue
        matrix = ReliabilityMatrix(
            coders=tuple(f"c{i}" for i in range(n_coders)),
            units=tuple(f"u{j}" for j in range(n_units)),
            values=tuple(
                tuple(None if math.isnan(v) else float(v) for v in row) for row in array
            ),
        )
        for metric in (DifferenceMetric.NOMINAL, DifferenceMetric.ORDINAL):
            reference = float(
                krippendorff_lib.alpha(
                    reliability_data=array, level_of_measurement=metric.value
                )
            )
            assert krippendorff_alpha(matrix, metric=metric) == pytest.approx(
                reference, abs=1e-9
            )


def test_kappas_agree_with_statsmodels() -> None:
    """Cohen's and Fleiss' kappa match statsmodels on the published examples."""
    a, b = _expand_contingency(COHEN_1960_TABLE)
    reference_cohen = float(
        inter_rater.cohens_kappa(np.array(COHEN_1960_TABLE, dtype=float)).kappa
    )
    assert cohen_kappa(a, b) == pytest.approx(reference_cohen, abs=1e-12)

    reference_fleiss = float(inter_rater.fleiss_kappa(np.array(FLEISS_1971_COUNTS)))
    assert fleiss_kappa(FLEISS_1971_COUNTS) == pytest.approx(reference_fleiss, abs=1e-12)
