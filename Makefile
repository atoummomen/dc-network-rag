LAB := dc-p0
CLAB := topology/generated/$(LAB).clab.yml

.PHONY: gen up down verify recovery test lint s01 s02 s03 s04 s05 s01r run-all

gen:
	uv run python topology/generate.py

up: data/secrets/db_password
	mkdir -p data/runs
	sudo containerlab deploy -t $(CLAB)

# DB password for db1 and api1, copied from .env (gitignored). Lab-only value.
data/secrets/db_password: .env
	mkdir -p data/secrets
	. ./.env && test -n "$$DB_PASSWORD" && umask 077 && printf '%s' "$$DB_PASSWORD" > $@

down:
	sudo containerlab destroy -t $(CLAB) --cleanup

verify:
	bash scripts/verify.sh

recovery:
	bash scripts/recovery.sh

test:
	uv run pytest -q

lint:
	uv run ruff check .
	uv run ruff format --check .
	uv run mypy

# Inject one scenario, collect the run, write its ground truth if valid. No sudo needed.
s01 s02 s03 s04 s05 s01r:
	uv run python -m sim.run sim/scenarios/$(shell echo $@ | tr sr SR).yaml

# Every scenario in order, then S06 derived from the S01 run.
run-all:
	uv run python -m sim.run_all
