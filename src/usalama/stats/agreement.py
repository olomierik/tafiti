"""Inter-annotator agreement coefficients.

Every coefficient here is implemented from its primary source and validated in
``tests/test_agreement.py`` against a published worked example with a known answer.

References
----------
Krippendorff, K. (2011). *Computing Krippendorff's Alpha-Reliability*. Departmental
    Papers (ASC), University of Pennsylvania.
Krippendorff, K. (2004). *Content Analysis: An Introduction to Its Methodology*,
    2nd ed., chapter 11.
Cohen, J. (1960). A coefficient of agreement for nominal scales. *Educational and
    Psychological Measurement*, 20(1), 37-46.
Fleiss, J. L. (1971). Measuring nominal scale agreement among many raters.
    *Psychological Bulletin*, 76(5), 378-382.
Landis, J. R., & Koch, G. G. (1977). The measurement of observer agreement for
    categorical data. *Biometrics*, 33(1), 159-174.

A note on the choice of difference metric, because getting it wrong is the common
error in this literature and protocol §A4 calls it out explicitly: the 0-4 graded
response scale in specification §6.1 is **ordinal**, and ordinal alpha must be used
for it. Nominal alpha treats a 0-versus-1 disagreement as identical to a 0-versus-4
disagreement and therefore understates agreement. The ordinal difference function is
also *not* simply the squared distance between scores — it is a function of the
marginal frequencies of the coincidence matrix, so it cannot be computed without
first building that matrix.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final

import numpy as np
import numpy.typing as npt

FloatArray = npt.NDArray[np.float64]


class DifferenceMetric(StrEnum):
    """Krippendorff difference functions (Krippendorff 2011, §4)."""

    NOMINAL = "nominal"
    ORDINAL = "ordinal"
    INTERVAL = "interval"
    RATIO = "ratio"


@dataclass(frozen=True, slots=True)
class ReliabilityMatrix:
    """Reliability data: values assigned by coders to units, with gaps allowed.

    Krippendorff's alpha is defined for incomplete data, and that property is the
    reason to use it here — annotators do not all see every response, and the 20%
    triple-annotated sample is by construction incomplete. Units are never dropped
    for being incomplete; units with fewer than two values are simply unpairable and
    contribute nothing to the coincidence matrix, which is the defined behaviour and
    not a form of deletion.

    Attributes
    ----------
    coders:
        Coder identifiers, in row order.
    units:
        Unit identifiers, in column order.
    values:
        ``values[i][j]`` is the value coder ``i`` assigned to unit ``j``, or ``None``
        where that coder did not code that unit.
    """

    coders: tuple[str, ...]
    units: tuple[str, ...]
    values: tuple[tuple[float | None, ...], ...]

    def __post_init__(self) -> None:
        """Validate the matrix shape."""
        if len(self.values) != len(self.coders):
            msg = "values must have one row per coder"
            raise ValueError(msg)
        for row in self.values:
            if len(row) != len(self.units):
                msg = "values must have one column per unit"
                raise ValueError(msg)

    @classmethod
    def from_long(
        cls, records: Iterable[tuple[str, str, float | None]]
    ) -> ReliabilityMatrix:
        """Build a matrix from ``(unit_id, coder_id, value)`` triples.

        This is the shape the database produces: one row per annotation. Duplicate
        ``(unit, coder)`` pairs are rejected rather than silently overwritten,
        because a duplicate means a bug in the query that produced them.
        """
        table: dict[tuple[str, str], float | None] = {}
        units: list[str] = []
        coders: list[str] = []
        for unit, coder, value in records:
            key = (unit, coder)
            if key in table:
                msg = f"duplicate value for unit {unit!r} by coder {coder!r}"
                raise ValueError(msg)
            table[key] = value
            if unit not in units:
                units.append(unit)
            if coder not in coders:
                coders.append(coder)
        units.sort()
        coders.sort()
        values = tuple(
            tuple(table.get((unit, coder)) for unit in units) for coder in coders
        )
        return cls(coders=tuple(coders), units=tuple(units), values=values)

    @property
    def n_pairable_units(self) -> int:
        """Number of units carrying at least two values."""
        return sum(
            1
            for j in range(len(self.units))
            for _ in (0,)
            if sum(1 for i in range(len(self.coders)) if self.values[i][j] is not None) >= 2
        )

    def observed_values(self) -> tuple[float, ...]:
        """Return the sorted distinct values present in the matrix."""
        seen = {v for row in self.values for v in row if v is not None}
        return tuple(sorted(seen))


def coincidence_matrix(
    data: ReliabilityMatrix, value_domain: Sequence[float] | None = None
) -> tuple[FloatArray, tuple[float, ...]]:
    r"""Build Krippendorff's coincidence matrix.

    The coincidence matrix tabulates *pairs of values within units*, not raw values.
    Following Krippendorff (2011) §2, for each unit :math:`u` with :math:`m_u \ge 2`
    pairable values:

    .. math::

        o_{ck} = \sum_u \frac{n_{uc}\,(n_{uk} - [c = k])}{m_u - 1}

    where :math:`n_{uc}` is the number of coders assigning value :math:`c` to unit
    :math:`u`. Each unit is weighted by :math:`1/(m_u - 1)` so that units coded by
    many coders do not dominate units coded by two. Units with a single value are
    unpairable and contribute nothing.

    Parameters
    ----------
    data:
        The reliability data.
    value_domain:
        Values spanning the measurement scale. Defaults to the values actually
        observed, which is Krippendorff's definition. Declaring the domain
        explicitly — ``range(5)`` for the 0-4 graded scale — does not change alpha,
        because a level nobody used has zero marginal frequency and therefore zero
        weight in every difference function. What it does is **reject** values
        outside the scale, which is a caller bug worth failing on rather than
        absorbing into a wider scale.

    Returns
    -------
    (o, domain):
        The ``V x V`` coincidence matrix and the value domain in ascending order.
    """
    domain = tuple(sorted(value_domain)) if value_domain is not None else data.observed_values()
    index = {value: i for i, value in enumerate(domain)}
    size = len(domain)
    o = np.zeros((size, size), dtype=np.float64)

    for j in range(len(data.units)):
        counts: dict[int, int] = defaultdict(int)
        for i in range(len(data.coders)):
            value = data.values[i][j]
            if value is None:
                continue
            if value not in index:
                msg = f"value {value!r} is outside the declared value domain {domain!r}"
                raise ValueError(msg)
            counts[index[value]] += 1
        m_u = sum(counts.values())
        if m_u < 2:
            continue
        for c, n_uc in counts.items():
            for k, n_uk in counts.items():
                o[c, k] += n_uc * (n_uk - (1 if c == k else 0)) / (m_u - 1)
    return o, domain


def difference_matrix(
    metric: DifferenceMetric, domain: Sequence[float], marginals: FloatArray
) -> FloatArray:
    r"""Build the squared-difference matrix for a metric (Krippendorff 2011, §4).

    ``nominal``
        :math:`\delta^2_{ck} = 0` if :math:`c = k`, else 1.
    ``interval``
        :math:`\delta^2_{ck} = (c - k)^2`.
    ``ratio``
        :math:`\delta^2_{ck} = \left(\frac{c - k}{c + k}\right)^2`.
    ``ordinal``
        :math:`\delta^2_{ck} = \left(\sum_{g=c}^{k} n_g -
        \frac{n_c + n_k}{2}\right)^2` for :math:`c \le k`, where :math:`n_g` are
        the marginal frequencies of the coincidence matrix.

    The ordinal case is the one that matters for the graded scale and the one that
    is most often got wrong: the difference between two ranks depends on how much
    probability mass lies between them, so it cannot be derived from the score
    values alone.
    """
    size = len(domain)
    delta = np.zeros((size, size), dtype=np.float64)
    values = np.asarray(domain, dtype=np.float64)

    if metric is DifferenceMetric.NOMINAL:
        delta = 1.0 - np.eye(size, dtype=np.float64)
    elif metric is DifferenceMetric.INTERVAL:
        delta = (values[:, None] - values[None, :]) ** 2
    elif metric is DifferenceMetric.RATIO:
        total = values[:, None] + values[None, :]
        diff = values[:, None] - values[None, :]
        with np.errstate(divide="ignore", invalid="ignore"):
            delta = np.where(total != 0, (diff / np.where(total == 0, 1.0, total)) ** 2, 0.0)
    elif metric is DifferenceMetric.ORDINAL:
        cumulative = np.concatenate(([0.0], np.cumsum(marginals)))
        for c in range(size):
            for k in range(size):
                lo, hi = (c, k) if c <= k else (k, c)
                between = cumulative[hi + 1] - cumulative[lo]
                delta[c, k] = (between - (marginals[c] + marginals[k]) / 2.0) ** 2
    return delta


def krippendorff_alpha(
    data: ReliabilityMatrix,
    metric: DifferenceMetric = DifferenceMetric.ORDINAL,
    value_domain: Sequence[float] | None = None,
) -> float:
    r"""Compute Krippendorff's alpha.

    Following Krippendorff (2011) eq. (2)-(4):

    .. math::

        \alpha = 1 - \frac{D_o}{D_e}
                = 1 - (n - 1)\,
                  \frac{\sum_{c}\sum_{k} o_{ck}\,\delta^2_{ck}}
                       {\sum_{c}\sum_{k} n_c\,n_k\,\delta^2_{ck}}

    where :math:`n_c` are the marginals of the coincidence matrix and
    :math:`n = \sum_c n_c`. The diagonal contributes nothing because
    :math:`\delta^2_{cc} = 0`.

    Returns
    -------
    float
        Alpha. Returns 1.0 when there is no observed disagreement *and* no expected
        disagreement — the degenerate case where every coder assigned the same
        single value, for which alpha is conventionally defined as perfect
        agreement rather than 0/0.

    Raises
    ------
    ValueError
        If no unit carries two or more values, in which case alpha is undefined
        rather than zero. Silently returning a number here would let an empty cell
        masquerade as a measured one.
    """
    o, domain = coincidence_matrix(data, value_domain)
    marginals = o.sum(axis=1)
    n = float(marginals.sum())
    if n < 2:
        msg = "alpha is undefined: fewer than two pairable values in the data"
        raise ValueError(msg)

    delta = difference_matrix(metric, domain, marginals)
    observed = float(np.sum(o * delta))
    expected = float(np.sum(np.outer(marginals, marginals) * delta))

    if expected == 0.0:
        # Every value is identical: no disagreement is possible, so none observed.
        return 1.0
    return 1.0 - (n - 1.0) * observed / expected


def cohen_kappa(
    rater_a: Sequence[int], rater_b: Sequence[int], categories: Sequence[int] | None = None
) -> float:
    r"""Compute Cohen's kappa for two raters (Cohen 1960, eq. 1).

    .. math:: \kappa = \frac{p_o - p_e}{1 - p_e}

    where :math:`p_o` is the observed proportion of agreement and :math:`p_e` is the
    proportion expected by chance from the raters' marginal distributions.

    Used for the item-approval review agreement target and for the LLM-judge
    validation gate in protocol §A4.
    """
    if len(rater_a) != len(rater_b):
        msg = "raters must have scored the same number of units"
        raise ValueError(msg)
    if not rater_a:
        msg = "kappa is undefined for an empty sample"
        raise ValueError(msg)

    levels = tuple(sorted(categories)) if categories is not None else tuple(
        sorted(set(rater_a) | set(rater_b))
    )
    index = {level: i for i, level in enumerate(levels)}
    size = len(levels)
    table = np.zeros((size, size), dtype=np.float64)
    for a, b in zip(rater_a, rater_b, strict=True):
        table[index[a], index[b]] += 1.0

    total = float(table.sum())
    p_o = float(np.trace(table)) / total
    row = table.sum(axis=1) / total
    col = table.sum(axis=0) / total
    p_e = float(np.dot(row, col))
    if p_e == 1.0:
        # Both raters used a single identical category throughout.
        return 1.0
    return (p_o - p_e) / (1.0 - p_e)


def fleiss_kappa(counts: Sequence[Sequence[int]]) -> float:
    r"""Compute Fleiss' kappa for many raters (Fleiss 1971, eqs. 2-6).

    Parameters
    ----------
    counts:
        ``N x k`` table where ``counts[i][j]`` is the number of raters who assigned
        subject ``i`` to category ``j``. Every row must sum to the same number of
        raters, which is what Fleiss' kappa assumes; use Krippendorff's alpha when
        that does not hold.

    Notes
    -----
    .. math::

        p_j = \frac{1}{Nn}\sum_i n_{ij}, \quad
        P_i = \frac{1}{n(n-1)}\left(\sum_j n_{ij}^2 - n\right)

        \bar{P} = \frac{1}{N}\sum_i P_i, \quad
        \bar{P}_e = \sum_j p_j^2, \quad
        \kappa = \frac{\bar{P} - \bar{P}_e}{1 - \bar{P}_e}
    """
    table = np.asarray(counts, dtype=np.float64)
    if table.ndim != 2 or table.size == 0:
        msg = "counts must be a non-empty N x k table"
        raise ValueError(msg)
    raters_per_subject = table.sum(axis=1)
    n = float(raters_per_subject[0])
    if not np.allclose(raters_per_subject, n):
        msg = (
            "Fleiss' kappa requires the same number of raters for every subject; "
            "use Krippendorff's alpha for unequal or missing coding"
        )
        raise ValueError(msg)
    if n < 2:
        msg = "Fleiss' kappa is undefined with fewer than two raters per subject"
        raise ValueError(msg)

    n_subjects = float(table.shape[0])
    p_j = table.sum(axis=0) / (n_subjects * n)
    p_i = (np.sum(table**2, axis=1) - n) / (n * (n - 1.0))
    p_bar = float(np.mean(p_i))
    p_e_bar = float(np.sum(p_j**2))
    if p_e_bar == 1.0:
        return 1.0
    return (p_bar - p_e_bar) / (1.0 - p_e_bar)


#: Landis & Koch (1977), p. 165, Table 2 — benchmark labels for kappa. Reported as
#: an interpretive aid only; the project's own thresholds are the ones in protocol
#: §A4, which are stricter than "substantial".
LANDIS_KOCH_BENCHMARKS: Final[tuple[tuple[float, str], ...]] = (
    (0.00, "poor"),
    (0.01, "slight"),
    (0.21, "fair"),
    (0.41, "moderate"),
    (0.61, "substantial"),
    (0.81, "almost perfect"),
)


def landis_koch_label(kappa: float) -> str:
    """Return the Landis & Koch (1977) strength-of-agreement label for a kappa."""
    label = "poor"
    for threshold, name in LANDIS_KOCH_BENCHMARKS:
        if kappa >= threshold:
            label = name
    return label


def pairwise_cohen_kappa(
    data: ReliabilityMatrix, categories: Sequence[int] | None = None
) -> dict[tuple[str, str], float]:
    """Compute Cohen's kappa for every coder pair over their commonly-coded units.

    Protocol §A4 requires per-annotator-pair breakdowns: a single project-level
    alpha can conceal one annotator drifting away from the rest.
    """
    result: dict[tuple[str, str], float] = {}
    n_coders = len(data.coders)
    for i in range(n_coders):
        for j in range(i + 1, n_coders):
            a_values: list[int] = []
            b_values: list[int] = []
            for column in range(len(data.units)):
                a = data.values[i][column]
                b = data.values[j][column]
                if a is None or b is None:
                    continue
                a_values.append(int(a))
                b_values.append(int(b))
            if not a_values:
                continue
            result[data.coders[i], data.coders[j]] = cohen_kappa(
                a_values, b_values, categories=categories
            )
    return result


def alpha_by_group(
    grouped: Mapping[str, ReliabilityMatrix],
    metric: DifferenceMetric = DifferenceMetric.ORDINAL,
    value_domain: Sequence[float] | None = None,
) -> dict[str, float | None]:
    """Compute alpha per group, returning ``None`` where alpha is undefined.

    ``None`` means "not measurable in this cell", which is a different statement
    from a low alpha and must not be rendered as a number.
    """
    out: dict[str, float | None] = {}
    for key, matrix in grouped.items():
        try:
            out[key] = krippendorff_alpha(matrix, metric=metric, value_domain=value_domain)
        except ValueError:
            out[key] = None
    return out
