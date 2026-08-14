# Reproduction image.
#
# Build plan Phase 5: "Reproduction package: Docker image, pinned dependencies,
# run manifest, and a single command that reproduces every published number from
# the public split. Test this from a clean machine — if it does not work end to
# end, it is not done."
#
# The clean machine is the CI runner: `.github/workflows/ci.yml` builds this image
# and runs the reproduction inside it on every pull request, so the claim is
# re-checked rather than asserted once.
#
# Self-hosted: nothing here reaches a third-party service at build or run time
# beyond the package index.

FROM python:3.12-slim-bookworm

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

# libpq5 for psycopg; git so the run manifest can record the code commit that
# produced it, which is part of what makes a run reproducible.
RUN apt-get update \
    && apt-get install -y --no-install-recommends libpq5 git ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src
COPY alembic.ini ./
COPY alembic ./alembic
COPY docs ./docs
COPY scripts ./scripts
COPY tests ./tests

# The dev extras are installed deliberately: the statistical validation tests are
# part of what is being reproduced, not a development convenience. Reproducing
# "every published number" includes re-checking Krippendorff's alpha against
# Krippendorff's own worked example.
RUN pip install --no-cache-dir -e ".[dev]" \
    && chmod +x scripts/reproduce.sh \
    && git config --global --add safe.directory /app

# Reproduce every published number from the public split. Mount a release at
# /app/artifacts/release, or pass a path as the first argument.
ENTRYPOINT ["./scripts/reproduce.sh"]
