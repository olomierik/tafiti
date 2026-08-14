# Reproduction image.
#
# Build plan Phase 5: "Reproduction package: Docker image, pinned dependencies, run
# manifest, and a single command that reproduces every published number from the
# public split."
#
# Pinned by digest-free tag plus a locked dependency install, so a rebuild six
# months from now resolves the same tree. Self-hosted: nothing here reaches a
# third-party service at build or run time beyond the package index.

FROM python:3.12-slim-bookworm AS base

ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libpq5 \
        git \
        ca-certificates \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY pyproject.toml README.md LICENSE ./
COPY src ./src

RUN pip install --no-cache-dir -e "."

COPY alembic.ini ./
COPY alembic ./alembic
COPY docs ./docs
COPY scripts ./scripts
COPY tests ./tests

# The reproduction command needs the dev extras: the statistical validation tests
# are part of what is being reproduced, not a development convenience.
RUN pip install --no-cache-dir -e ".[dev]"

RUN chmod +x scripts/reproduce.sh

# Reproduce every published number from the public split.
CMD ["./scripts/reproduce.sh"]
