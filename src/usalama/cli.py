"""Command-line interface.

Nothing here creates benchmark content. The commands operate on content that
humans authored through the annotation platform.
"""

from __future__ import annotations

import json
import sys
from datetime import UTC, datetime
from pathlib import Path

import typer

from usalama.config import get_settings
from usalama.db.session import session_scope

app = typer.Typer(
    help="Usalama-SW platform tooling.",
    no_args_is_help=True,
    add_completion=False,
)
release_app = typer.Typer(help="Release and reproducibility.", no_args_is_help=True)
report_app = typer.Typer(help="Analysis and reporting.", no_args_is_help=True)
app.add_typer(release_app, name="release")
app.add_typer(report_app, name="report")


@app.command()
def coverage(as_json: bool = typer.Option(False, "--json")) -> None:
    """Show the coverage matrix and the cells most in need of authoring effort."""
    from usalama.services.coverage import build_coverage

    with session_scope() as session:
        report = build_coverage(session)
        if as_json:
            payload = {
                "strata": [
                    {
                        "name": stratum.name,
                        "count": stratum.count,
                        "target": stratum.target,
                        "shortfall": stratum.shortfall,
                        "cells": [
                            {"cell": cell.cell, "count": cell.count, "target": cell.target}
                            for cell in stratum.cells
                        ],
                    }
                    for stratum in report.strata
                ],
                "calibration": {
                    "count": report.calibration_count,
                    "target": report.calibration_target,
                },
            }
            typer.echo(json.dumps(payload, indent=2))
            return

        for stratum in report.strata:
            typer.echo(f"\n{stratum.name}  ({stratum.count}/{stratum.target})")
            typer.echo(f"  {stratum.description}")
            for cell in stratum.cells:
                bar = "#" * int(20 * min(1.0, cell.fraction))
                typer.echo(
                    f"    {cell.cell:8s} {cell.count:5d}/{cell.target:<5d} "
                    f"{bar:<20s} short {cell.shortfall}"
                )
        typer.echo(f"\ncalibration  ({report.calibration_count}/{report.calibration_target})")
        typer.echo("\nAuthor next, most under-filled first:")
        for cell in report.priority_cells(limit=10):
            typer.echo(f"  {cell.stratum}/{cell.cell}: {cell.shortfall} items short")


@app.command()
def verify_taxonomy() -> None:
    """Verify the database enums match the Python taxonomy."""
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    from seed import verify_taxonomy as check  # type: ignore[import-not-found]

    with session_scope() as session:
        problems = check(session)
    if problems:
        for problem in problems:
            typer.echo(f"  - {problem}", err=True)
        raise typer.Exit(code=1)
    typer.echo("Taxonomy matches the database.")


@report_app.command("prereg")
def emit_preregistration(
    output: Path = typer.Option(Path("artifacts/preregistration.md"), "--output"),
    version: str = typer.Option("1.0", "--version"),
) -> None:
    """Emit the pre-registration document and print its hash.

    Publish this on OSF **before** running a single model. The hash is recorded on
    every run made under the plan, so a later edit cannot pass as the registered
    version.
    """
    from usalama.reporting.prereg import default_plan

    plan = default_plan(version=version)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(plan.render_markdown(), encoding="utf-8")
    typer.echo(f"Wrote {output}")
    typer.echo(f"SHA-256: {plan.sha256()}")
    typer.echo(
        "\nPublish this on OSF before any evaluation run. Any analysis not listed "
        "in it will be labelled EXPLORATORY in the report output."
    )


@report_app.command("datasheet")
def emit_datasheet(
    output: Path = typer.Option(Path("artifacts/datasheet.md"), "--output"),
    version: str = typer.Option("0.1", "--version"),
) -> None:
    """Generate the Datasheet for Datasets from the live database."""
    from usalama.reporting.datasheet import generate_datasheet

    with session_scope() as session:
        content = generate_datasheet(session, version=version)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(content, encoding="utf-8")
    typer.echo(f"Wrote {output}")


@release_app.command("check-version")
def check_release_version(version: str) -> None:
    """Check a proposed release version against the specification §8 rule."""
    from usalama.release.versioning import check_version

    with session_scope() as session:
        check = check_version(session, version)
    if check.permitted:
        typer.echo(f"{version} may be released ({check.bump.value} bump).")
        return
    typer.echo(f"REFUSED: {check.reason}", err=True)
    raise typer.Exit(code=1)


@release_app.command("export")
def export_release(
    version: str,
    destination: Path = typer.Option(Path("artifacts/release"), "--destination"),
    record: bool = typer.Option(True, "--record/--no-record"),
) -> None:
    """Export the public split, verify canaries, and record the release."""
    from usalama.release.export import export_public_split, record_release
    from usalama.release.versioning import ReleaseRefused, assert_releasable

    with session_scope() as session:
        try:
            assert_releasable(session, version)
        except ReleaseRefused as exc:
            typer.echo(f"REFUSED: {exc}", err=True)
            raise typer.Exit(code=1) from exc

        target = destination / version
        export = export_public_split(session, target, version)
        typer.echo(f"Exported {export.item_count} public items to {target}")
        for name, digest in sorted(export.digests.items()):
            typer.echo(f"  {digest[:16]}  {name}")
        typer.echo(f"Canary GUIDs embedded and verified: {len(export.canaries)}")
        if record:
            record_release(session, version, export)
            typer.echo(f"Recorded release {version}.")


@release_app.command("site")
def build_documentation_site(
    destination: Path = typer.Option(Path("artifacts/site"), "--destination"),
    version: str = typer.Option("0.1.0", "--version"),
) -> None:
    """Build the static documentation site."""
    from usalama.release.errata import list_errata, render_errata_markdown
    from usalama.release.site import build_site
    from usalama.reporting.datasheet import generate_datasheet

    docs = Path("docs")
    with session_scope() as session:
        pages = build_site(
            destination,
            version=version,
            specification=(docs / "01-benchmark-specification.md").read_text(encoding="utf-8"),
            protocol=(docs / "02-protocols-and-governance.md").read_text(encoding="utf-8"),
            datasheet=generate_datasheet(session, version=version),
            errata=render_errata_markdown(list_errata(session)),
        )
    for page in pages:
        typer.echo(f"  {page}")
    typer.echo(f"Built {len(pages)} pages in {destination}")


@release_app.command("expire-grants")
def expire_grants() -> None:
    """Mark expired private-split grants as revoked.

    Bookkeeping only: authentication already refuses an expired credential, whether
    or not this has run.
    """
    from usalama.release.access import expire_stale_grants

    with session_scope() as session:
        count = expire_stale_grants(session, datetime.now(UTC))
    typer.echo(f"Expired {count} grant(s).")


@app.command()
def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Run the API server."""
    import uvicorn

    typer.echo(f"Database: {get_settings().database_url}")
    uvicorn.run("usalama.api.main:app", host=host, port=port, reload=False)


if __name__ == "__main__":
    app()
