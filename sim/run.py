"""Runner: validate a scenario, run the collector, then write the ground truth of a valid run.

Usage: python -m sim.run sim/scenarios/S01.yaml
"""

import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sim import collect, ground_truth
from sim.inject import LabNotCleanError, ScenarioError, load_scenario


def new_run_id(scenario_id: str) -> str:
    return f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{scenario_id}"


def execute(scenario: dict[str, Any]) -> dict[str, Any]:
    """Run one scenario and return its manifest. Only status ok gets a ground-truth file."""
    run_id = new_run_id(scenario["scenario_id"])
    manifest = collect.run(scenario, run_id, collect.RUNS / run_id)
    print(f"{run_id}: status {manifest['status']}")
    print(f"  symptom: {manifest.get('symptom', 'not measured')}")
    for reason in manifest.get("invalid_reasons", []):
        print(f"  reason: {reason}")
    if manifest["status"] == "ok":
        ground_truth.write(ground_truth.build(scenario, manifest), collect.TRUTH)
    return manifest


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python -m sim.run <scenario.yaml>", file=sys.stderr)
        return 2
    try:
        scenario = load_scenario(Path(argv[1]))
    except (ScenarioError, OSError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    try:
        return 0 if execute(scenario)["status"] == "ok" else 1
    except LabNotCleanError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
