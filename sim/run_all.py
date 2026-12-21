"""Run every injectable scenario, then derive S06 from the S01 run.

S06 is the S01 run with leaf1's evidence removed, so the right answer is to abstain.
Usage: python -m sim.run_all
"""

import json
import re
from pathlib import Path
from typing import Any

import yaml

from sim import collect, ground_truth
from sim.inject import load_scenario
from sim.run import execute, new_run_id

SCENARIOS = Path(__file__).with_name("scenarios")
ORDER = ("S01", "S02", "S03", "S04", "S05", "S01R")
LEAF1_ADDRS = {"10.0.1.1", "10.0.2.1"}  # leaf1 as its spines see it
# Measured on leaf1, or naming it as the fault, although the file name does not say leaf1.
LEAF1_FILES = {"injection.json", "calibration.json", "probe_loss.json", "manifest.json"}
KEPT_FIELDS = ("started_at", "finished_at")


def redact(name: str, text: str) -> str:
    """Drop leaf1's entries from another device's BGP peers, BFD peers, config or log."""
    if name.endswith(".json"):
        data = json.loads(text)
        if isinstance(data, list):
            data = [p for p in data if p.get("peer") not in LEAF1_ADDRS]
        else:
            data["peers"] = {a: p for a, p in data["peers"].items() if a not in LEAF1_ADDRS}
        return json.dumps(data, indent=2) + "\n"
    about_leaf1 = re.compile(r"\bleaf1\b|\b(?:" + "|".join(map(re.escape, LEAF1_ADDRS)) + r")\b")
    return "".join(ln for ln in text.splitlines(keepends=True) if not about_leaf1.search(ln))


def derive_s06(source: Path, run_id: str, out: Path) -> dict[str, Any]:
    """Copy an S01 run directory without leaf1's evidence. Returns the new manifest."""
    scenario = yaml.safe_load((SCENARIOS / "S06.yaml").read_text())
    origin = json.loads((source / "manifest.json").read_text())
    out.mkdir(parents=True)
    for path in sorted(source.iterdir()):
        if "leaf1" in path.name or path.name in LEAF1_FILES:
            continue
        (out / path.name).write_text(redact(path.name, path.read_text()))
    manifest = {
        "run_id": run_id,
        "scenario_id": scenario["scenario_id"],
        "fault_type": scenario["fault_type"],
        "status": "ok",
        "derived_from": origin["run_id"],
        **{k: origin[k] for k in KEPT_FIELDS},
        "artifacts": {p.name: collect._rel(p) for p in sorted(out.iterdir())},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    truth = {
        "run_id": run_id,
        "scenario_id": scenario["scenario_id"],
        "fault_type": scenario["fault_type"],
        "root_cause": {"node": None, "interface": None, "detail": "leaf1 evidence is missing"},
        "injected_at": origin["injected_at"],
        "expected_evidence": [],
        "expected_answer": scenario["expected_answer"],
    }
    ground_truth.write(truth, collect.TRUTH)
    return manifest


def main() -> int:
    """Exit 0 when every scenario finished, valid or not. A failed restore raises and stops here."""
    done = {sid: execute(load_scenario(SCENARIOS / f"{sid}.yaml")) for sid in ORDER}
    if done["S01"]["status"] != "ok":
        print("S06: not derived, because the S01 run is not valid")
        return 1
    run_id = new_run_id("S06")
    done["S06"] = derive_s06(collect.RUNS / done["S01"]["run_id"], run_id, collect.RUNS / run_id)
    print(f"{run_id}: status ok (derived from {done['S01']['run_id']})")
    print("summary: " + ", ".join(f"{sid} {m['status']}" for sid, m in done.items()))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
