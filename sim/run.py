"""Runner: validate a scenario, run the collector, then write the ground truth of a valid run.

Usage: python -m sim.run sim/scenarios/S01.yaml
"""

import signal
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sim import collect, ground_truth
from sim.inject import ScenarioError, load_scenario


class Interrupted(SystemExit):
    """Raised on SIGTERM so the injector's finally block still restores the lab."""


def _on_term(signum: int, frame: object) -> None:
    raise Interrupted(128 + signum)


def new_run_id(scenario_id: str) -> str:
    return f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{scenario_id}"


def execute(scenario: dict[str, Any]) -> dict[str, Any]:
    """Run one scenario and return its manifest. Only status ok gets a ground-truth file."""
    signal.signal(signal.SIGTERM, _on_term)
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
    return 0 if execute(scenario)["status"] == "ok" else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
