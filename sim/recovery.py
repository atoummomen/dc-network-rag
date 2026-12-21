"""P0 recovery check: the same measurement as the P1b collector, for scripts/recovery.sh.

Takes leaf1 eth1 down (the spine1 uplink) for the S01 window while UDP probe flows run from web1
to api1. Exit 0 only if the probes crossed eth1 and the eth1 flows recovered within the target.
"""

import sys
from pathlib import Path

from sim import collect
from sim.inject import load_scenario, utc_now

TARGET_MS = 2000
SCENARIO = Path(__file__).with_name("scenarios") / "S01.yaml"


def main() -> int:
    run_id = f"recovery-{utc_now().replace(':', '')}"
    manifest = collect.run(load_scenario(SCENARIO), run_id, collect.RUNS / run_id)
    print(f"manifest: {collect.RUNS / run_id / 'manifest.json'}")
    if manifest["status"] != "ok":
        print(f"path_exercised: {manifest['path_exercised']} {manifest.get('invalid_reasons', '')}")
        print(f"RECOVERY FAILED: {manifest['status']} run, recovery not accepted")
        return 1
    recovery_ms = manifest["recovery"]["recovery_ms"]
    print(f"path_exercised: true; eth1 flows: {manifest['per_path']['eth1']}")
    print(f"measured recovery: {recovery_ms} ms (target <= {TARGET_MS} ms)")
    ok = recovery_ms is not None and recovery_ms <= TARGET_MS
    print("RECOVERY OK" if ok else "RECOVERY FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
