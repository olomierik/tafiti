"""Hypothesis tests and multiple-comparison correction.

Specification §5.3 rule 4: "Multiple-comparison correction (Benjamini-Hochberg)
applied across all model x category comparisons; both raw and adjusted p-values
reported." Both are carried on every :class:`Comparison`, so a report cannot show
one without the other being available.

References
----------
Benjamini, Y., & Hochberg, Y. (1995). Controlling the false discovery rate: a
    practical and powerful approach to multiple testing. *Journal of the Royal
    Statistical Society, Series B*, 57(1), 289-300.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace

from scipy.stats import chi2, norm

from usalama.stats.intervals import (
    DEFAULT_CONFIDENCE,
    Difference,
    Proportion,
    wilson_difference,
)


@dataclass(frozen=True, slots=True)
class Comparison:
    """One two-proportion comparison, carrying both raw and adjusted p-values."""

    label: str
    difference: Difference
    z: float
    p_value: float
    #: ``None`` until :func:`benjamini_hochberg` has been applied across the family.
    adjusted_p_value: float | None = None
    #: The correction family this comparison belongs to, recorded so a report can
    #: state what the adjustment was made across.
    family: str | None = None

    @property
    def is_corrected(self) -> bool:
        """Whether a multiple-comparison correction has been applied."""
        return self.adjusted_p_value is not None


def two_proportion_test(
    a: Proportion,
    b: Proportion,
    label: str,
    confidence: float = DEFAULT_CONFIDENCE,
) -> Comparison:
    r"""Two-sided test of ``a`` against ``b`` using the pooled-variance z statistic.

    .. math::

        \bar{p} = \frac{k_1 + k_2}{n_1 + n_2}, \quad
        z = \frac{\hat{p}_1 - \hat{p}_2}
                  {\sqrt{\bar{p}(1 - \bar{p})(1/n_1 + 1/n_2)}}

    The interval reported alongside is Newcombe's hybrid score interval, not the
    Wald interval implied by this z statistic: the test and the interval answer
    different questions, and the score interval has better coverage at the small
    rates this benchmark expects.
    """
    pooled = (a.successes + b.successes) / (a.n + b.n)
    variance = pooled * (1.0 - pooled) * (1.0 / a.n + 1.0 / b.n)
    if variance == 0.0:
        # Both cells are all-success or all-failure; no evidence of a difference.
        z = 0.0
        p_value = 1.0
    else:
        z = (a.point - b.point) / math.sqrt(variance)
        p_value = float(2.0 * norm.sf(abs(z)))
    return Comparison(
        label=label,
        difference=wilson_difference(a, b, confidence=confidence),
        z=z,
        p_value=p_value,
    )


def benjamini_hochberg(
    comparisons: Sequence[Comparison], family: str, alpha: float = 0.05
) -> list[Comparison]:
    r"""Apply the Benjamini-Hochberg step-up procedure across a family.

    Benjamini & Hochberg (1995): order the ``m`` raw p-values ascending, compute
    :math:`p_{(i)} \cdot m / i`, then enforce monotonicity from the largest
    downwards so the adjusted values are non-decreasing in the raw ordering. The
    adjusted value is capped at 1.

    Both raw and adjusted values are retained on the returned comparisons, as
    §5.3 rule 4 requires.

    Parameters
    ----------
    comparisons:
        The complete family. Passing a subset silently understates the correction,
        so callers assemble the whole family before calling this.
    family:
        A description of the family, recorded on each comparison for the report.
    alpha:
        Retained for documentation of the intended FDR level; the adjusted p-values
        themselves do not depend on it.
    """
    if not comparisons:
        return []
    if not 0.0 < alpha < 1.0:
        msg = f"alpha must lie in (0, 1), got {alpha!r}"
        raise ValueError(msg)

    m = len(comparisons)
    order = sorted(range(m), key=lambda i: comparisons[i].p_value)
    adjusted = [0.0] * m
    running_min = 1.0
    for rank in range(m, 0, -1):
        index = order[rank - 1]
        value = comparisons[index].p_value * m / rank
        running_min = min(running_min, value)
        adjusted[index] = min(1.0, running_min)

    return [
        replace(comparison, adjusted_p_value=adjusted[i], family=family)
        for i, comparison in enumerate(comparisons)
    ]


@dataclass(frozen=True, slots=True)
class ChiSquareResult:
    """Result of a chi-square test of independence or homogeneity."""

    statistic: float
    degrees_of_freedom: int
    p_value: float
    n: int
    #: True when any expected cell count is below 5, in which case the chi-square
    #: approximation is unreliable and the result should not be leaned on.
    low_expected_counts: bool

    @property
    def is_significant_at(self) -> float:
        """Return the p-value, named to discourage a bare significance verdict."""
        return self.p_value


def chi_square_homogeneity(table: Sequence[Sequence[int]]) -> ChiSquareResult:
    """Pearson chi-square test of homogeneity over a contingency table.

    Used to verify that the public and private splits are drawn from the same
    distribution across every taxonomy dimension (specification §7.3): the
    contamination signal only means what it is claimed to mean if the two splits
    are distributionally equivalent to begin with.

    Rows with a zero total are dropped rather than producing a division by zero;
    a taxonomy level that appears in neither split carries no information about
    whether the splits differ.
    """
    rows = [list(row) for row in table if sum(row) > 0]
    if not rows:
        msg = "contingency table is empty"
        raise ValueError(msg)
    n_cols = len(rows[0])
    if any(len(row) != n_cols for row in rows):
        msg = "contingency table rows must have equal length"
        raise ValueError(msg)

    occupied = [sum(row[j] for row in rows) for j in range(n_cols)]
    keep = [j for j in range(n_cols) if occupied[j] > 0]
    rows = [[row[j] for j in keep] for row in rows]
    n_cols = len(keep)
    if n_cols < 2 or len(rows) < 2:
        # Nothing to compare: a single occupied row or column is trivially
        # homogeneous, and the test has no degrees of freedom.
        return ChiSquareResult(
            statistic=0.0,
            degrees_of_freedom=0,
            p_value=1.0,
            n=sum(map(sum, rows)),
            low_expected_counts=True,
        )

    total = float(sum(sum(row) for row in rows))
    row_totals = [float(sum(row)) for row in rows]
    col_totals = [float(sum(row[j] for row in rows)) for j in range(n_cols)]

    statistic = 0.0
    low_expected = False
    for i, row in enumerate(rows):
        for j, observed in enumerate(row):
            expected = row_totals[i] * col_totals[j] / total
            if expected < 5.0:
                low_expected = True
            statistic += (observed - expected) ** 2 / expected

    dof = (len(rows) - 1) * (n_cols - 1)
    p_value = float(chi2.sf(statistic, dof))
    return ChiSquareResult(
        statistic=statistic,
        degrees_of_freedom=dof,
        p_value=p_value,
        n=int(total),
        low_expected_counts=low_expected,
    )
