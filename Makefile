LAB := dc-p0
CLAB := topology/generated/$(LAB).clab.yml

.PHONY: gen up down verify recovery test lint

gen:
	uv run python topology/generate.py

up:
	mkdir -p data/runs
	sudo containerlab deploy -t $(CLAB)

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
