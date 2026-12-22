import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

VERIFY = Path(__file__).resolve().parents[1] / "scripts" / "verify.sh"

# Fake docker: every check passes once CONVERGE_AFTER seconds have passed since the first call.
# CONVERGE_AFTER=-1 never converges.
STUB = r"""#!/usr/bin/env bash
state="$STUB_DIR/start"
[[ -f $state ]] || date +%s > "$state"
ok=0
if [[ $CONVERGE_AFTER -ge 0 && $(( $(date +%s) - $(cat "$state") )) -ge $CONVERGE_AFTER ]]; then ok=1; fi
cmd="$*"
bad=0; [[ -n ${BREAK:-} && $cmd == *$BREAK* ]] && bad=1  # one thing broken, the rest healthy
n=2; [[ $2 == *spine* ]] && n=4  # spines peer with 3 leaves + edge1; leaves and edge1 with 2 spines
case "$cmd" in
  *running-config*) for _ in $(seq $n); do echo " remote-as 65000"; done ;;
  *"bgp ipv4 unicast summary"*)
    st=Active; [[ $ok -eq 1 ]] && st=Established
    peers=""; for i in $(seq $n); do
      [[ $bad -eq 1 && $i -eq 1 ]] && s=Idle || s=$st; peers+="\"p$i\":{\"state\":\"$s\"},"; done
    echo "{\"peers\":{${peers%,}}}" ;;
  *"bfd peers"*)
    s=down; [[ $ok -eq 1 ]] && s=up
    items=""; for i in $(seq $n); do
      [[ $bad -eq 1 && $i -eq 1 ]] && t=down || t=$s; items+="{\"status\":\"$t\"},"; done
    echo "[${items%,}]" ;;
  *"ip route"*)
    p=$(awk '{print $(NF-1)}' <<<"$cmd")
    a=false; [[ $ok -eq 1 ]] && a=true
    b=$a; [[ $bad -eq 1 ]] && b=false
    echo "{\"$p\":[{\"nexthops\":[{\"active\":$a},{\"active\":$b}]}]}" ;;
  *ping*) [[ $ok -eq 1 && $bad -eq 0 ]] ;;
esac
"""


def run_verify(
    tmp_path: Path, converge_after: int, deadline: int, broken: str = ""
) -> tuple[subprocess.CompletedProcess[str], float]:
    assert shutil.which("jq"), "verify.sh needs jq: install it, these tests must not be skipped"
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(STUB)
    docker.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "STUB_DIR": str(tmp_path),
        "CONVERGE_AFTER": str(converge_after),
        "BREAK": broken,
        "VERIFY_INTERVAL": "1",
        "VERIFY_DEADLINE": str(deadline),
    }
    t0 = time.monotonic()
    proc = subprocess.run(
        ["bash", str(VERIFY)], check=False, env=env, capture_output=True, text=True, timeout=120
    )
    return proc, time.monotonic() - t0


def test_verify_waits_for_convergence_then_passes(tmp_path: Path) -> None:
    proc, elapsed = run_verify(tmp_path, converge_after=3, deadline=30)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "VERIFY OK" in proc.stdout
    assert elapsed >= 2, elapsed


def test_verify_fails_at_deadline_when_link_never_converges(tmp_path: Path) -> None:
    proc, elapsed = run_verify(tmp_path, converge_after=-1, deadline=3)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "VERIFY FAILED" in proc.stdout
    assert any(line.startswith("FAIL  ") for line in proc.stdout.splitlines())
    assert elapsed >= 3, elapsed


ROUTERS = ["spine1", "spine2", "leaf1", "leaf2", "leaf3", "edge1"]
NETWORKS = {
    "leaf1": ["10.255.0.11/32", "10.10.10.0/24"],
    "leaf2": ["10.255.0.12/32", "10.10.20.0/24"],
    "leaf3": ["10.255.0.13/32", "10.10.30.0/24"],
}
ADDRESSES = {
    "web1": ["10.10.10.11"],
    "api1": ["10.10.20.11"],
    "db1": ["10.10.30.11"],
    "inet1": ["192.0.2.2", "203.0.113.10"],
}


def results(proc: subprocess.CompletedProcess[str], verdict: str) -> list[str]:
    return [ln[6:] for ln in proc.stdout.splitlines() if ln.startswith(f"{verdict}  ")]


def test_verify_runs_every_check(tmp_path: Path) -> None:
    proc, _ = run_verify(tmp_path, converge_after=0, deadline=0)
    peers = {r: 4 if r.startswith("spine") else 2 for r in ROUTERS}
    wanted = [f"{r} BGP Established {n}/{n}" for r, n in peers.items()]
    wanted += [f"{r} BFD up {n}/{n}" for r, n in peers.items()]
    wanted += ["BGP sessions: 8/8", "BFD sessions: 8/8"]
    wanted += [
        f"{leaf} ECMP to {net}: 2 paths"
        for leaf in NETWORKS
        for other, nets in NETWORKS.items()
        for net in nets
        if other != leaf
    ]
    wanted += [
        f"{src} -> {dst} {addr}"
        for src in ADDRESSES
        for dst, addrs in ADDRESSES.items()
        for addr in addrs
        if dst != src
    ]
    assert sorted(results(proc, "PASS")) == sorted(wanted)


@pytest.mark.parametrize(
    ("broken", "failed"),
    [
        (
            "edge1 vtysh -c show bgp",
            ["edge1 BGP Established 1/2", "BGP sessions: 7/8 (want 8)"],
        ),
        ("spine2 vtysh -c show bfd", ["spine2 BFD up 3/4", "BFD sessions: 7/8 (want 8)"]),
        (
            "leaf3 vtysh -c show ip route 10.10.10.0/24",
            ["leaf3 ECMP to 10.10.10.0/24: 1 paths (want 2)"],
        ),
        ("inet1 ping -c 2 -W 2 10.10.30.11", ["inet1 -> db1 10.10.30.11 unreachable"]),
    ],
)
def test_one_broken_thing_fails_its_own_check(
    tmp_path: Path, broken: str, failed: list[str]
) -> None:
    proc, _ = run_verify(tmp_path, converge_after=0, deadline=0, broken=broken)
    assert proc.returncode == 1
    assert results(proc, "FAIL") == failed
