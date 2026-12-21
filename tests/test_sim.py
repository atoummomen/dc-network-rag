import json
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

import pytest
import yaml

from sim import collect, ground_truth
from sim.inject import ScenarioError, link_down, load_scenario

ROOT = Path(__file__).resolve().parents[1]
S01 = ROOT / "sim" / "scenarios" / "S01.yaml"

# Stub docker, like tests/test_verify.py. It records every call in $STUB_LOG and answers the
# vtysh, ip, ping and cat calls that the collector makes. FAIL_UP=1 makes "ip link set ... up" fail.
STUB = r"""#!/usr/bin/env bash
echo "$*" >> "$STUB_LOG"
[[ $1 == exec ]] || exit 0
shift
if [[ $1 == -d ]]; then exit 0; fi
container=$1; shift
node=${container#clab-dc-p0-}
n=2; [[ $node == spine* ]] && n=4
case "$*" in
  "ip link set"*" up")
    if [[ ${FAIL_UP:-0} == 1 ]]; then echo "boom" >&2; exit 1; fi; exit 0 ;;
  "ip link set"*) exit 0 ;;
  "vtysh -c show bgp"*)
    p=""; for i in $(seq $n); do p+="\"p$i\":{\"state\":\"Established\"},"; done
    echo "{\"peers\":{${p%,}}}" ;;
  "vtysh -c show bfd"*)
    it=""; for _ in $(seq $n); do it+="{\"status\":\"up\"},"; done
    echo "[${it%,}]" ;;
  "ip -br link show") echo "eth1 UP 02:42:ac:11:00:02" ;;
  "ping -c 3"*) printf '3 packets transmitted, 3 packets received\n' ;;
  "cat "*) cat "$STUB_DIR/ping.txt" ;;
  *) exit 0 ;;
esac
"""

PING_TEXT = """64 bytes from 10.10.20.11: seq=0 ttl=62 time=0.1 ms
64 bytes from 10.10.20.11: seq=1 ttl=62 time=0.1 ms
64 bytes from 10.10.20.11: seq=4 ttl=62 time=0.1 ms
5 packets transmitted, 3 packets received
"""


@pytest.fixture
def stub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(STUB)
    docker.chmod(0o755)
    (tmp_path / "ping.txt").write_text(PING_TEXT)
    log = tmp_path / "calls.log"
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("STUB_LOG", str(log))
    monkeypatch.setenv("STUB_DIR", str(tmp_path))
    monkeypatch.delenv("FAIL_UP", raising=False)
    return log


def calls(log: Path) -> list[str]:
    return log.read_text().splitlines() if log.exists() else []


def scenario_file(tmp_path: Path, **changes: Any) -> Path:
    data = yaml.safe_load(S01.read_text())
    data.update(changes)
    path = tmp_path / "scenario.yaml"
    path.write_text(yaml.safe_dump(data))
    return path


# Scenario validation


def test_s01_scenario_is_valid() -> None:
    data = load_scenario(S01)
    assert data["scenario_id"] == "S01"
    assert (data["fault_type"], data["node"], data["interface"]) == (
        "link_failure",
        "leaf1",
        "eth1",
    )
    assert data["action"] == "down" and data["derived"] is False


def test_s06_is_rejected_by_id(tmp_path: Path) -> None:
    path = scenario_file(tmp_path, scenario_id="S06", derived=True, expected_answer="abstain")
    with pytest.raises(ScenarioError, match="S06 is derived"):
        load_scenario(path)


def test_derived_scenario_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ScenarioError, match="never injected"):
        load_scenario(scenario_file(tmp_path, derived=True))


def test_fault_outside_closed_set_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ScenarioError, match="closed fault set"):
        load_scenario(scenario_file(tmp_path, fault_type="cosmic_ray"))


def test_catalogued_but_unimplemented_fault_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(ScenarioError, match="not implemented in P1b-1"):
        load_scenario(scenario_file(tmp_path, fault_type="mtu_mismatch"))


def test_missing_field_is_rejected(tmp_path: Path) -> None:
    data = yaml.safe_load(S01.read_text())
    del data["interface"]
    path = tmp_path / "bad.yaml"
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(ScenarioError, match="missing fields"):
        load_scenario(path)


def test_bad_action_and_answer_are_rejected(tmp_path: Path) -> None:
    with pytest.raises(ScenarioError, match="action"):
        load_scenario(scenario_file(tmp_path, action="up"))
    with pytest.raises(ScenarioError, match="expected_answer"):
        load_scenario(scenario_file(tmp_path, expected_answer="guess"))


def test_runner_rejects_s06_with_nonzero_exit(tmp_path: Path) -> None:
    path = scenario_file(tmp_path, scenario_id="S06", derived=True, expected_answer="abstain")
    proc = subprocess.run(
        [sys.executable, "-m", "sim.run", str(path)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode != 0
    assert "S06 is derived" in proc.stderr
    assert "Traceback" not in proc.stderr


# Restore on exit and on failure


def test_link_is_restored_when_the_body_fails(stub: Path, tmp_path: Path) -> None:
    with pytest.raises(RuntimeError, match="boom"), link_down(load_scenario(S01), tmp_path / "run"):
        raise RuntimeError("boom")
    log = calls(stub)
    assert "exec clab-dc-p0-leaf1 ip link set eth1 down" in log
    assert "exec clab-dc-p0-leaf1 ip link set eth1 up" in log
    assert log.index("exec clab-dc-p0-leaf1 ip link set eth1 up") > log.index(
        "exec clab-dc-p0-leaf1 ip link set eth1 down"
    )


def test_failed_restore_is_reported(
    stub: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("FAIL_UP", "1")
    with (
        pytest.raises(RuntimeError, match="RESTORE FAILED"),
        link_down(load_scenario(S01), tmp_path / "run"),
    ):
        pass


def test_injection_times_are_written(stub: Path, tmp_path: Path) -> None:
    with link_down(load_scenario(S01), tmp_path / "run") as injected_at:
        assert injected_at.endswith("Z")
    record = json.loads((tmp_path / "run" / "injection.json").read_text())
    assert record["node"] == "leaf1" and record["interface"] == "eth1"
    assert record["injected_at"] == injected_at and "restored_at" in record


# Collector manifest and ground truth


def test_manifest_has_expected_shape(
    stub: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(time, "sleep", lambda _s: None)
    monkeypatch.setattr(collect, "REQUESTS_LOG", tmp_path / "requests.log")
    run_dir = tmp_path / "run"
    manifest = collect.run(load_scenario(S01), "RUN1-S01", run_dir)
    assert json.loads((run_dir / "manifest.json").read_text()) == manifest
    for key in (
        "run_id",
        "scenario_id",
        "fault_type",
        "started_at",
        "injected_at",
        "restored_at",
        "finished_at",
        "converged_after_restore",
        "recovery",
        "artifacts",
    ):
        assert key in manifest, key
    assert manifest["run_id"] == "RUN1-S01" and manifest["scenario_id"] == "S01"
    stamp = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
    for key in ("started_at", "injected_at", "restored_at", "finished_at"):
        assert stamp.match(manifest[key]), key
    assert manifest["recovery"] == {
        "probes_sent": 5,
        "probes_lost": 2,
        "longest_loss_run": 2,
        "recovery_ms": 200,
    }
    assert manifest["converged_after_restore"] is True
    artifacts = manifest["artifacts"]
    for name in (
        "pre_bgp_leaf1.json",
        "during_bfd_spine1.json",
        "post_bgp_edge1.json",
        "pre_interfaces_leaf1.txt",
        "during_interfaces_leaf1.txt",
        "post_ping_web1_api1.txt",
        "injection.json",
        "ping_during_fault.txt",
        "inet1_requests.log",
    ):
        assert name in artifacts, name
        assert isinstance(artifacts[name], str)
    assert len([k for k in artifacts if k.startswith("pre_")]) == 2 * len(collect.ROUTERS) + 2 + 1


def test_request_slice_keeps_lines_inside_the_window(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    log = tmp_path / "requests.log"
    log.write_text(
        "2026-12-21T10:00:00Z before HTTP 200\n"
        "2026-12-21T10:00:05Z inside HTTP 200\n"
        "2026-12-21T10:00:09Z inside HTTP 200\n"
        "2026-12-21T10:00:20Z after HTTP 200\n"
    )
    monkeypatch.setattr(collect, "REQUESTS_LOG", log)
    sliced = collect.requests_slice("2026-12-21T10:00:05Z", "2026-12-21T10:00:10Z")
    assert sliced.splitlines() == [
        "2026-12-21T10:00:05Z inside HTTP 200",
        "2026-12-21T10:00:09Z inside HTTP 200",
    ]


def sample_manifest() -> dict[str, Any]:
    return {
        "run_id": "20261221T225703Z-S01",
        "injected_at": "2026-12-21T22:57:10Z",
        "restored_at": "2026-12-21T22:57:15Z",
    }


def test_ground_truth_has_exactly_the_plan_schema() -> None:
    truth = ground_truth.build(load_scenario(S01), sample_manifest())
    assert set(truth) == {
        "run_id",
        "scenario_id",
        "fault_type",
        "root_cause",
        "injected_at",
        "expected_evidence",
        "expected_answer",
    }
    assert truth["run_id"] == "20261221T225703Z-S01"
    assert truth["scenario_id"] == "S01" and truth["fault_type"] == "link_failure"
    assert truth["root_cause"] == {
        "node": "leaf1",
        "interface": "eth1",
        "detail": "down eth1 on leaf1",
    }
    assert truth["injected_at"] == "2026-12-21T22:57:10Z"
    assert truth["expected_evidence"] == [
        {"node": "leaf1", "source": "interfaces", "marker": "eth1 DOWN"}
    ]
    assert truth["expected_answer"] == "diagnose"


def test_ground_truth_is_written_under_run_id(tmp_path: Path) -> None:
    truth = ground_truth.build(load_scenario(S01), sample_manifest())
    path = ground_truth.write(truth, tmp_path)
    assert path.name == "20261221T225703Z-S01.json"
    assert json.loads(path.read_text()) == truth


# Isolation rules


def test_dcrag_never_reads_ground_truth() -> None:
    pkg = ROOT / "dcrag"
    if not pkg.exists():
        return
    for path in pkg.rglob("*.py"):
        assert "ground_truth" not in path.read_text(), path


def test_sim_never_imports_dcrag() -> None:
    for path in (ROOT / "sim").rglob("*.py"):
        assert "dcrag" not in path.read_text(), path


def test_loss_summary_counts_probes_from_seq_zero() -> None:
    full = "".join(f"64 bytes from x: seq={i} ttl=62 time=0.1 ms\n" for i in range(5))
    full += "5 packets transmitted, 5 packets received\n"
    assert collect.loss_summary(full) == {
        "probes_sent": 5,
        "probes_lost": 0,
        "longest_loss_run": 0,
        "recovery_ms": 0,
    }
