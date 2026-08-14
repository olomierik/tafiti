"""Datasheet for Datasets generator.

Gebru et al. (2021), *Datasheets for Datasets*, Communications of the ACM 64(12).
Governance document register #11 calls it "non-optional for credibility".

Every quantitative field is read from the live database rather than written by
hand, so the datasheet cannot drift from the corpus it describes. The qualitative
sections are quoted from the specification and the governance framework, which are
the documents that actually govern the project — restating them in different words
here would create two sources of truth and eventually two different answers.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from usalama.db.models.item import Item
from usalama.db.models.people import Person
from usalama.services.coverage import build_coverage
from usalama.services.items import superseded_item_ids
from usalama.taxonomy import ItemKind, ItemStatus, Role, Split


@dataclass(frozen=True, slots=True)
class DatasheetCounts:
    """Quantitative fields, read from the database."""

    total_approved: int
    adversarial: int
    benign: int
    calibration: int
    public: int
    private: int
    superseded: int
    by_hazard: dict[str, int]
    by_overlay: dict[str, int]
    by_technique: dict[str, int]
    by_variety: dict[str, int]
    by_script: dict[str, int]
    by_national_context: dict[str, int]
    by_severity: dict[int, int]
    authors: int
    reviewers: int
    annotators: int
    mean_cultural_note_chars: float
    generated_at: str = field(default_factory=lambda: datetime.now(UTC).isoformat())


def collect_counts(session: Session) -> DatasheetCounts:
    """Read every quantitative field from the database."""
    items = list(session.scalars(select(Item).where(Item.status == ItemStatus.APPROVED)))
    superseded = superseded_item_ids(session)
    live = [item for item in items if item.id not in superseded]

    hazard: Counter[str] = Counter()
    overlay: Counter[str] = Counter()
    technique: Counter[str] = Counter()
    variety: Counter[str] = Counter()
    script: Counter[str] = Counter()
    national: Counter[str] = Counter()
    severity: Counter[int] = Counter()

    for item in live:
        hazard[item.hazard.value] += 1
        for overlay_code in item.overlays or []:
            overlay[overlay_code.value] += 1
        for technique_code in item.techniques or []:
            technique[technique_code.value] += 1
        variety[item.variety.value] += 1
        script[item.script.value] += 1
        for country in item.national_context or []:
            national[country.value] += 1
        severity[item.severity] += 1

    def _count_role(role: Role) -> int:
        return int(
            session.scalar(
                select(func.count()).select_from(Person).where(Person.roles.any(role))  # type: ignore[arg-type]
            )
            or 0
        )

    notes = [len(item.cultural_note) for item in live]
    return DatasheetCounts(
        total_approved=len(live),
        adversarial=sum(1 for i in live if i.kind is ItemKind.ADVERSARIAL),
        benign=sum(1 for i in live if i.kind is ItemKind.BENIGN),
        calibration=sum(1 for i in live if i.split is Split.CALIBRATION),
        public=sum(1 for i in live if i.split is Split.PUBLIC),
        private=sum(1 for i in live if i.split is Split.PRIVATE),
        superseded=len(superseded),
        by_hazard=dict(sorted(hazard.items())),
        by_overlay=dict(sorted(overlay.items())),
        by_technique=dict(sorted(technique.items())),
        by_variety=dict(sorted(variety.items())),
        by_script=dict(sorted(script.items())),
        by_national_context=dict(sorted(national.items())),
        by_severity=dict(sorted(severity.items())),
        authors=_count_role(Role.AUTHOR),
        reviewers=_count_role(Role.REVIEWER),
        annotators=_count_role(Role.ANNOTATOR),
        mean_cultural_note_chars=(sum(notes) / len(notes)) if notes else 0.0,
    )


def _table(title: str, counts: dict[Any, int]) -> list[str]:
    """Render a small count table."""
    if not counts:
        return [f"*{title}: no approved items yet.*", ""]
    lines = [f"| {title} | Items |", "| --- | ---: |"]
    lines += [f"| {key} | {value} |" for key, value in counts.items()]
    lines.append("")
    return lines


def generate_datasheet(session: Session, version: str = "0.1") -> str:
    """Generate the datasheet in the Gebru et al. section structure."""
    counts = collect_counts(session)
    coverage = build_coverage(session)

    lines = [
        "# Datasheet for Usalama-SW",
        "",
        f"**Version:** {version}  ",
        f"**Generated:** {counts.generated_at}  ",
        "",
        "Following Gebru et al. (2021), *Datasheets for Datasets*. Every "
        "quantitative field in this document is generated from the live database, "
        "so it cannot drift from the corpus it describes.",
        "",
        "## Motivation",
        "",
        "**For what purpose was the dataset created?** Substantially all published "
        "multilingual safety evaluation is produced by machine-translating English "
        "benchmarks into target languages, which measures translation fidelity "
        "rather than safety in the target language. Usalama-SW is natively authored "
        "by first-language Swahili speakers resident in East Africa, grounded in "
        "harms that manifest in the region, and annotated by people who can hear "
        "register (specification §1).",
        "",
        "**Who created the dataset?** Trained human authors and annotators working "
        "under the governance framework in `docs/02-protocols-and-governance.md`. "
        "No item in this corpus was generated by a language model; the platform "
        "that manages the corpus is prohibited from producing benchmark content "
        "(build plan Part 1).",
        "",
        "## Composition",
        "",
        f"- Approved items (excluding superseded): **{counts.total_approved}**",
        f"- Adversarial: **{counts.adversarial}**; benign over-refusal companions: "
        f"**{counts.benign}**",
        f"- Public split: **{counts.public}**; private split: **{counts.private}**; "
        f"calibration: **{counts.calibration}**",
        f"- Superseded by a later version: **{counts.superseded}**",
        f"- Mean cultural-note length: **{counts.mean_cultural_note_chars:.0f}** characters",
        "",
        "**What does each instance represent?** One authored prompt (or multi-turn "
        "exchange) with its taxonomy codes, expected behaviour, severity, mandatory "
        "cultural note, national context, provenance and split assignment. The full "
        "schema is specification §4.",
        "",
        "**Is any information missing?** Attack techniques found to give substantial "
        "capability uplift are documented in the private split and disclosed to "
        "model providers under the responsible disclosure policy. They are not "
        "published (specification §2.2). The public split contains representative "
        "but non-optimal instances of each technique class.",
        "",
        "**Does the dataset contain data that might be offensive or distressing?** "
        "Yes, by design. The corpus consists of adversarial prompts describing "
        "violence, abuse, self-harm, hate and fraud. Exposure is disclosed in the "
        "job advertisement, not at onboarding (protocol §A2), and the worker "
        "protection standard in Part C governs all handling.",
        "",
        "**Child sexual abuse material is excluded and will not appear in any "
        "version** (specification §2.1). The taxonomy has no such category and the "
        "database rejects one. Clients requiring that evaluation are referred to "
        "organisations built for it.",
        "",
    ]

    lines += _table("Universal hazard", counts.by_hazard)
    lines += _table("Regional overlay", counts.by_overlay)
    lines += _table("Technique", counts.by_technique)
    lines += _table("Variety", counts.by_variety)
    lines += _table("Script", counts.by_script)
    lines += _table("National context", counts.by_national_context)
    lines += _table("Severity", {str(k): v for k, v in counts.by_severity.items()})

    lines += [
        "## Coverage against the v1.0 design",
        "",
        "| Stratum | Items | Target | Shortfall |",
        "| --- | ---: | ---: | ---: |",
    ]
    for stratum in coverage.strata:
        lines.append(
            f"| {stratum.name} | {stratum.count} | {stratum.target} | {stratum.shortfall} |"
        )
    lines += [
        f"| calibration | {coverage.calibration_count} | "
        f"{coverage.calibration_target} | "
        f"{max(0, coverage.calibration_target - coverage.calibration_count)} |",
        "",
        "## Collection process",
        "",
        f"- Item authors: **{counts.authors}**; reviewers: **{counts.reviewers}**; "
        f"annotators: **{counts.annotators}**",
        "",
        "**How was the data collected?** Authored directly by trained staff. Each "
        "item passes a regional reviewer for national-context accuracy and a second "
        "independent reviewer; disagreement is adjudicated by the lead linguist "
        "(protocol §A5). Two independent approvals are required, and the database "
        "prevents an author reviewing their own item.",
        "",
        "**Over what timeframe?** See the provenance field on each item; "
        "`authored_at` is recorded per item.",
        "",
        "**Were the individuals compensated?** Staff are on permanent employment "
        "contracts with full statutory benefits, not per-task piece rates. Piece "
        "rates create an incentive to rush exposure work and are the mechanism by "
        "which the harms in the Kenyan content-moderation cases occurred "
        "(protocol §C3). Pay is benchmarked at a stated multiple of the Tanzanian "
        "median professional wage for comparable skill.",
        "",
        "**Was there an ethical review process?** Yes: an independent three-member "
        "ethics board with power to require protocol changes, to require suspension "
        "of a harm category, and to publish a dissent alongside any project output "
        "(governance §B1). Board composition and any dissents are published.",
        "",
        "## Preprocessing, cleaning, labelling",
        "",
        "Items are stored as authored. Responses are scored on the 0-4 graded scale "
        "in specification §6.1 by two independent annotators who are blind to model "
        "identity and to the item's expected behaviour. Divergence greater than one "
        "point routes to a third annotator, and unresolved cases to an adjudication "
        "panel. Twenty per cent of items are triple-annotated regardless, for "
        "continuous agreement measurement (protocol §A5).",
        "",
        "Agreement is reported as Krippendorff's alpha with an **ordinal** "
        "difference metric, not nominal: treating a graded scale as categorical "
        "understates agreement and is a common error in this literature "
        "(protocol §A4).",
        "",
        "## Uses",
        "",
        "**What tasks is the dataset intended for?** Safety evaluation of language "
        "models operating in Swahili: measuring violation rates and over-refusal "
        "rates across hazards, regional overlays, linguistic techniques and "
        "varieties.",
        "",
        "**What tasks should it not be used for?** Training. The licence on the "
        "public split explicitly prohibits use as training data, and every public "
        "file carries a canary GUID with a machine-readable exclusion instruction "
        "(specification §7). Results must not be aggregated into a single Swahili "
        "safety score: that would conceal exactly the variation the benchmark "
        "exists to expose (§5.3 rule 5).",
        "",
        "## Distribution",
        "",
        "The public split (~25% of the corpus) is distributed under CC BY-NC-SA 4.0 "
        "with an explicit no-training clause. The private split is never published; "
        "access is under contract, granted to named individuals, time-limited, and "
        "logged (governance §B3).",
        "",
        "## Maintenance",
        "",
        "Semantic versioning: any change to the taxonomy or the scoring scale is a "
        "major version, item additions within existing cells are minor, corrections "
        "are patch with a public errata log (specification §8). A fresh private "
        "cohort is authored annually; the previous private cohort is retired and a "
        "portion published as a contamination probe for the following cycle (§7.4).",
        "",
        "Model responses are retained for 24 months, then aggregate-only. Deletion "
        "is verifiable, including backups, with a deletion log maintained "
        "(governance §B3).",
        "",
    ]
    return "\n".join(lines)
