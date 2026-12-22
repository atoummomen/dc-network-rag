"""Run every scenario of a set (dev or test). The dev set also derives S06 from its S01 run.

S06 is the S01 run with leaf1's evidence removed, so the right answer is to abstain.
Writes the run IDs of the set to data/sets/<set>.json. Usage: python -m sim.run_all dev|test
"""

import json
import re
import sys
from pathlib import Path
from typing import Any

import yaml

from sim import collect, ground_truth
from sim.inject import LabNotCleanError, load_scenario
from sim.run import execute, new_run_id

SCENARIOS = Path(__file__).with_name("scenarios")
HEALTHY = ("H01", "H01", "H01")
SETS = {
    "dev": ("S01", "S02", "S03", "S04", "S05", "S01R", *HEALTHY),
    "test": ("T01", "T02", "T03", *HEALTHY),
}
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


def main(argv: list[str]) -> int:
    """Exit 0 when every run is valid. A failed restore raises and stops here."""
    name = argv[1] if len(argv) == 2 else ""
    if name not in SETS:
        print(f"usage: python -m sim.run_all {'|'.join(SETS)}", file=sys.stderr)
        return 2
    try:
        done = [execute(load_scenario(SCENARIOS / f"{sid}.yaml")) for sid in SETS[name]]
    except LabNotCleanError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    if name == "dev" and done[0]["status"] == "ok":
        run_id = new_run_id("S06")
        done.append(derive_s06(collect.RUNS / done[0]["run_id"], run_id, collect.RUNS / run_id))
        print(f"{run_id}: status ok (derived from {done[0]['run_id']})")
    print("summary: " + ", ".join(f"{m['scenario_id']} {m['status']}" for m in done))
    sets = collect.ROOT / "data" / "sets"
    sets.mkdir(parents=True, exist_ok=True)
    (sets / f"{name}.json").write_text(json.dumps([m["run_id"] for m in done], indent=2) + "\n")
    return 0 if all(m["status"] == "ok" for m in done) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
