"""Bootstrap confidence intervals for agreement coefficients.

Build plan Phase 2: "Bootstrap confidence intervals on all agreement coefficients
(10,000 resamples)."

The resampling unit is the *unit* (the item or response), not the individual
judgement. Resampling judgements independently would break the within-unit pairing
that the coincidence matrix is built from and would produce intervals that are far
too narrow. Krippendorff's own bootstrap resamples from the coincidence matrix
instead; the unit-level bootstrap used here is the more conservative of the two and
is the one that generalises to Cohen's and Fleiss' kappa, so all three coefficients
get intervals computed the same way.

Resamples that leave a coefficient undefined — for example a resample in which
every unit drew the same score, or in which no unit is pairable — are recorded and
excluded rather than being silently counted as zero. If too many resamples are
undefined the interval is refused, because an interval computed from a small
fraction of the requested resamples is not the interval that was asked for.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np

from usalama.stats.agreement import DifferenceMetric, ReliabilityMatrix, krippendorff_alpha

#: Build plan Phase 2 specifies 10,000 resamples.
DEFAULT_RESAMPLES: Final[int] = 10_000

#: Refuse to report an interval if fewer than this fraction of resamples yielded a
#: defined coefficient.
MIN_DEFINED_FRACTION: Final[float] = 0.5


@dataclass(frozen=True, slots=True)
class BootstrapInterval:
    """A percentile bootstrap confidence interval."""

    point: float
    lower: float
    upper: float
    confidence: float
    resamples: int
    #: Number of resamples for which the coefficient was undefined and skipped.
    undefined_resamples: int
    method: str = "percentile-bootstrap-over-units"

    @property
    def width(self) -> float:
        """Width of the interval."""
        return self.upper - self.lower


def bootstrap_over_units(
    n_units: int,
    estimator: Callable[[Sequence[int]], float],
    point: float,
    resamples: int = DEFAULT_RESAMPLES,
    confidence: float = 0.95,
    seed: int = 20260914,
) -> BootstrapInterval:
    """Percentile bootstrap over unit indices.

    Parameters
    ----------
    n_units:
        Number of resampling units.
    estimator:
        Called with a sequence of unit indices (with repeats) and returning the
        coefficient. It must raise :class:`ValueError` when the coefficient is
        undefined for that resample.
    point:
        The coefficient on the full sample, reported as the point estimate.
    """
    if n_units < 2:
        msg = "bootstrap requires at least two units"
        raise ValueError(msg)
    if resamples < 1:
        msg = "resamples must be positive"
        raise ValueError(msg)

    rng = np.random.default_rng(seed)
    values: list[float] = []
    undefined = 0
    for _ in range(resamples):
        indices = rng.integers(0, n_units, size=n_units)
        try:
            values.append(estimator([int(i) for i in indices]))
        except (ValueError, ZeroDivisionError):
            undefined += 1

    if len(values) < MIN_DEFINED_FRACTION * resamples:
        msg = (
            f"bootstrap failed: only {len(values)} of {resamples} resamples yielded a "
            "defined coefficient, which is too few to report an interval from"
        )
        raise ValueError(msg)

    alpha = 1.0 - confidence
    array = np.asarray(values, dtype=np.float64)
    lower = float(np.percentile(array, 100.0 * alpha / 2.0))
    upper = float(np.percentile(array, 100.0 * (1.0 - alpha / 2.0)))
    return BootstrapInterval(
        point=point,
        lower=lower,
        upper=upper,
        confidence=confidence,
        resamples=resamples,
        undefined_resamples=undefined,
    )


def _subset(data: ReliabilityMatrix, indices: Sequence[int]) -> ReliabilityMatrix:
    """Return a matrix containing the given unit indices, with repeats."""
    return ReliabilityMatrix(
        coders=data.coders,
        # Unit labels are made unique so a repeated draw counts as a distinct unit.
        units=tuple(f"{data.units[i]}#{position}" for position, i in enumerate(indices)),
        values=tuple(tuple(row[i] for i in indices) for row in data.values),
    )


def bootstrap_alpha(
    data: ReliabilityMatrix,
    metric: DifferenceMetric = DifferenceMetric.ORDINAL,
    value_domain: Sequence[float] | None = None,
    resamples: int = DEFAULT_RESAMPLES,
    confidence: float = 0.95,
    seed: int = 20260914,
) -> BootstrapInterval:
    """Bootstrap a confidence interval for Krippendorff's alpha.

    Units are resampled with replacement, carrying their full column of coder
    judgements — including the gaps, so the missingness pattern is resampled along
    with the data rather than being assumed away.
    """
    point = krippendorff_alpha(data, metric=metric, value_domain=value_domain)

    def estimator(indices: Sequence[int]) -> float:
        return krippendorff_alpha(
            _subset(data, indices), metric=metric, value_domain=value_domain
        )

    return bootstrap_over_units(
        n_units=len(data.units),
        estimator=estimator,
        point=point,
        resamples=resamples,
        confidence=confidence,
        seed=seed,
    )


def bootstrap_kappa(
    rater_a: Sequence[int],
    rater_b: Sequence[int],
    categories: Sequence[int] | None = None,
    resamples: int = DEFAULT_RESAMPLES,
    confidence: float = 0.95,
    seed: int = 20260914,
) -> BootstrapInterval:
    """Bootstrap a confidence interval for Cohen's kappa.

    Used for the LLM-judge validation gate: protocol §A4 sets the bar at kappa
    >= 0.70, and a point estimate of 0.71 from 300 items with an interval spanning
    0.60 to 0.80 is not evidence that the bar has been cleared. The gate therefore
    has access to the interval, not only the point estimate.
    """
    from usalama.stats.agreement import cohen_kappa  # local import avoids a cycle

    point = cohen_kappa(rater_a, rater_b, categories=categories)

    def estimator(indices: Sequence[int]) -> float:
        return cohen_kappa(
            [rater_a[i] for i in indices],
            [rater_b[i] for i in indices],
            categories=categories,
        )

    return bootstrap_over_units(
        n_units=len(rater_a),
        estimator=estimator,
        point=point,
        resamples=resamples,
        confidence=confidence,
        seed=seed,
    )
