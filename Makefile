.PHONY: install db-up db-down migrate seed test lint check format ui ui-build repro clean

PY := .venv/bin/python
VENV := .venv
TEST_DB_URL ?= postgresql+psycopg://usalama:usalama@localhost:5432/usalama_test

install:
	uv venv --python 3.12 $(VENV)
	uv pip install --python $(PY) -e ".[dev]"

db-up:
	service postgresql start || pg_ctlcluster 16 main start
	@until pg_isready -q; do sleep 1; done
	-su postgres -c "psql -X -q -c \"CREATE ROLE usalama LOGIN PASSWORD 'usalama' SUPERUSER;\"" 2>/dev/null
	-su postgres -c "createdb -O usalama usalama" 2>/dev/null
	-su postgres -c "createdb -O usalama usalama_test" 2>/dev/null
	@echo "PostgreSQL 16 ready: usalama, usalama_test"

db-down:
	service postgresql stop || pg_ctlcluster 16 main stop

migrate:
	$(PY) -m alembic upgrade head

seed:
	$(PY) scripts/seed.py $(SEED_ARGS)

test:
	USALAMA_TEST_DATABASE_URL=$(TEST_DB_URL) $(PY) -m pytest

lint:
	$(PY) -m ruff check src tests scripts
	$(PY) -m ruff format --check src tests scripts
	$(PY) -m mypy

format:
	$(PY) -m ruff check --fix src tests scripts
	$(PY) -m ruff format src tests scripts

check: lint test

ui:
	cd ui && npm install && npm run dev

ui-build:
	cd ui && npm install && npm run build

repro:
	./scripts/reproduce.sh

clean:
	rm -rf .pytest_cache .mypy_cache .ruff_cache artifacts ui/dist
	find . -name __pycache__ -type d -prune -exec rm -rf {} +
