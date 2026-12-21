"""Runner: validate a scenario, run the collector, then write the ground truth.

Usage: python -m sim.run sim/scenarios/S01.yaml
"""

import signal
import sys
from datetime import UTC, datetime
from pathlib import Path

from sim import collect, ground_truth
from sim.inject import ScenarioError, load_scenario


class Interrupted(SystemExit):
    """Raised on SIGTERM so the injector's finally block still restores the link."""


def _on_term(signum: int, frame: object) -> None:
    raise Interrupted(128 + signum)


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: python -m sim.run <scenario.yaml>", file=sys.stderr)
        return 2
    try:
        scenario = load_scenario(Path(argv[1]))
    except (ScenarioError, OSError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2
    signal.signal(signal.SIGTERM, _on_term)
    run_id = f"{datetime.now(UTC):%Y%m%dT%H%M%SZ}-{scenario['scenario_id']}"
    run_dir = collect.ROOT / "data" / "runs" / run_id
    manifest = collect.run(scenario, run_id, run_dir)
    if manifest["status"] != "ok":
        print(
            f"run {run_id}: INVALID ({manifest['status']}): no probe flow crossed the uplink under test",
            file=sys.stderr,
        )
        print(f"manifest {run_dir / 'manifest.json'}", file=sys.stderr)
        return 1
    path = ground_truth.write(
        ground_truth.build(scenario, manifest), collect.ROOT / "data" / "ground_truth"
    )
    print(f"run {run_id}: manifest {run_dir / 'manifest.json'}")
    print(f"ground truth {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
