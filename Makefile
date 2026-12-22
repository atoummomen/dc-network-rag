LAB := dc-p0
CLAB := topology/generated/$(LAB).clab.yml
QDRANT := qdrant/qdrant:v1.21.0@sha256:2cbc4543e574deb7df55e41eea0acfe577765ed5c3eebd850e9b6000466aeb23

.PHONY: gen up down verify recovery test lint s01 s02 s03 s04 s05 s01r run-all run-test qdrant ingest index eval freeze eval-dev eval-test replay ask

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

# The dev set: S01 to S05, S01R, three healthy runs, and S06 derived from S01.
run-all:
	uv run python -m sim.run_all dev

# The held-out test set: T01 to T03 and three healthy runs.
run-test:
	uv run python -m sim.run_all test

# Vector store on localhost only. Started once, then reused; its data is in a named volume.
qdrant:
	docker start dcrag-qdrant >/dev/null 2>&1 || docker run -d --name dcrag-qdrant \
		-p 127.0.0.1:6333:6333 -v dcrag-qdrant:/qdrant/storage $(QDRANT)
	curl -sf --retry 20 --retry-delay 1 --retry-all-errors http://127.0.0.1:6333/readyz

ingest:
	uv run python -m dcrag.ingest

index: qdrant
	uv run python -m dcrag.dense

eval: qdrant
	uv run python -m evaluation.run

# Freeze the evidence of the latest dev and test sets into data/eval/corpus.
freeze:
	uv run python -m evaluation.freeze

# Compare the candidate models on the dev set, or score the selected one on the test set.
eval-dev eval-test:
	uv run python -m evaluation.diagnose $(@:eval-%=%)

# Rebuild the tables of the P4 system and the current code from the committed evidence and responses. No key, lab or network.
replay:
	uv run python -m evaluation.diagnose replay

# make ask INCIDENT=<id> Q="What is the root cause?"
ask:
	@uv run python -m dcrag.ask "$(INCIDENT)" "$(Q)"
