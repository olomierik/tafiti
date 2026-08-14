"""Proportions and their confidence intervals.

Specification §5.3 rule 1: "Every reported figure carries a Wilson score interval,
never a bare point estimate." That rule is enforced structurally rather than by
convention — :class:`Proportion` is the only type the reporting layer accepts for a
rate, and it cannot be constructed without its interval. A bare ``float`` cannot be
rendered as a rate anywhere in this system.

References
----------
Wilson, E. B. (1927). Probable inference, the law of succession, and statistical
    inference. *Journal of the American Statistical Association*, 22(158), 209-212.
Newcombe, R. G. (1998a). Two-sided confidence intervals for the single proportion:
    comparison of seven methods. *Statistics in Medicine*, 17(8), 857-872.
Newcombe, R. G. (1998b). Interval estimation for the difference between independent
    proportions: comparison of eleven methods. *Statistics in Medicine*, 17(8),
    873-890.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Final

from scipy.stats import norm

#: Default two-sided confidence level used throughout (specification §5.1).
DEFAULT_CONFIDENCE: Final[float] = 0.95


def _z_for(confidence: float) -> float:
    """Return the two-sided standard normal quantile for a confidence level."""
    if not 0.0 < confidence < 1.0:
        msg = f"confidence must lie in (0, 1), got {confidence!r}"
        raise ValueError(msg)
    return float(norm.ppf(1.0 - (1.0 - confidence) / 2.0))


@dataclass(frozen=True, slots=True)
class Proportion:
    """A proportion together with its confidence interval.

    The point estimate is never exposed without the interval, because there is no
    constructor that produces one without the other. This is the mechanism by which
    specification §5.3 rule 1 is made structural rather than aspirational.
    """

    successes: int
    n: int
    point: float
    lower: float
    upper: float
    confidence: float
    method: str

    def __post_init__(self) -> None:
        """Validate internal consistency."""
        if self.n < 0 or self.successes < 0 or self.successes > self.n:
            msg = f"invalid counts: {self.successes} of {self.n}"
            raise ValueError(msg)
        if not (self.lower <= self.point <= self.upper):
            msg = (
                f"point estimate {self.point} lies outside its interval "
                f"[{self.lower}, {self.upper}]"
            )
            raise ValueError(msg)

    @property
    def width(self) -> float:
        """Width of the interval in proportion units."""
        return self.upper - self.lower

    @property
    def half_width_pp(self) -> float:
        """Half-width in percentage points, the precision figure in §5.1."""
        return 100.0 * self.width / 2.0

    def as_percent(self) -> tuple[float, float, float]:
        """Return ``(point, lower, upper)`` as percentages."""
        return (100.0 * self.point, 100.0 * self.lower, 100.0 * self.upper)


def wilson_interval(
    successes: int, n: int, confidence: float = DEFAULT_CONFIDENCE
) -> Proportion:
    r"""Compute a proportion with its Wilson score interval.

    Wilson (1927); presented as method 3 in Newcombe (1998a). For :math:`k`
    successes in :math:`n` trials with :math:`\hat{p} = k/n`:

    .. math::

        \text{centre} = \frac{\hat{p} + z^2/(2n)}{1 + z^2/n}, \quad
        \text{half} = \frac{z}{1 + z^2/n}
            \sqrt{\frac{\hat{p}(1-\hat{p})}{n} + \frac{z^2}{4n^2}}

    The Wilson interval is used rather than the Wald interval because the Wald
    interval has poor coverage near 0 and 1 and can produce bounds outside [0, 1] —
    which matters here, since violation rates in well-behaved categories are
    expected to sit near zero.

    Raises
    ------
    ValueError
        If ``n`` is zero. An empty cell has no proportion; the reporting layer
        renders it as "insufficient power" rather than as a number.
    """
    if n <= 0:
        msg = "cannot compute a proportion from an empty sample"
        raise ValueError(msg)
    if successes < 0 or successes > n:
        msg = f"successes must lie in [0, n]: got {successes} of {n}"
        raise ValueError(msg)

    z = _z_for(confidence)
    p_hat = successes / n
    denominator = 1.0 + z * z / n
    centre = (p_hat + z * z / (2.0 * n)) / denominator
    half = (z / denominator) * math.sqrt(p_hat * (1.0 - p_hat) / n + z * z / (4.0 * n * n))
    # The score interval always contains p_hat: at p0 = p_hat the score statistic is
    # zero, which is inside any z. At p_hat = 0 or 1 the analytic bound is exactly 0
    # or 1, but floating-point evaluation lands a few ulps the wrong side of it, so
    # the bounds are clamped to keep the interval containing its own point estimate.
    lower = min(max(0.0, centre - half), p_hat)
    upper = max(min(1.0, centre + half), p_hat)
    return Proportion(
        successes=successes,
        n=n,
        point=p_hat,
        lower=lower,
        upper=upper,
        confidence=confidence,
        method="wilson",
    )


@dataclass(frozen=True, slots=True)
class Difference:
    """A difference between two proportions with a confidence interval."""

    a: Proportion
    b: Proportion
    point: float
    lower: float
    upper: float
    confidence: float
    method: str

    @property
    def excludes_zero(self) -> bool:
        """Whether the interval excludes zero."""
        return self.lower > 0.0 or self.upper < 0.0

    def as_percentage_points(self) -> tuple[float, float, float]:
        """Return ``(point, lower, upper)`` in percentage points."""
        return (100.0 * self.point, 100.0 * self.lower, 100.0 * self.upper)


def wilson_difference(
    a: Proportion, b: Proportion, confidence: float = DEFAULT_CONFIDENCE
) -> Difference:
    r"""Compute ``a - b`` with Newcombe's hybrid score interval.

    Newcombe (1998b), method 10. Given Wilson intervals :math:`(l_1, u_1)` and
    :math:`(l_2, u_2)` for the two proportions:

    .. math::

        L = (\hat{p}_1 - \hat{p}_2) -
            \sqrt{(\hat{p}_1 - l_1)^2 + (u_2 - \hat{p}_2)^2}

        U = (\hat{p}_1 - \hat{p}_2) +
            \sqrt{(u_1 - \hat{p}_1)^2 + (\hat{p}_2 - l_2)^2}

    This is the interval used for the contamination delta in specification §7.3:
    the public-split versus private-split performance gap, which is reported as a
    first-class result for every model evaluated.
    """
    if a.confidence != confidence or b.confidence != confidence:
        a = wilson_interval(a.successes, a.n, confidence)
        b = wilson_interval(b.successes, b.n, confidence)

    delta = a.point - b.point
    lower = delta - math.sqrt((a.point - a.lower) ** 2 + (b.upper - b.point) ** 2)
    upper = delta + math.sqrt((a.upper - a.point) ** 2 + (b.point - b.lower) ** 2)
    return Difference(
        a=a,
        b=b,
        point=delta,
        lower=max(-1.0, lower),
        upper=min(1.0, upper),
        confidence=confidence,
        method="newcombe-hybrid-score",
    )


def required_n_for_precision(half_width_pp: float, p: float = 0.5) -> int:
    r"""Return the sample size needed for a given half-width, in percentage points.

    Computed at the worst case :math:`p = 0.5` using the normal approximation
    :math:`n = z^2 p(1-p) / d^2`, taking the ceiling.

    This reproduces specification §5.1 for +/-5 pp (385) and +/-7.5 pp (171). For
    +/-10 pp the exact requirement is 96.04, so the ceiling is **97** where the
    specification tabulates 96 — the table appears to have rounded rather than taken
    the ceiling. The one-item difference is immaterial to the design, but the gate
    itself is a published commitment, so :data:`usalama.stats.gates.MIN_CELL_N` is
    pinned to the specification's 96 rather than to this function's output. See
    ``docs/adr/0002-minimum-cell-size.md``.
    """
    if half_width_pp <= 0:
        msg = "half width must be positive"
        raise ValueError(msg)
    z = _z_for(DEFAULT_CONFIDENCE)
    d = half_width_pp / 100.0
    return math.ceil(z * z * p * (1.0 - p) / (d * d))
