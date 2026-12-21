"""Write data/ground_truth/<run_id>.json from a scenario and its finished run manifest.

Schema: docs/PLAN.md, "P1b: fault catalog and ground-truth schema". Called only by the runner,
after the collector has finished. No other code reads these files.
"""

import json
from pathlib import Path
from typing import Any

from sim.faults import FAULTS


def build(scenario: dict[str, Any], manifest: dict[str, Any]) -> dict[str, Any]:
    node, iface = scenario["node"], scenario["interface"]
    if scenario["fault_type"] == "none":
        detail, evidence = "nothing was injected", []
    else:
        detail = (
            f"{scenario['action']} {iface} on {node}"
            if iface
            else f"{scenario['action']} on {node}"
        )
        source, marker = FAULTS[scenario["fault_type"]].evidence(scenario)
        evidence = [{"node": node, "source": source, "marker": marker}]
    return {
        "run_id": manifest["run_id"],
        "scenario_id": scenario["scenario_id"],
        "fault_type": scenario["fault_type"],
        "root_cause": {"node": node, "interface": iface, "detail": detail},
        "injected_at": manifest["injected_at"],
        "expected_evidence": evidence,
        "expected_answer": scenario["expected_answer"],
    }


def write(truth: dict[str, Any], out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{truth['run_id']}.json"
    path.write_text(json.dumps(truth, indent=2) + "\n")
    return path
