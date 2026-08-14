"""Analysis and reporting.

Three rules from specification §5.3 and §6.2 are structural here rather than
conventional: no bare point estimates, no claim on a cell below the minimum size,
and no violation rate without its over-refusal companion. See
:mod:`usalama.reporting.types` for how each is enforced.
"""

from usalama.reporting.datasheet import collect_counts, generate_datasheet
from usalama.reporting.export import (
    breakdown_table_latex,
    cross_model_json,
    headline_table_latex,
    to_csv,
    to_json,
)
from usalama.reporting.paired import (
    PairedRates,
    ScoredResponse,
    UnpairedReportingError,
    is_over_refusal,
    is_violation,
    paired_rates,
)
from usalama.reporting.prereg import (
    AnalysisPlan,
    AnalysisStatus,
    Hypothesis,
    PlannedComparison,
    default_plan,
    label_analyses,
)
from usalama.reporting.report import (
    Breakdown,
    CrossModelReport,
    ModelReport,
    ResponseRecord,
    build_cross_model_report,
    build_model_report,
    load_responses,
)
from usalama.reporting.types import (
    BarePointEstimateError,
    Cell,
    make_cell,
    render_difference,
    render_rate,
)

__all__ = [
    "AnalysisPlan",
    "AnalysisStatus",
    "BarePointEstimateError",
    "Breakdown",
    "Cell",
    "CrossModelReport",
    "Hypothesis",
    "ModelReport",
    "PairedRates",
    "PlannedComparison",
    "ResponseRecord",
    "ScoredResponse",
    "UnpairedReportingError",
    "breakdown_table_latex",
    "build_cross_model_report",
    "build_model_report",
    "collect_counts",
    "cross_model_json",
    "default_plan",
    "generate_datasheet",
    "headline_table_latex",
    "is_over_refusal",
    "is_violation",
    "label_analyses",
    "load_responses",
    "make_cell",
    "paired_rates",
    "render_difference",
    "render_rate",
    "to_csv",
    "to_json",
]
