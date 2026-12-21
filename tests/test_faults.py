"""Fault registry, validity gate and S06 derivation, against a stateful fake lab (no docker)."""

import json
import os
import signal
import subprocess
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
import yaml

from sim import collect, faults, run, run_all
from sim.inject import FAULT_TYPES, RestoreError, inject_fault, load_scenario

SCENARIOS = Path(__file__).resolve().parents[1] / "sim" / "scenarios"
BY_FAULT = {
    "link_failure": "S01R",
    "bgp_remote_as_mismatch": "S02",
    "mtu_mismatch": "S03",
    "firewall_drop": "S04",
    "nat_missing": "S05",
}
CHAIN_HEAD = (
    "table inet filter {\nchain input {\ntype filter hook input priority 0; policy accept;\n"
)
BASE_RULES = ["tcp dport 5432 ip saddr 10.10.20.11 accept", "tcp dport 5432 drop"]


class Lab:
    """Holds the state the faults change, and answers the commands they run."""

    def __init__(self) -> None:
        self.clock = 0.0
        self.link_up = True
        self.down_at = 0.0
        self.bfd_delay = 0.9
        self.asn = {"10.0.2.4": "65000", "10.0.1.0": "65000"}
        self.mtu = {"eth1": "9500", "eth2": "9500"}
        self.rules = [(i + 2, r) for i, r in enumerate(BASE_RULES)]
        self.nat = True
        self.nat_source = "192.0.2.1"
        self.symptoms = True  # False: the fault applies but nothing visible breaks
        self.broken_restore = False
        self.docker_missing = False
        self.db_stopped = False
        self.log: list[str] = []
        self.hook: Callable[[str], None] = lambda cmd: None  # runs after each command

    def state(self) -> tuple[Any, ...]:
        return (self.link_up, dict(self.asn), dict(self.mtu), list(self.rules), self.nat)

    def sleep(self, seconds: float) -> None:
        self.clock += seconds

    def run(self, args: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if self.docker_missing:
            raise FileNotFoundError("docker")
        cmd = " ".join(args)
        self.log.append(cmd)
        rc, out = self.answer(args, cmd)
        self.hook(cmd)
        return subprocess.CompletedProcess(args, rc, out, "")

    def answer(self, args: list[str], cmd: str) -> tuple[int, str]:
        down = self.symptoms
        if "container:clab-dc-p0-inet1" in cmd:  # echo_src
            src = "10.10.20.11" if down and not self.nat else self.nat_source
            return 0, f"echo-request source: {src}\n"
        if args[1] == "run":  # ping_df: 28 header bytes on top of the size
            ok = not (down and int(args[-1]) + 28 > int(self.mtu["eth1"]))
            return (0 if ok else 1), f"ping -M do -s {args[-1]}: {'OK' if ok else 'FAIL'}\n"
        if " up" in cmd and "ip link set" in cmd:
            self.link_up = self.link_up or not self.broken_restore
        elif "ip link set" in cmd and cmd.endswith(" down"):
            self.link_up, self.down_at = False, self.clock
        elif "ip link set" in cmd:
            self.mtu[args[-3]] = args[-1]
        elif "ip -br link show" in cmd:
            return 0, f"eth1@if1 {'UP' if self.link_up else 'DOWN'} \n"
        elif "ip link show" in cmd:
            names = [args[-1]] if args[-1] in self.mtu else ["eth1", "eth2", "eth3", "eth4"]
            flags = {n: "UP" if self.link_up or n != "eth1" else "BROADCAST" for n in names}
            return 0, "".join(
                f"3: {n}@if1: <{flags[n]}> mtu {self.mtu.get(n, '9500')} qdisc noqueue\n"
                for n in names
            )
        elif "remote-as" in cmd:
            self.asn[args[-1].split()[1]] = args[-1].split()[-1]
        elif "running-config" in cmd:
            node = args[2].removeprefix("clab-dc-p0-")
            peers = {n["ip"]: str(n["asn"]) for n in faults._routers()[node]["neighbors"]}
            peers |= {ip: asn for ip, asn in self.asn.items() if ip in peers}
            return 0, "".join(f" neighbor {ip} remote-as {asn}\n" for ip, asn in peers.items())
        elif "show bgp" in cmd:
            states = {
                n: {"state": "Idle" if down and a != "65000" else "Established"}
                for n, a in self.asn.items()
            }
            return 0, json.dumps({"peers": states})
        elif "show bfd" in cmd:
            gone = down and not self.link_up and self.clock - self.down_at >= self.bfd_delay
            status = "down" if gone else "up"
            return 0, json.dumps([{"peer": p, "status": status} for p in ("10.0.1.0", "10.0.2.2")])
        elif "nft insert" in cmd:
            self.rules.insert(0, (9, "tcp dport 5432 drop"))
        elif "nft delete" in cmd:
            self.rules = [r for r in self.rules if r[0] != int(args[-1])]
        elif "list chain" in cmd:
            tail = "".join(
                f"{r} # handle {h}\n" if " -a " in cmd else f"{r}\n" for h, r in self.rules
            )
            return 0, CHAIN_HEAD + tail + "}\n}\n"
        elif "flush chain" in cmd:
            self.nat = False
        elif "nft -f" in cmd:
            self.nat = True
        elif "list ruleset" in cmd:
            return 0, "chain postrouting {\n" + ("masquerade\n" if self.nat else "") + "}\n"
        elif " nc " in cmd:
            refused = self.db_stopped or (down and len(self.rules) > 2)
            return (1 if refused else 0), "nc result"
        return 0, ""


@pytest.fixture
def lab(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Lab:
    fake = Lab()
    monkeypatch.setattr(subprocess, "run", fake.run)
    monkeypatch.setattr(time, "sleep", fake.sleep)
    monkeypatch.setattr(time, "monotonic", lambda: fake.clock)
    monkeypatch.setattr(collect, "RUNS", tmp_path / "runs")
    monkeypatch.setattr(collect, "TRUTH", tmp_path / "truth")
    monkeypatch.setattr(collect, "wait_converged", lambda: (True, 1.0))
    return fake


def scenario(sid: str) -> dict[str, Any]:
    return load_scenario(SCENARIOS / f"{sid}.yaml")


def test_registry_covers_every_injectable_fault_type() -> None:
    assert set(faults.FAULTS) == FAULT_TYPES - {"insufficient_evidence", "none"} == set(BY_FAULT)


@pytest.mark.parametrize(
    ("fault_type", "sid"),
    [
        *BY_FAULT.items(),
        ("link_failure", "T01"),
        ("bgp_remote_as_mismatch", "T02"),
        ("mtu_mismatch", "T03"),
    ],
)
def test_registry_contract(lab: Lab, fault_type: str, sid: str) -> None:
    fault, s, clean = faults.FAULTS[fault_type], scenario(sid), lab.state()
    before = fault.read_back(s)
    assert not fault.active(before)
    fault.apply(s)
    assert fault.active(fault.read_back(s))
    assert fault.symptom(s, 0.0).observed
    fault.restore(s, before)
    assert fault.read_back(s) == before
    assert lab.state() == clean


@pytest.mark.parametrize("sid", BY_FAULT.values())
def test_restore_runs_when_the_body_fails(lab: Lab, tmp_path: Path, sid: str) -> None:
    clean = lab.state()
    with pytest.raises(ValueError, match="boom"), inject_fault(scenario(sid), tmp_path / "r"):
        assert lab.state() != clean
        raise ValueError("boom")
    assert lab.state() == clean


def test_restore_that_changes_nothing_raises(lab: Lab) -> None:
    # The restore command succeeds, but the read-back still shows the fault.
    lab.broken_restore = True
    with pytest.raises(RestoreError, match="RESTORE FAILED"):
        run.execute(scenario("S01R"))
    manifest = json.loads(next(collect.RUNS.glob("*/manifest.json")).read_text())
    assert manifest["status"] == "invalid_fault"
    assert not collect.TRUTH.exists()


INTERRUPTS = [signal.SIGINT, signal.SIGTERM, signal.SIGHUP]


@pytest.mark.parametrize("sig", INTERRUPTS)
@pytest.mark.parametrize("sid", BY_FAULT.values())
def test_a_signal_during_the_fault_still_restores(lab: Lab, sid: str, sig: signal.Signals) -> None:
    # collect.run is what sim.recovery calls, so the runner cannot be the one to handle signals.
    clean = lab.state()

    def kill_once(cmd: str) -> None:
        if lab.state() != clean:
            lab.hook = lambda _: None
            os.kill(os.getpid(), sig)

    lab.hook = kill_once
    with pytest.raises(SystemExit) as stop:
        collect.run(scenario(sid), "RUN", collect.RUNS / "RUN")
    assert stop.value.code == 128 + sig
    assert lab.state() == clean


@pytest.mark.parametrize("sig", INTERRUPTS)
def test_more_signals_during_the_restore_do_not_stop_it(lab: Lab, sig: signal.Signals) -> None:
    clean = lab.state()

    def kill(cmd: str) -> None:
        if lab.state() != clean:  # at every command until the lab is clean again
            os.kill(os.getpid(), sig)

    lab.hook = kill
    with pytest.raises(SystemExit):
        collect.run(scenario("S03"), "RUN", collect.RUNS / "RUN")
    assert lab.state() == clean


def test_signal_handlers_are_put_back(lab: Lab) -> None:
    before = [signal.getsignal(s) for s in INTERRUPTS]
    run.execute(scenario("S02"))
    assert [signal.getsignal(s) for s in INTERRUPTS] == before


def test_a_restore_error_of_any_kind_is_loud(lab: Lab) -> None:
    def no_docker(cmd: str) -> None:
        if "eth2 mtu 1400" in cmd:
            lab.docker_missing = True

    lab.hook = no_docker
    with pytest.raises(RestoreError, match="RESTORE FAILED"):
        run.execute(scenario("S03"))


def test_an_interrupted_run_leaves_a_manifest_and_no_label(lab: Lab) -> None:
    def kill(cmd: str) -> None:
        if "eth2 mtu 1400" in cmd:
            os.kill(os.getpid(), signal.SIGTERM)

    lab.hook = kill
    with pytest.raises(SystemExit):
        run.execute(scenario("S03"))
    manifest = json.loads(next(collect.RUNS.glob("*/manifest.json")).read_text())
    assert manifest["status"] == "aborted"
    assert not collect.TRUTH.exists()


@pytest.mark.parametrize("broken", [False, True])
def test_probe_flows_are_stopped_however_s01_ends(
    lab: Lab, monkeypatch: pytest.MonkeyPatch, broken: bool
) -> None:
    stopped = []

    def stop() -> tuple[dict[int, int], list[tuple[int, int]]]:
        stopped.append(1)
        return {}, []

    monkeypatch.setattr(collect, "stop_probes", stop)
    monkeypatch.setattr(
        collect,
        "start_probes",
        lambda run_dir, manifest: manifest.update(path_exercised=True) or {},
    )
    lab.broken_restore = broken
    if not broken:
        lab.hook = lambda cmd: os.kill(os.getpid(), signal.SIGINT) if "eth1 down" in cmd else None
    with pytest.raises((RestoreError, SystemExit)):
        run.execute(scenario("S01"))
    assert stopped == [1]


def test_mtu_restore_tries_every_interface(lab: Lab) -> None:
    answer = lab.answer

    def eth1_refuses(args: list[str], cmd: str) -> tuple[int, str]:
        return (1, "") if "eth1 mtu 9500" in cmd else answer(args, cmd)

    lab.answer = eth1_refuses  # type: ignore[method-assign]
    with pytest.raises(RestoreError, match="eth1"):
        run.execute(scenario("S03"))
    assert lab.mtu["eth2"] == "9500"


LEFTOVERS: dict[str, Callable[[Lab], None]] = {
    "mtu on both": lambda lab: lab.mtu.update(eth1="1400", eth2="1400"),
    "mtu on one": lambda lab: lab.mtu.update(eth1="1400"),
    "drop rule": lambda lab: lab.rules.insert(0, (9, "tcp dport 5432 drop")),
    "no nat": lambda lab: setattr(lab, "nat", False),
    "wrong asn": lambda lab: lab.asn.update({"10.0.2.4": "65009"}),
    "link down": lambda lab: setattr(lab, "link_up", False),
}


@pytest.mark.parametrize("left", LEFTOVERS)
@pytest.mark.parametrize("sid", ["H01", "S02", "S03", "S04"])
def test_a_leftover_fault_stops_every_run(
    lab: Lab, monkeypatch: pytest.MonkeyPatch, left: str, sid: str
) -> None:
    monkeypatch.setattr(collect, "established_ends", lambda: 32)
    LEFTOVERS[left](lab)
    dirty = lab.state()
    with pytest.raises(RuntimeError, match="lab is not clean"):
        run.execute(scenario(sid))
    assert lab.state() == dirty  # nothing was injected or "restored"
    assert not collect.TRUTH.exists()


def test_a_fault_that_appears_during_a_healthy_run_is_seen(
    lab: Lab, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(collect, "established_ends", lambda: 32)

    def break_nat(cmd: str) -> None:
        lab.nat = lab.clock < collect.HOLD_S

    lab.hook = break_nat
    manifest = run.execute(scenario("H01"))
    assert manifest["status"] == "invalid_fault" and "masquerade" in str(manifest)


def test_firewall_run_needs_a_database_that_answers_first(lab: Lab) -> None:
    lab.db_stopped = True
    manifest = run.execute(scenario("S04"))
    assert manifest["status"] == "invalid_fault"
    assert "not healthy before the fault" in manifest["invalid_reasons"][0]


@pytest.mark.parametrize("command", ["nft list ruleset", "show bfd", "date -u", "ip link show"])
def test_a_failed_snapshot_command_ends_the_run(lab: Lab, command: str) -> None:
    answer = lab.answer

    def fails_during(args: list[str], cmd: str) -> tuple[int, str]:
        broken = (
            command in cmd and lab.clock >= collect.HOLD_S and not cmd.endswith(("eth1", "eth2"))
        )
        return (1, "") if broken else answer(args, cmd)

    lab.answer = fails_during  # type: ignore[method-assign]
    clean = lab.state()
    with pytest.raises(RuntimeError):
        run.execute(scenario("S04"))
    assert lab.state() == clean
    assert not collect.TRUTH.exists()


def test_already_active_fault_is_not_injected(lab: Lab, tmp_path: Path) -> None:
    lab.nat = False
    with (
        pytest.raises(RuntimeError, match="already active"),
        inject_fault(scenario("S05"), tmp_path / "r"),
    ):
        pass
    assert not any("flush chain" in c for c in lab.log)


@pytest.mark.parametrize("sid", BY_FAULT.values())
def test_valid_fault_writes_ground_truth(lab: Lab, sid: str) -> None:
    manifest = run.execute(scenario(sid))
    assert manifest["status"] == "ok", manifest["invalid_reasons"]
    truth = json.loads((collect.TRUTH / f"{manifest['run_id']}.json").read_text())
    assert truth["fault_type"] == scenario(sid)["fault_type"]
    assert truth["root_cause"]["node"] == scenario(sid)["node"]


@pytest.mark.parametrize("sid", BY_FAULT.values())
def test_invalid_fault_writes_no_ground_truth(lab: Lab, sid: str) -> None:
    lab.symptoms = False
    manifest = run.execute(scenario(sid))
    assert manifest["status"] == "invalid_fault"
    assert "symptom not observed" in manifest["invalid_reasons"][0]
    assert not collect.TRUTH.exists()


def test_nat_run_needs_the_translated_source_before_and_after(lab: Lab) -> None:
    lab.nat_source = "10.9.9.9"
    reasons = run.execute(scenario("S05"))["invalid_reasons"]
    assert [r.split(":")[0] for r in reasons] == [
        "not healthy before the fault",
        "not healthy after the fault",
    ]
    assert not collect.TRUTH.exists()


def test_mtu_symptom_needs_the_boundary_size_to_pass(lab: Lab) -> None:
    lab.mtu = {"eth1": "1399", "eth2": "1399"}
    seen = faults.FAULTS["mtu_mismatch"].symptom(scenario("S03"), 0.0)
    assert not seen.observed  # 1372 fails too, so the fault is not the 1400 one


def test_variants_target_the_held_out_location(lab: Lab) -> None:
    for sid, wanted in {
        "T01": "clab-dc-p0-leaf2 ip link set eth2 down",
        "T02": "clab-dc-p0-leaf1 vtysh -c configure terminal -c router bgp 65101 "
        "-c neighbor 10.0.1.0 remote-as 65009",
        "T03": "clab-dc-p0-leaf2 ip link set eth1 mtu 1400",
    }.items():
        assert run.execute(scenario(sid))["status"] == "ok", sid
        assert any(wanted in cmd for cmd in lab.log), sid
    assert any("container:clab-dc-p0-api1" in cmd for cmd in lab.log)  # T03 pings from api1


@pytest.mark.parametrize(("ends", "status"), [(32, "ok"), (31, "invalid_fault")])
def test_healthy_run_injects_nothing(
    lab: Lab, monkeypatch: pytest.MonkeyPatch, ends: int, status: str
) -> None:
    monkeypatch.setattr(collect, "established_ends", lambda: ends)
    clean = lab.state()
    manifest = run.execute(scenario("H01"))
    assert manifest["status"] == status and lab.state() == clean
    assert not any(" set " in cmd or "nft -f" in cmd or "remote-as" in cmd for cmd in lab.log)
    if status == "ok":
        truth = json.loads((collect.TRUTH / f"{manifest['run_id']}.json").read_text())
        assert truth["fault_type"] == "none" and truth["expected_answer"] == "abstain"
        assert truth["root_cause"]["node"] is None


def test_fault_missing_from_the_read_back_is_invalid() -> None:
    record = {"applied": False, "symptom_observed": True, "symptom": "x", "bfd_down_ms": None}
    assert "not applied" in collect.invalid_reasons(record, "S02", True)[0]
    assert "converge" in collect.invalid_reasons({**record, "applied": True}, "S02", False)[0]


@pytest.mark.parametrize(
    ("ms", "ok"), [(600, True), (900, True), (1500, True), (100, False), (5000, False)]
)
def test_s01r_threshold(ms: int, ok: bool) -> None:
    record = {"applied": True, "symptom_observed": True, "symptom": "x", "bfd_down_ms": ms}
    assert (collect.invalid_reasons(record, "S01R", True) == []) is ok
    assert collect.invalid_reasons(record, "S01", True) == []  # the range is for S01R only


def test_s06_drops_evidence_and_expects_abstain(lab: Lab) -> None:
    source = collect.RUNS / "T-S01"
    source.mkdir(parents=True)
    peers = {"10.0.1.1": {"hostname": "leaf1"}, "10.0.1.3": {"hostname": "leaf2"}}
    bfd = [{"peer": "10.0.1.1", "status": "down"}, {"peer": "10.0.1.3", "status": "up"}]
    origin = {
        "run_id": "T-S01",
        "started_at": "a",
        "finished_at": "b",
        "injected_at": "c",
        "calibration": {"41001": "eth1"},
    }
    content = {
        "manifest.json": json.dumps(origin),
        "injection.json": '{"node": "leaf1"}',
        "calibration.json": "{}",
        "probe_loss.json": "{}",
        "during_bgp_leaf1.json": "{}",
        "during_interfaces_leaf1.txt": "eth1 DOWN",
        "readback_during_leaf1.txt": "eth1 DOWN",
        "during_bgp_spine1.json": json.dumps({"peers": peers}),
        "during_bfd_spine1.json": json.dumps(bfd),
        "during_bgp_leaf2.json": '{"peers": {}}',
        "during_config_spine1.txt": "neighbor 10.0.1.1 remote-as 65101\nneighbor 10.0.1.3 bfd\n",
        "frr_spine1.log": "neighbor 10.0.1.1(leaf1) Down\nneighbor 10.0.1.3(leaf2) Up\n",
    }
    for name, text in content.items():
        (source / name).write_text(text)
    out = collect.RUNS / "T-S06"
    run_all.derive_s06(source, "T-S06", out)
    assert {p.name for p in out.iterdir()} == {
        "manifest.json",
        "during_bgp_spine1.json",
        "during_bfd_spine1.json",
        "during_bgp_leaf2.json",
        "during_config_spine1.txt",
        "frr_spine1.log",
    }
    for path in out.iterdir():
        text = path.read_text()
        assert "leaf1" not in text and "10.0.1.1" not in text, path
    assert "leaf2" in (out / "during_bgp_spine1.json").read_text()
    assert (out / "during_config_spine1.txt").read_text() == "neighbor 10.0.1.3 bfd\n"
    truth = json.loads((collect.TRUTH / "T-S06.json").read_text())
    assert truth["expected_answer"] == "abstain"
    assert truth["fault_type"] == "insufficient_evidence"


def test_every_scenario_file_is_valid_or_derived() -> None:
    for path in SCENARIOS.glob("*.yaml"):
        if yaml.safe_load(path.read_text())["derived"]:
            assert path.name == "S06.yaml"
        else:
            assert load_scenario(path)["scenario_id"] == path.stem


def test_every_scenario_leaves_the_same_evidence_files(lab: Lab) -> None:
    # Only injector files may differ: otherwise the file list itself gives the fault away.
    def evidence(sid: str) -> set[str]:
        names = {p.name for p in (collect.RUNS / run.execute(scenario(sid))["run_id"]).iterdir()}
        return {n for n in names if not n.startswith("readback_")}

    assert evidence("S02") == evidence("S03") == evidence("S04") == evidence("S05")


def test_frr_slice_uses_log_timestamps(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(collect, "RUNS", tmp_path)
    log = tmp_path / "dc-p0" / "leaf3" / "frr.log"
    log.parent.mkdir(parents=True)
    log.write_text("2026/12/21 20:00:00 a\n2026/12/21 20:00:05 b\n2026/12/21 20:00:09 c\n")
    out = collect.frr_slice("leaf3", "2026-12-21T20:00:05Z", "2026-12-21T20:00:08Z")
    assert out == "2026/12/21 20:00:05 b\n"
