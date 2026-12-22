"""Probe-path validity and loss accounting, against a fake lab (no docker, no sleeps).

The fake models: leaf1 uplinks with TX counters, UDP flows that the kernel hashes onto one uplink
each, link down with a reroute after a number of lost probes, and the api1 receiver log.
"""

import json
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from sim import collect, probe
from sim.inject import load_scenario

ROOT = Path(__file__).resolve().parents[1]
S01 = ROOT / "sim" / "scenarios" / "S01.yaml"
PATHS = {
    41001: "eth1",
    41002: "eth2",
    41003: "eth1",
    41004: "eth2",
    41005: "eth1",
    41006: "eth2",
    41007: "eth1",
    41008: "eth2",
}


class FakeLab:
    """One probe tick is 0.1 s. Each tick: background traffic on both uplinks, one probe per flow."""

    def __init__(self, paths: dict[int, str], reroute_ticks: int) -> None:
        self.clock = 0.0
        self.links = {"eth1": True, "eth2": True}
        self.down_since: dict[str, float] = {}
        self.tx = {"eth1": 0, "eth2": 0}
        self.paths = paths
        self.reroute_ticks = reroute_ticks
        self.flows: dict[int, dict[str, Any]] = {}
        self.rx_ready_at = float("inf")  # a detached receiver needs a moment to bind
        self.flip_after_first_start = False
        self.started: set[int] = set()
        self.received: list[tuple[int, int]] = []
        self.calls: list[str] = []

    def tick(self) -> None:
        self.clock = round(self.clock + 0.1, 6)
        for u in self.tx:
            if self.links[u]:
                self.tx[u] += 1
        for sport, flow in self.flows.items():
            if not flow["active"]:
                continue
            seq = flow["count"]
            flow["count"] += 1
            path = flow["path"]
            if not self.links[path]:
                if self.clock - self.down_since[path] <= self.reroute_ticks * 0.1 + 1e-9:
                    continue  # lost until the kernel reroutes this flow
                path = "eth2" if path == "eth1" else "eth1"
                flow["path"] = path
            self.tx[path] += 1
            if self.clock >= self.rx_ready_at:
                self.received.append((sport, seq))

    def sleep(self, seconds: float) -> None:
        for _ in range(max(1, round(seconds / 0.1))):
            self.tick()

    def run(self, args: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        assert args[:2] == ["docker", "exec"], args
        idx = next(i for i, a in enumerate(args) if a.startswith("clab-dc-p0-"))
        flags = args[2:idx]
        env = {
            flags[i + 1].split("=")[0]: flags[i + 1].split("=", 1)[1]
            for i, f in enumerate(flags)
            if f == "-e"
        }
        node = args[idx][len("clab-dc-p0-") :]
        cmd = args[idx + 1 :]
        out = ""
        if cmd[0] == "vtysh":
            out = self.converged(node, cmd[2])
            if node == "leaf1" and "bfd" in cmd[2] and not self.links["eth1"]:
                out = json.dumps([{"peer": "10.0.1.0", "status": "down"}])
        elif cmd[:3] == ["ip", "-br", "link"]:
            out = "".join(f"{u} {'UP' if up else 'DOWN'} \n" for u, up in self.links.items())
        elif cmd[:4] == ["ip", "-s", "link", "show"]:
            u = cmd[4]
            out = (
                f"3: {u}: <BROADCAST,UP,LOWER_UP>\n    RX:  bytes packets errors\n"
                f"    0 0 0\n    TX:  bytes packets errors\n    0 {self.tx[u]} 0\n"
            )
        elif cmd[:3] == ["ip", "link", "set"]:
            iface, state = cmd[3], cmd[4]
            self.links[iface] = state == "up"
            if state == "down":
                self.down_since[iface] = self.clock
            self.calls.append(f"{node} ip link set {iface} {state}")
        elif cmd[0] == "ping":
            out = "3 packets transmitted, 3 packets received\n"
        elif cmd[0] == "python3":
            self.rx_ready_at = self.clock + 0.3
        elif cmd[0] == "cat":
            target = cmd[1]
            if target.endswith(".seq"):
                flow = self.flows[int(target.split("-")[-1].split(".")[0])]
                out = str(flow["count"] - 1)
            elif target == probe.RX_LOG:
                out = "".join(f"{self.clock:.6f} src={p} {p} {s}\n" for p, s in self.received)
        elif cmd[0] == "sh":
            script = cmd[2]
            if "mkfifo" in script:
                sport = int(env["SP"])
                path = self.paths[sport]
                if self.flip_after_first_start and sport in self.started:
                    path = "eth2" if path == "eth1" else "eth1"
                self.started.add(sport)
                self.flows[sport] = {"active": True, "count": 0, "path": path}
            elif "kill $(cat" in script:
                self.flows[int(env["SP"])]["active"] = False
            elif ": >" in script:
                self.received.clear()
            elif "pkill" in script:
                self.rx_ready_at = float("inf")
            elif "/proc/net/udp" in script:
                rc = 0 if self.clock >= self.rx_ready_at else 1
                return subprocess.CompletedProcess(args, rc, "", "")
        return subprocess.CompletedProcess(args, 0, out, "")

    @staticmethod
    def converged(node: str, command: str) -> str:
        n = 4 if node.startswith("spine") else 2
        if "bgp" in command:
            peers = {f"p{i}": {"state": "Established"} for i in range(n)}
            return json.dumps({"peers": peers})
        return json.dumps([{"status": "up"} for _ in range(n)])


@pytest.fixture
def lab(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Callable[..., FakeLab]:
    def make(paths: dict[int, str], reroute_ticks: int = 1) -> FakeLab:
        fake = FakeLab(paths, reroute_ticks)
        monkeypatch.setattr(subprocess, "run", fake.run)
        monkeypatch.setattr(time, "sleep", fake.sleep)
        monkeypatch.setattr(time, "monotonic", lambda: fake.clock)
        monkeypatch.setattr(collect, "lab_problems", list)  # tested in test_faults.py
        monkeypatch.setattr(collect, "REQUESTS_LOG", tmp_path / "requests.log")
        return fake

    return make


def test_analyze_reports_the_longest_gap_of_any_flow() -> None:
    sent = {41001: 10, 41002: 10}
    received = [(41001, s) for s in range(10) if s not in (3, 4)] + [
        (41002, s) for s in range(10) if s != 7
    ]
    out = probe.analyze(sent, received)
    assert out["flows"]["41001"] == {
        "sent": 10,
        "lost": 2,
        "longest_gap_probes": 2,
        "longest_gap_ms": 200,
    }
    assert out["flows"]["41002"]["lost"] == 1
    assert out["recovery_ms"] == 200


@pytest.mark.parametrize("sent", [{41001: 0, 41002: 0}, {41001: 40, 41002: 150}])
def test_a_flow_that_died_is_not_a_recovery_of_zero(sent: dict[int, int]) -> None:
    received = [(port, seq) for port, n in sent.items() for seq in range(n)]
    with pytest.raises(RuntimeError, match="41001"):
        probe.analyze(sent, received)


def test_probe_that_never_crosses_eth1_is_invalid_not_zero_recovery(
    lab: Callable[..., FakeLab], tmp_path: Path
) -> None:
    fake = lab({sport: "eth2" for sport in probe.FLOW_PORTS})
    run_dir = tmp_path / "run"
    manifest = collect.run(load_scenario(S01), "RUN-INVALID", run_dir)
    assert manifest["status"] == "invalid_path"
    assert manifest["path_exercised"] is False
    assert manifest["recovery"] is None
    assert not any("eth1 down" in c for c in fake.calls), fake.calls
    assert not (run_dir / "injection.json").exists()


def test_a_gap_counts_whatever_uplink_the_flow_was_expected_on(
    lab: Callable[..., FakeLab], tmp_path: Path
) -> None:
    # A new socket can hash onto another uplink than the last one with the same port, so no
    # label from an earlier socket may decide which gap is reported.
    fake = lab(PATHS, reroute_ticks=5)
    fake.flip_after_first_start = True
    manifest = collect.run(load_scenario(S01), "RUN-GAP", tmp_path / "run")
    assert manifest["status"] == "ok" and manifest["path_exercised"] is True
    assert "leaf1 ip link set eth1 up" in fake.calls
    assert sorted(f["longest_gap_ms"] for f in manifest["flows"].values()) == [0] * 4 + [500] * 4
    assert manifest["recovery"]["recovery_ms"] == 500
    assert "path" not in str(manifest["flows"])


def test_no_probe_is_lost_while_the_receiver_starts(
    lab: Callable[..., FakeLab], tmp_path: Path
) -> None:
    lab(PATHS, reroute_ticks=0)
    manifest = collect.run(load_scenario(S01), "RUN-START", tmp_path / "run")
    assert manifest["recovery"]["recovery_ms"] == 0
    assert all(f["lost"] == 0 for f in manifest["flows"].values())


def test_ok_manifest_has_the_expected_shape(lab: Callable[..., FakeLab], tmp_path: Path) -> None:
    lab(PATHS, reroute_ticks=1)
    run_dir = tmp_path / "run"
    manifest = collect.run(load_scenario(S01), "RUN-SHAPE", run_dir)
    assert json.loads((run_dir / "manifest.json").read_text()) == manifest
    assert {
        "run_id",
        "scenario_id",
        "fault_type",
        "status",
        "path_exercised",
        "started_at",
        "injected_at",
        "restored_at",
        "finished_at",
        "flows",
        "recovery",
        "artifacts",
    } <= set(manifest)
    assert {
        "probe_loss.json",
        "injection.json",
        "inet1_requests.log",
        "pre_interfaces_leaf1.txt",
        "during_interfaces_leaf1.txt",
    } <= set(manifest["artifacts"])
