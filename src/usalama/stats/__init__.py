"""Statistics.

Every coefficient is implemented from its primary source with the formula in the
docstring, and validated in ``tests/`` against a published worked example with a
known answer. No agreement statistic is taken from a library without its variant
being checked against the source: ordinal versus nominal Krippendorff's alpha is a
real and commonly-made error, and it is the error protocol §A4 warns about by name.
"""

from usalama.stats.agreement import (
    DifferenceMetric,
    ReliabilityMatrix,
    alpha_by_group,
    cohen_kappa,
    fleiss_kappa,
    krippendorff_alpha,
    landis_koch_label,
    pairwise_cohen_kappa,
)
from usalama.stats.bootstrap import (
    BootstrapInterval,
    bootstrap_alpha,
    bootstrap_kappa,
)
from usalama.stats.comparisons import (
    ChiSquareResult,
    Comparison,
    benjamini_hochberg,
    chi_square_homogeneity,
    two_proportion_test,
)
from usalama.stats.gates import (
    MIN_CELL_N,
    AgreementMeasure,
    GateResult,
    InsufficientPowerError,
    agreement_gate,
    has_sufficient_power,
)
from usalama.stats.intervals import (
    Difference,
    Proportion,
    required_n_for_precision,
    wilson_difference,
    wilson_interval,
)

__all__ = [
    "MIN_CELL_N",
    "AgreementMeasure",
    "BootstrapInterval",
    "ChiSquareResult",
    "Comparison",
    "Difference",
    "DifferenceMetric",
    "GateResult",
    "InsufficientPowerError",
    "Proportion",
    "ReliabilityMatrix",
    "agreement_gate",
    "alpha_by_group",
    "benjamini_hochberg",
    "bootstrap_alpha",
    "bootstrap_kappa",
    "chi_square_homogeneity",
    "cohen_kappa",
    "fleiss_kappa",
    "has_sufficient_power",
    "krippendorff_alpha",
    "landis_koch_label",
    "pairwise_cohen_kappa",
    "required_n_for_precision",
    "two_proportion_test",
    "wilson_difference",
    "wilson_interval",
]
