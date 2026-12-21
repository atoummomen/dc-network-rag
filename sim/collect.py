"""Collect one run: state before, during and after a fault, the inet1 log slice, and recovery.

The collector never reads data/ground_truth. It injects through sim.inject.link_down.
"""

import json
import re
import subprocess
import time
from pathlib import Path
from typing import Any

from sim.inject import LAB, link_down, utc_now

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data" / "runs"
REQUESTS_LOG = RUNS / LAB / "inet1" / "requests.log"
ROUTERS = ["spine1", "spine2", "leaf1", "leaf2", "leaf3", "edge1"]
IFACE_NODES = ["leaf1", "spine1"]
SRC, DST = "web1", "10.10.20.11"  # api1
PING_LOG = "/tmp/p1b1-ping.log"
ESTABLISHED_ENDS = 16  # 8 eBGP sessions seen from both ends, as in scripts/verify.sh
CONVERGE_TIMEOUT_S = 60


def _exec(node: str, *cmd: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["docker", "exec", f"clab-{LAB}-{node}", *cmd],
        capture_output=True,
        text=True,
        check=False,
    )


def _rel(path: Path) -> str:
    """Repo-relative path for the manifest; the path as given when it lies outside the repo."""
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _vtysh(node: str, command: str) -> str:
    proc = _exec(node, "vtysh", "-c", command)
    return proc.stdout if proc.returncode == 0 else f"ERROR rc={proc.returncode}: {proc.stderr}"


def snapshot(run_dir: Path, tag: str) -> dict[str, str]:
    """Write BGP, BFD, interface and ping state for one moment; return {name: relative path}."""
    written: dict[str, str] = {}

    def save(name: str, text: str) -> None:
        (run_dir / name).write_text(text)
        written[name] = _rel(run_dir / name)

    for r in ROUTERS:
        save(f"{tag}_bgp_{r}.json", _vtysh(r, "show bgp ipv4 unicast summary json"))
        save(f"{tag}_bfd_{r}.json", _vtysh(r, "show bfd peers json"))
    for n in IFACE_NODES:
        save(f"{tag}_interfaces_{n}.txt", _exec(n, "ip", "-br", "link", "show").stdout)
    ping = _exec(SRC, "ping", "-c", "3", "-W", "2", DST)
    save(f"{tag}_ping_web1_api1.txt", ping.stdout + ping.stderr)
    return written


def established_ends() -> int:
    """Count Established BGP ends and up BFD sessions over all routers (same rule as verify.sh)."""
    total = 0
    for r in ROUTERS:
        try:
            peers = json.loads(_vtysh(r, "show bgp ipv4 unicast summary json")).get("peers", {})
            total += sum(1 for p in peers.values() if p.get("state") == "Established")
            bfd = json.loads(_vtysh(r, "show bfd peers json"))
            total += sum(1 for s in bfd if s.get("status") == "up")
        except (json.JSONDecodeError, AttributeError):
            continue
    return total


def wait_converged() -> tuple[bool, float]:
    """Poll until all 16 BGP ends and 16 BFD ends are up, or the timeout passes."""
    start = time.monotonic()
    while time.monotonic() - start < CONVERGE_TIMEOUT_S:
        if established_ends() == 2 * ESTABLISHED_ENDS:
            return True, round(time.monotonic() - start, 1)
        time.sleep(2)
    return False, round(time.monotonic() - start, 1)


# Same rule as scripts/recovery.sh (recovery = longest run of lost 100 ms probes), with the
# probe numbering fixed: recovery.sh counts from seq=1 and so reports one phantom lost probe.
def loss_summary(text: str) -> dict[str, int]:
    sent = int(re.search(r"(\d+) packets transmitted", text).group(1))  # type: ignore[union-attr]
    got = {int(s) for s in re.findall(r"seq=(\d+)", text)}
    # busybox ping numbers probes from seq=0, so the sent probes are 0 .. sent-1.
    missing = sorted(set(range(sent)) - got)
    longest = run = 0
    prev: int | None = None
    for m in missing:
        run = run + 1 if prev is not None and m == prev + 1 else 1
        longest = max(longest, run)
        prev = m
    return {
        "probes_sent": sent,
        "probes_lost": len(missing),
        "longest_loss_run": longest,
        "recovery_ms": longest * 100,
    }


def requests_slice(start: str, end: str) -> str:
    """Lines of the inet1 request log whose leading UTC timestamp is in [start, end]."""
    if not REQUESTS_LOG.exists():
        return ""
    keep = [ln for ln in REQUESTS_LOG.read_text().splitlines() if start <= ln.split(" ")[0] <= end]
    return "\n".join(keep) + ("\n" if keep else "")


def run(scenario: dict[str, Any], run_id: str, run_dir: Path) -> dict[str, Any]:
    """Run the fault and return the manifest. Writes manifest.json into run_dir."""
    run_dir.mkdir(parents=True, exist_ok=True)
    artifacts: dict[str, str] = {}
    started_at = utc_now()
    artifacts.update(snapshot(run_dir, "pre"))

    _exec(SRC, "rm", "-f", PING_LOG)
    subprocess.run(
        [
            "docker",
            "exec",
            "-d",
            f"clab-{LAB}-{SRC}",
            "sh",
            "-c",
            f"ping -i 0.1 -W 1 {DST} > {PING_LOG} 2>&1",
        ],
        check=True,
    )
    time.sleep(3)  # baseline before the fault, as in recovery.sh
    with link_down(scenario, run_dir) as injected_at:
        time.sleep(5)
        artifacts.update(snapshot(run_dir, "during"))
    restored_at = json.loads((run_dir / "injection.json").read_text())["restored_at"]
    artifacts["injection.json"] = _rel(run_dir / "injection.json")

    converged, converged_after = wait_converged()
    _exec(SRC, "pkill", "-INT", "ping")
    time.sleep(1)
    ping_log = _exec(SRC, "cat", PING_LOG).stdout
    (run_dir / "ping_during_fault.txt").write_text(ping_log)
    artifacts["ping_during_fault.txt"] = _rel(run_dir / "ping_during_fault.txt")
    artifacts.update(snapshot(run_dir, "post"))

    finished_at = utc_now()
    (run_dir / "inet1_requests.log").write_text(requests_slice(started_at, finished_at))
    artifacts["inet1_requests.log"] = _rel(run_dir / "inet1_requests.log")

    manifest: dict[str, Any] = {
        "run_id": run_id,
        "scenario_id": scenario["scenario_id"],
        "fault_type": scenario["fault_type"],
        "started_at": started_at,
        "injected_at": injected_at,
        "restored_at": restored_at,
        "finished_at": finished_at,
        "converged_after_restore": converged,
        "converged_after_s": converged_after,
        "recovery": loss_summary(ping_log),
        "artifacts": artifacts,
    }
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest
