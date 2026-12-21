"""Collect one run: state before, during and after a fault, probe loss per path, and the inet1 log.

The collector never reads data/ground_truth. It injects through sim.inject.inject_fault. For S01
it injects only after the probe flows are shown to cross the uplink under test with the link UP.
"""

import json
import time
from pathlib import Path
from typing import Any

from sim import probe
from sim.faults import BFD_RANGE_MS, LAB, bfd_in_range, docker, lab_problems, must
from sim.inject import RestoreError, inject_fault, interruptible, utc_now

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data" / "runs"
TRUTH = ROOT / "data" / "ground_truth"  # written by the runner only
REQUESTS_LOG = RUNS / LAB / "inet1" / "requests.log"
ROUTERS = ["spine1", "spine2", "leaf1", "leaf2", "leaf3", "edge1"]
NFT_NODES = ["db1", "edge1"]
HOSTS = ["web1", "api1", "db1", "inet1"]
ESTABLISHED_ENDS = 16  # 8 eBGP sessions seen from both ends, as in scripts/verify.sh
CONVERGE_TIMEOUT_S = 60
BASELINE_S, HOLD_S = 3.0, 5.0
MIN_BASELINE_EXTRA = 20  # eth1 TX packets during the pre-fault window, with the link UP


def _rel(path: Path) -> str:
    """Repo-relative path for the manifest; the path as given when it lies outside the repo."""
    try:
        return str(path.relative_to(ROOT))
    except ValueError:
        return str(path)


def _vtysh(node: str, command: str) -> str:
    proc = docker(node, "vtysh", "-c", command)
    return proc.stdout if proc.returncode == 0 else f"ERROR rc={proc.returncode}: {proc.stderr}"


def snapshot(run_dir: Path, tag: str) -> dict[str, str]:
    """Write the state of every device for one moment; return {name: path}.

    The same files for every scenario, so which files exist says nothing about the fault. A
    command that fails ends the run: its empty output would read as a change.
    """
    written: dict[str, str] = {}

    def save(name: str, text: str) -> None:
        (run_dir / name).write_text(text)
        written[name] = _rel(run_dir / name)

    for n in [*ROUTERS, *HOSTS]:
        save(f"{tag}_clock_{n}.txt", must(n, "date", "-u", "+%Y-%m-%dT%H:%M:%SZ"))
    for r in ROUTERS:
        save(f"{tag}_bgp_{r}.json", must(r, "vtysh", "-c", "show bgp ipv4 unicast summary json"))
        save(f"{tag}_bfd_{r}.json", must(r, "vtysh", "-c", "show bfd peers json"))
        save(f"{tag}_config_{r}.txt", must(r, "vtysh", "-c", "show running-config"))
        save(f"{tag}_interfaces_{r}.txt", must(r, "ip", "link", "show"))
    for n in NFT_NODES:
        save(f"{tag}_nft_{n}.txt", must(n, "nft", "list", "ruleset"))
    ping = docker("web1", "ping", "-c", "3", "-W", "2", probe.DST)
    save(f"{tag}_ping_web1_api1.txt", ping.stdout + ping.stderr)
    return written


def established_ends() -> int:
    """Established BGP ends plus up BFD ends over all routers (the rule verify.sh uses)."""
    total = 0
    for r in ROUTERS:
        try:
            peers = json.loads(_vtysh(r, "show bgp ipv4 unicast summary json")).get("peers", {})
            total += sum(1 for p in peers.values() if p.get("state") == "Established")
            total += sum(
                1 for s in json.loads(_vtysh(r, "show bfd peers json")) if s.get("status") == "up"
            )
        except (json.JSONDecodeError, AttributeError):
            continue
    return total


def wait_converged() -> tuple[bool, float]:
    start = time.monotonic()
    while time.monotonic() - start < CONVERGE_TIMEOUT_S:
        if established_ends() == 2 * ESTABLISHED_ENDS:
            return True, round(time.monotonic() - start, 1)
        time.sleep(2)
    return False, round(time.monotonic() - start, 1)


def requests_slice(start: str, end: str) -> str:
    """Lines of the inet1 request log whose leading UTC timestamp is in [start, end]."""
    return _slice(REQUESTS_LOG, start, end)


def frr_slice(router: str, start: str, end: str) -> str:
    """The same for a router's FRR log, whose lines start with `2026/12/21 20:58:55` (UTC)."""

    def frr(stamp: str) -> str:
        return stamp.replace("-", "/").replace("T", " ").rstrip("Z")

    return _slice(RUNS / LAB / router / "frr.log", frr(start), frr(end))


def _slice(log: Path, start: str, end: str) -> str:
    if not log.exists():
        return ""
    lines = log.read_text().splitlines()
    return "".join(f"{ln}\n" for ln in lines if start <= ln[: len(start)] <= end)


def _write_manifest(run_dir: Path, manifest: dict[str, Any]) -> dict[str, Any]:
    (run_dir / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    return manifest


def invalid_reasons(record: dict[str, Any], scenario_id: str, converged: bool) -> list[str]:
    """Why a finished run cannot be used. Empty means valid. A failed restore raises before this."""
    reasons = []
    if not record["applied"]:
        reasons.append("fault not applied: the read-back does not show it")
    if not record["symptom_observed"]:
        reasons.append(f"symptom not observed: {record['symptom']}")
    elif scenario_id == "S01R" and not bfd_in_range(record["bfd_down_ms"]):
        reasons.append(f"BFD detection {record['bfd_down_ms']} ms is outside {BFD_RANGE_MS} ms")
    for when in ("before", "after"):
        seen = record.get(f"healthy_{when}")
        if seen and not seen["ok"]:
            reasons.append(f"not healthy {when} the fault: {seen['line']}")
    if not converged:
        reasons.append(f"fabric did not converge within {CONVERGE_TIMEOUT_S} s of the restore")
    return reasons


def start_probes(run_dir: Path, manifest: dict[str, Any]) -> dict[int, str]:
    """Measure which uplink each flow uses, start the flows, and set path_exercised."""
    calibration = probe.calibrate()
    paths = {sport: c["path"] for sport, c in calibration.items()}
    (run_dir / "calibration.json").write_text(
        json.dumps({str(s): c for s, c in calibration.items()}, indent=2) + "\n"
    )
    manifest["artifacts"]["calibration.json"] = _rel(run_dir / "calibration.json")
    probe.start_receiver()
    for sport in probe.FLOW_PORTS:
        probe.start_flow(sport)
    before = probe.tx_all()
    time.sleep(BASELINE_S)
    baseline_eth1 = probe.tx_packets("eth1") - before["eth1"]
    manifest["calibration"] = {str(s): path for s, path in paths.items()}
    manifest["path_exercised"] = "eth1" in paths.values() and baseline_eth1 >= MIN_BASELINE_EXTRA
    manifest["baseline_tx_eth1_packets"] = baseline_eth1
    return paths


def stop_probes() -> tuple[dict[int, int], list[tuple[int, int]]]:
    """Stop the flows and the receiver; return what was sent and what arrived."""
    sent = {sport: probe.sent_count(sport) for sport in probe.FLOW_PORTS}
    for sport in probe.FLOW_PORTS:
        probe.stop_flow(sport)
    time.sleep(1)
    received = probe.read_receiver()
    probe.stop_receiver()
    return sent, received


def run(scenario: dict[str, Any], run_id: str, run_dir: Path) -> dict[str, Any]:
    """Run the fault and return the manifest: status "ok", "invalid_fault" or "invalid_path".

    A run that ends with an exception also leaves a manifest: "aborted", or "invalid_fault"
    when the restore failed.
    """
    run_dir.mkdir(parents=True, exist_ok=True)
    manifest: dict[str, Any] = {
        "run_id": run_id,
        "scenario_id": scenario["scenario_id"],
        "fault_type": scenario["fault_type"],
        "started_at": utc_now(),
        "artifacts": {},
    }
    with interruptible():
        try:
            _collect(scenario, run_dir, manifest)
        except BaseException as err:
            manifest.update(
                status="invalid_fault" if isinstance(err, RestoreError) else "aborted",
                invalid_reasons=[f"{type(err).__name__}: {err}"],
                finished_at=utc_now(),
            )
            _write_manifest(run_dir, manifest)
            raise
    return _write_manifest(run_dir, manifest)


def _collect(scenario: dict[str, Any], run_dir: Path, manifest: dict[str, Any]) -> None:
    """The steps of run(). Fills in the manifest."""
    problems = lab_problems()
    if not wait_converged()[0]:
        problems.append("not every BGP and BFD session is up")
    if problems:
        raise RuntimeError("the lab is not clean, restore it first: " + "; ".join(problems))
    artifacts = manifest["artifacts"]
    artifacts.update(snapshot(run_dir, "pre"))

    # S01 also measures recovery, so its probes must cross the uplink before the fault.
    probing = scenario["scenario_id"] == "S01"
    probes_running = probing
    try:
        if probing:
            paths = start_probes(run_dir, manifest)
            if not manifest["path_exercised"]:
                manifest.update(status="invalid_path", finished_at=utc_now(), recovery=None)
                return
        with inject_fault(scenario, run_dir) as record:
            time.sleep(HOLD_S)
            if scenario["fault_type"] == "none":
                ends, seen = established_ends(), lab_problems()
                record["symptom_observed"] = ends == 2 * ESTABLISHED_ENDS and not seen
                record["symptom"] = "; ".join(
                    [f"healthy: {ends} of {2 * ESTABLISHED_ENDS} session ends up", *seen]
                )
            artifacts.update(snapshot(run_dir, "during"))
        for path in [*run_dir.glob("injection.json"), *sorted(run_dir.glob("readback_*"))]:
            artifacts[path.name] = _rel(path)
        time.sleep(BASELINE_S)
        converged, converged_after = wait_converged()

        if probing:
            probes_running = False
            analysis = probe.analyze(*stop_probes(), paths)
            (run_dir / "probe_loss.json").write_text(json.dumps(analysis, indent=2) + "\n")
            artifacts["probe_loss.json"] = _rel(run_dir / "probe_loss.json")
            manifest["flows"] = analysis["flows"]
            manifest["per_path"] = analysis["per_path"]
            manifest["recovery"] = {"path": "eth1", "recovery_ms": analysis["recovery_ms"]}

    finally:
        if probes_running:
            stop_probes()

    artifacts.update(snapshot(run_dir, "post"))
    finished_at = utc_now()
    (run_dir / "inet1_requests.log").write_text(requests_slice(manifest["started_at"], finished_at))
    artifacts["inet1_requests.log"] = _rel(run_dir / "inet1_requests.log")
    for r in ROUTERS:
        (run_dir / f"frr_{r}.log").write_text(frr_slice(r, manifest["started_at"], finished_at))
        artifacts[f"frr_{r}.log"] = _rel(run_dir / f"frr_{r}.log")

    reasons = invalid_reasons(record, scenario["scenario_id"], converged)
    reasons += [f"not clean after the run: {p}" for p in lab_problems()]
    manifest.update(
        status="invalid_fault" if reasons else "ok",
        invalid_reasons=reasons,
        symptom=record["symptom"],
        bfd_down_ms=record.get("bfd_down_ms"),
        healthy={k: record[k]["line"] for k in ("healthy_before", "healthy_after") if k in record},
        injected_at=record["injected_at"],
        restored_at=record["restored_at"],
        finished_at=finished_at,
        converged_after_restore=converged,
        converged_after_s=converged_after,
    )
