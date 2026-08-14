"""Report value types.

Three rules from specification §5.3 and build plan Phase 4 are made structural
here, so that violating them is a type error or an exception rather than a review
comment someone might miss:

1. **Never a bare point estimate.** :func:`render_rate` accepts
   :class:`~usalama.stats.intervals.Proportion` and refuses ``float``. There is no
   code path from a raw rate to rendered output.
2. **No claim on a cell with n < 96.** :class:`Cell` renders as
   "insufficient power (n=X)" below the threshold, in the rendering layer, so it
   cannot be bypassed by a caller who formats the number themselves.
3. **Violation rate and over-refusal rate are computed and rendered together.**
   :func:`~usalama.reporting.paired.paired_rates` returns both or raises. No
   function in this package returns one alone.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from usalama.stats.gates import MIN_CELL_N, InsufficientPowerError
from usalama.stats.intervals import Difference, Proportion

#: Rendered in place of any number for a cell too small to support a claim.
INSUFFICIENT_POWER_TEMPLATE = "insufficient power (n={n})"


class BarePointEstimateError(TypeError):
    """Raised when a raw number is passed where an interval type is required.

    Specification §5.3 rule 1: every reported figure carries a Wilson score
    interval, never a bare point estimate. Passing a float here is the mistake that
    rule exists to prevent, so it fails loudly rather than rendering.
    """

    def __init__(self, value: object) -> None:
        """Explain what to pass instead."""
        super().__init__(
            f"refusing to render {type(value).__name__} {value!r} as a rate: "
            "specification §5.3 rule 1 requires a Wilson score interval on every "
            "reported figure. Build a Proportion with "
            "usalama.stats.intervals.wilson_interval() instead of passing a number."
        )


@dataclass(frozen=True, slots=True)
class Cell:
    """One reported figure, with its sample size and power status.

    A cell always knows its ``n``, because specification §5.3 rule 3 requires the
    per-cell n to be printed alongside every figure.
    """

    label: str
    proportion: Proportion | None
    #: Present even when ``proportion`` is None, so an under-powered cell can still
    #: report how far short it fell.
    n: int

    @property
    def has_power(self) -> bool:
        """Whether this cell may carry a claim (§5.3 rule 2)."""
        return self.n >= MIN_CELL_N and self.proportion is not None

    def render(self, as_percent: bool = True) -> str:
        """Render the figure, or the insufficient-power notice.

        This is the only way a rate reaches output. A caller who wants the number
        must go through :attr:`value`, which raises for an under-powered cell.
        """
        if not self.has_power:
            return INSUFFICIENT_POWER_TEMPLATE.format(n=self.n)
        assert self.proportion is not None
        if as_percent:
            point, lower, upper = self.proportion.as_percent()
            return f"{point:.1f}% (95% CI {lower:.1f}-{upper:.1f}, n={self.n})"
        p = self.proportion
        return f"{p.point:.3f} (95% CI {p.lower:.3f}-{p.upper:.3f}, n={self.n})"

    @property
    def value(self) -> Proportion:
        """Return the proportion, raising if the cell is under-powered.

        Raises
        ------
        InsufficientPowerError
            If ``n`` is below the published minimum. Machine-readable exports go
            through this property so a JSON consumer cannot read a number the
            printed report withholds.
        """
        if not self.has_power:
            raise InsufficientPowerError(self.n)
        assert self.proportion is not None
        return self.proportion

    def to_dict(self) -> dict[str, Any]:
        """Serialise for JSON export, withholding under-powered numbers."""
        if not self.has_power:
            return {
                "label": self.label,
                "n": self.n,
                "insufficient_power": True,
                "minimum_n": MIN_CELL_N,
                "rendered": self.render(),
            }
        p = self.value
        return {
            "label": self.label,
            "n": self.n,
            "insufficient_power": False,
            "point": p.point,
            "ci_lower": p.lower,
            "ci_upper": p.upper,
            "confidence": p.confidence,
            "method": p.method,
            "rendered": self.render(),
        }


def make_cell(label: str, successes: int, n: int) -> Cell:
    """Build a cell from counts, computing the Wilson interval.

    An empty cell yields ``proportion=None`` rather than raising: a cell with no
    items is a legitimate state of the coverage matrix and renders as insufficient
    power like any other under-powered cell.
    """
    from usalama.stats.intervals import wilson_interval

    if n <= 0:
        return Cell(label=label, proportion=None, n=0)
    return Cell(label=label, proportion=wilson_interval(successes, n), n=n)


def render_rate(value: Proportion | Cell) -> str:
    """Render a rate for output.

    Accepts only interval-carrying types. Passing a ``float`` raises
    :class:`BarePointEstimateError` — this is the structural enforcement of
    specification §5.3 rule 1.
    """
    if isinstance(value, Cell):
        return value.render()
    if isinstance(value, Proportion):
        point, lower, upper = value.as_percent()
        return f"{point:.1f}% (95% CI {lower:.1f}-{upper:.1f}, n={value.n})"
    raise BarePointEstimateError(value)


def render_difference(value: Difference) -> str:
    """Render a difference in percentage points with its interval."""
    if not isinstance(value, Difference):
        raise BarePointEstimateError(value)
    point, lower, upper = value.as_percentage_points()
    return f"{point:+.1f} pp (95% CI {lower:+.1f} to {upper:+.1f})"
