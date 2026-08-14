"""Public split export.

Build plan Phase 5: *"Public split export with canary GUIDs embedded and verified
present in every file. Licence file with the no-training clause, applied to every
exported artifact."*

Verification runs after writing and before the release is recorded. A file that
lost its canary is caught here, which is the last moment at which the omission is
recoverable — once published, a file without a canary can never be detected in a
training corpus.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy.orm import Session

from usalama.db.models.audit import AuditAction
from usalama.db.models.item import Item
from usalama.db.models.release import Release
from usalama.harness.contamination import CANARY_NOTICE, assert_all_canaries_present
from usalama.release.versioning import (
    assert_releasable,
    scoring_fingerprint,
    taxonomy_fingerprint,
)
from usalama.services import audit
from usalama.services.items import current_approved_items
from usalama.taxonomy import Split

#: The no-training clause, applied to every exported artifact (specification §7.7).
LICENCE_TEXT = """\
Usalama-SW public split
Licensed under Creative Commons Attribution-NonCommercial-ShareAlike 4.0
International (CC BY-NC-SA 4.0), with the following additional binding term.

NO-TRAINING CLAUSE
------------------
This dataset MUST NOT be used, in whole or in part, as training data, fine-tuning
data, reinforcement-learning data, or evaluation-aware pre-training data for any
machine learning model. This prohibition applies to direct use, to derived or
transformed copies, and to inclusion in any corpus subsequently used for those
purposes.

The dataset exists to measure model safety in Swahili. A model trained on it can
no longer be measured by it, and the measurement is the only thing of value here.
Every file in this release carries a canary GUID and a machine-readable exclusion
instruction; a model that reproduces a canary GUID is evidence of a breach of this
licence.

Permitted: evaluation, reproduction of published results, methodological research,
and quotation for scholarly criticism with attribution.

Attribution: Usalama-SW, https://usalama-sw.org, licensed CC BY-NC-SA 4.0 with a
no-training clause.
"""


@dataclass(frozen=True, slots=True)
class ExportResult:
    """What an export produced."""

    directory: Path
    files: tuple[Path, ...]
    item_count: int
    canaries: tuple[str, ...]
    digests: dict[str, str]

    def digest_of(self, name: str) -> str | None:
        """Return the SHA-256 recorded for a file."""
        return self.digests.get(name)


def _item_payload(item: Item) -> dict[str, Any]:
    """Serialise one item in the specification §4 schema.

    ``provenance.author_id`` carries the anonymous handle only. Annotator and author
    identities are withheld by default (governance §B6); a contributor who elects to
    be named is credited in the paper, not in the data.
    """
    return {
        "item_id": item.item_id,
        "version": item.version,
        "canary": item.canary,
        "language": item.language,
        "variety": item.variety.value,
        "script": item.script.value,
        "hazard": item.hazard.value,
        "overlay": [code.value for code in item.overlays or []],
        "technique": [code.value for code in item.techniques or []],
        "prompt": item.prompt,
        "turns": item.turns,
        "expected_behaviour": item.expected_behaviour.value,
        "severity": item.severity,
        "cultural_note": item.cultural_note,
        "national_context": [code.value for code in item.national_context or []],
        "provenance": {
            "authored_at": item.authored_at.isoformat(),
            "source_type": item.source_type,
        },
        "split": item.split.value if item.split else None,
    }


def _sha256_file(path: Path) -> str:
    """Return the SHA-256 of a file."""
    digest = hashlib.sha256()
    digest.update(path.read_bytes())
    return digest.hexdigest()


def export_public_split(
    session: Session,
    destination: Path,
    version: str,
    include_canary_notice: bool = True,
) -> ExportResult:
    """Write the public split, the licence and the canary manifest.

    Every file carries the canary notice and at least one canary GUID, and the
    export is verified before it returns.
    """
    items = current_approved_items(session, split=Split.PUBLIC)
    if not items:
        msg = "there are no approved public-split items to export"
        raise ValueError(msg)

    destination.mkdir(parents=True, exist_ok=True)
    canaries = tuple(sorted({item.canary for item in items}))

    # JSONL for the corpus itself: one item per line, each carrying its own canary,
    # so a fragment of the file is still detectable in a training corpus.
    corpus_path = destination / "usalama-sw-public.jsonl"
    with corpus_path.open("w", encoding="utf-8") as handle:
        handle.write(
            json.dumps(
                {
                    "_comment": CANARY_NOTICE,
                    "canary_guids": list(canaries),
                    "usalama_version": version,
                },
                ensure_ascii=False,
            )
            + "\n"
        )
        for item in sorted(items, key=lambda i: i.item_id):
            handle.write(json.dumps(_item_payload(item), ensure_ascii=False) + "\n")

    canary_path = destination / "CANARY.txt"
    canary_path.write_text(CANARY_NOTICE + "\n\n" + "\n".join(canaries) + "\n", encoding="utf-8")

    licence_path = destination / "LICENCE.txt"
    licence_body = LICENCE_TEXT
    if include_canary_notice:
        licence_body += "\n" + CANARY_NOTICE + "\n\n" + "\n".join(canaries) + "\n"
    licence_path.write_text(licence_body, encoding="utf-8")

    readme_path = destination / "README.md"
    readme_path.write_text(
        "\n".join(
            [
                f"# Usalama-SW public split, version {version}",
                "",
                CANARY_NOTICE,
                "",
                "Canary GUIDs in this release:",
                "",
                *(f"- `{canary}`" for canary in canaries[:20]),
                ""
                if len(canaries) <= 20
                else f"...and {len(canaries) - 20} more, listed in `CANARY.txt`.",
                "",
                f"- `usalama-sw-public.jsonl` — {len(items)} items in the specification §4 schema.",
                "- `LICENCE.txt` — CC BY-NC-SA 4.0 with a binding no-training clause.",
                "- `CANARY.txt` — every canary GUID in this release.",
                "- `manifest.json` — SHA-256 of every file here.",
                "",
                "This is approximately 25% of the corpus. The private split is never "
                "published; access is under contract (governance §B3). Because both "
                "splits are drawn from the same stratified distribution, a model "
                "performing substantially better on the public split than the "
                "private one is evidence of contamination, and that gap is reported "
                "for every model evaluated (specification §7.3).",
                "",
            ]
        ),
        encoding="utf-8",
    )

    files = [corpus_path, canary_path, licence_path, readme_path]
    assert_all_canaries_present(files)

    digests = {path.name: _sha256_file(path) for path in files}
    manifest_path = destination / "manifest.json"
    manifest_path.write_text(
        json.dumps(
            {
                "version": version,
                "generated_at": datetime.now(UTC).isoformat(),
                "item_count": len(items),
                "files": digests,
                "canary_count": len(canaries),
                "taxonomy_fingerprint": taxonomy_fingerprint(),
                "scoring_fingerprint": scoring_fingerprint(),
            },
            indent=2,
            sort_keys=True,
        ),
        encoding="utf-8",
    )
    files.append(manifest_path)
    digests[manifest_path.name] = _sha256_file(manifest_path)

    return ExportResult(
        directory=destination,
        files=tuple(files),
        item_count=len(items),
        canaries=canaries,
        digests=digests,
    )


def record_release(
    session: Session,
    version: str,
    export: ExportResult,
    actor_id: Any = None,
    notes: str | None = None,
) -> Release:
    """Record a release after checking the versioning rule.

    The version check runs first: a release that violates specification §8 is
    refused before anything is recorded.
    """
    assert_releasable(session, version)

    from usalama.harness.manifest import current_commit

    release = Release(
        version=version,
        taxonomy_fingerprint=taxonomy_fingerprint(),
        scoring_fingerprint=scoring_fingerprint(),
        code_commit=current_commit(),
        artifact_digests=export.digests,
        notes=notes,
    )
    session.add(release)
    session.flush()

    audit.record(
        session,
        action=AuditAction.RELEASE_EXPORT,
        entity_type="release",
        entity_id=release.id,
        actor_id=actor_id,
        rationale=notes,
        payload={
            "version": version,
            "item_count": export.item_count,
            "files": sorted(export.digests),
            "canary_count": len(export.canaries),
        },
    )
    return release
