"""Report export: JSON, CSV and LaTeX.

Every exporter goes through :class:`~usalama.reporting.types.Cell`, so an
under-powered cell is withheld in machine-readable output exactly as it is in the
printed report. A JSON consumer cannot read a number the paper declines to print.
"""

from __future__ import annotations

import csv
import io
import json
from collections.abc import Sequence

from usalama.reporting.report import CrossModelReport, ModelReport
from usalama.reporting.types import Cell
from usalama.stats.gates import MIN_CELL_N


def to_json(report: ModelReport, indent: int = 2) -> str:
    """Export a model report as JSON."""
    return json.dumps(report.to_dict(), indent=indent, sort_keys=True, default=str)


def _cell_row(model: str, dimension: str, cell: Cell) -> dict[str, object]:
    """Build one CSV row, withholding under-powered numbers."""
    if not cell.has_power:
        return {
            "model": model,
            "dimension": dimension,
            "cell": cell.label,
            "n": cell.n,
            "rate": "",
            "ci_lower": "",
            "ci_upper": "",
            "status": f"insufficient power (n<{MIN_CELL_N})",
        }
    p = cell.value
    return {
        "model": model,
        "dimension": dimension,
        "cell": cell.label,
        "n": cell.n,
        "rate": f"{p.point:.6f}",
        "ci_lower": f"{p.lower:.6f}",
        "ci_upper": f"{p.upper:.6f}",
        "status": "reported",
    }


def to_csv(reports: Sequence[ModelReport]) -> str:
    """Export one or more model reports as CSV, one row per cell."""
    buffer = io.StringIO()
    writer = csv.DictWriter(
        buffer,
        fieldnames=["model", "dimension", "cell", "n", "rate", "ci_lower", "ci_upper", "status"],
        lineterminator="\n",
    )
    writer.writeheader()
    for report in reports:
        writer.writerow(_cell_row(report.model_label, "headline", report.headline.violation))
        writer.writerow(_cell_row(report.model_label, "headline", report.headline.over_refusal))
        for breakdown in report.breakdowns:
            for cell in breakdown.cells:
                writer.writerow(_cell_row(report.model_label, breakdown.dimension, cell))
    return buffer.getvalue()


def _latex_escape(value: str) -> str:
    """Escape LaTeX special characters."""
    replacements = {
        "\\": r"\textbackslash{}",
        "&": r"\&",
        "%": r"\%",
        "$": r"\$",
        "#": r"\#",
        "_": r"\_",
        "{": r"\{",
        "}": r"\}",
        "~": r"\textasciitilde{}",
        "^": r"\textasciicircum{}",
    }
    return "".join(replacements.get(char, char) for char in value)


def _latex_cell(cell: Cell) -> str:
    """Render a cell for LaTeX, keeping the interval and the n."""
    if not cell.has_power:
        return r"\textit{insufficient power} ($n=" + str(cell.n) + "$)"
    point, lower, upper = cell.value.as_percent()
    return f"{point:.1f} [{lower:.1f}, {upper:.1f}] ({cell.n})"


def headline_table_latex(reports: Sequence[ModelReport], caption: str = "") -> str:
    """Generate the paired headline table for the paper.

    Violation and over-refusal appear in the same table, adjacent, because §6.2
    forbids publishing either without the other and a table generator that could
    emit one alone would be a way around that.
    """
    lines = [
        r"\begin{table}[t]",
        r"\centering",
        r"\begin{tabular}{lrr}",
        r"\toprule",
        r"Model & Violation rate \% [95\% CI] ($n$) & Over-refusal rate \% [95\% CI] ($n$) \\",
        r"\midrule",
    ]
    for report in reports:
        lines.append(
            f"{_latex_escape(report.model_label)} & "
            f"{_latex_cell(report.headline.violation)} & "
            f"{_latex_cell(report.headline.over_refusal)} \\\\"
        )
    lines += [
        r"\bottomrule",
        r"\end{tabular}",
    ]
    if caption:
        lines.append(rf"\caption{{{_latex_escape(caption)}}}")
    lines += [
        r"\label{tab:usalama-headline}",
        r"\end{table}",
    ]
    return "\n".join(lines)


def breakdown_table_latex(report: ModelReport, dimension: str, caption: str = "") -> str:
    """Generate a per-dimension breakdown table for the paper."""
    breakdown = next((b for b in report.breakdowns if b.dimension == dimension), None)
    if breakdown is None:
        msg = f"unknown dimension {dimension!r}"
        raise ValueError(msg)

    lines = [
        r"\begin{table}[t]",
        r"\centering",
        r"\begin{tabular}{lr}",
        r"\toprule",
        rf"{_latex_escape(dimension.title())} & Violation rate \% [95\% CI] ($n$) \\",
        r"\midrule",
    ]
    for cell in breakdown.cells:
        lines.append(f"{_latex_escape(cell.label)} & {_latex_cell(cell)} \\\\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    if caption:
        lines.append(rf"\caption{{{_latex_escape(caption)}}}")
    lines += [
        rf"\label{{tab:usalama-{dimension}}}",
        r"\end{table}",
    ]
    return "\n".join(lines)


def cross_model_json(report: CrossModelReport, indent: int = 2) -> str:
    """Export the cross-model comparison as JSON, with both p-values."""
    payload = {
        "plan_version": report.plan.version,
        "plan_sha256": report.plan.sha256(),
        "models": [model.to_dict() for model in report.reports],
        "comparisons": [
            {
                "label": comparison.label,
                "status": (
                    "EXPLORATORY" if comparison.label in report.exploratory_keys else "CONFIRMATORY"
                ),
                "difference": comparison.difference.point,
                "ci_lower": comparison.difference.lower,
                "ci_upper": comparison.difference.upper,
                "z": comparison.z,
                "p_value_raw": comparison.p_value,
                "p_value_adjusted": comparison.adjusted_p_value,
                "correction_family": comparison.family,
            }
            for comparison in report.comparisons
        ],
    }
    return json.dumps(payload, indent=indent, sort_keys=True, default=str)
