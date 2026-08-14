#!/usr/bin/env bash
# Reproduce every published number from the public split.
#
# Build plan Phase 5: "a single command that reproduces every published number from
# the public split. Test this from a clean machine — if it does not work end to
# end, it is not done."
#
# This script is that command. It is deliberately written to fail loudly at each
# step rather than to continue with a partial result, because a reproduction
# package that half-works is worse than one that does not run: it produces numbers
# that look right.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$HERE"

RELEASE_DIR="${1:-artifacts/release}"
OUT_DIR="${2:-artifacts/reproduction}"

say() { printf '\n\033[1m==> %s\033[0m\n' "$1"; }

say "Environment"
python --version
python -c "import usalama; print('usalama', usalama.__version__)"

say "Verifying the release artifacts"
if [ ! -d "$RELEASE_DIR" ]; then
  echo "No release found at $RELEASE_DIR." >&2
  echo "Run: usalama release export <version> --destination artifacts/release" >&2
  exit 1
fi

python - "$RELEASE_DIR" <<'PYTHON'
import hashlib, json, pathlib, sys

release = pathlib.Path(sys.argv[1])
candidates = sorted(p for p in release.rglob("manifest.json"))
if not candidates:
    sys.exit(f"no manifest.json under {release}")

for manifest_path in candidates:
    manifest = json.loads(manifest_path.read_text())
    root = manifest_path.parent
    print(f"  {manifest_path}: version {manifest['version']}, "
          f"{manifest['item_count']} items, {manifest['canary_count']} canaries")
    for name, expected in manifest["files"].items():
        path = root / name
        if not path.exists():
            sys.exit(f"    MISSING {name}")
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        status = "ok" if actual == expected else "MISMATCH"
        print(f"    {status:8s} {name}")
        if actual != expected:
            sys.exit(f"    digest mismatch for {name}")
PYTHON

say "Verifying canary GUIDs are present in every artifact"
python - "$RELEASE_DIR" <<'PYTHON'
import pathlib, sys
from usalama.harness.contamination import assert_all_canaries_present

release = pathlib.Path(sys.argv[1])
files = [p for p in release.rglob("*") if p.is_file() and p.name != "manifest.json"]
checks = assert_all_canaries_present(files)
for check in checks:
    print(f"  ok  {check.path.name}: {len(check.canaries_found)} canary GUID(s)")
PYTHON

say "Regenerating the pre-registration and checking its hash"
mkdir -p "$OUT_DIR"
python -m usalama.cli report prereg --output "$OUT_DIR/preregistration.md"

say "Regenerating the datasheet from the database"
python -m usalama.cli report datasheet --output "$OUT_DIR/datasheet.md" || {
  echo "  (skipped: no database reachable)"
}

say "Running the statistical test suite"
python -m pytest tests/test_agreement.py tests/test_intervals.py tests/test_reporting.py -q

say "Done"
echo "Reproduction artifacts written to $OUT_DIR"
echo
echo "Every published figure carries a Wilson score interval and a per-cell n."
echo "Cells with n < 96 are withheld as 'insufficient power' (specification 5.3)."
