"""Write data/ground_truth/<run_id>.json from a scenario and its finished run manifest.

Schema: docs/PLAN.md, "P1b: fault catalog and ground-truth schema". Called only by the runner,
after the collector has finished. Nothing in sim/ or dcrag reads these files.
"""

import json
from pathlib import Path
from typing import Any

from sim.inject import IMPLEMENTED


def build(scenario: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    fault = scenario["fault_type"]
    if fault not in IMPLEMENTED:
        raise NotImplementedError(f"no ground-truth rule for {fault} in P1b-1")
    node, iface, action = scenario["node"], scenario["interface"], scenario["action"]
    return {
        "run_id": manifest["run_id"],
        "scenario_id": scenario["scenario_id"],
        "fault_type": fault,
        "root_cause": {"node": node, "interface": iface, "detail": f"{action} {iface} on {node}"},
        "injected_at": manifest["injected_at"],
        "expected_evidence": [{"node": node, "source": "interfaces", "marker": f"{iface} DOWN"}],
        "expected_answer": scenario["expected_answer"],
    }


def write(truth: dict[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{truth['run_id']}.json"
    path.write_text(json.dumps(truth, indent=2) + "\n")
    return path
