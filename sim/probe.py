"""UDP probe flows from web1 to api1, one source port and one socket per flow.

ICMP has no ports, so with fib_multipath_hash_policy=1 every ping uses one path. Several UDP
flows spread over both uplinks of leaf1. Which uplink a flow takes is not known: a new socket with
the same addresses and ports can take the other one. So only totals are used: eth1 must carry
probes before the fault, and recovery is the longest gap of any flow.

This measures one direction (web1 to api1) and one failure (leaf1 loses its own port).
"""

import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from sim.faults import docker

SRC, DST = "web1", "10.10.20.11"  # api1
RX_NODE, RX_PORT = "api1", 9999
PROBE_NODE = "leaf1"
FLOW_PORTS = tuple(range(41001, 41009))
INTERVAL_S = 0.1  # one probe per flow every 100 ms
RX_LOG = "/tmp/p1b1-rx.log"
RX_SCRIPT = Path(__file__).with_name("probe_rx.py")

# Sends one probe per 100 ms from source port $SP. The loop writes its sequence number to
# /tmp/p1b1-$SP.seq, so the collector knows how many probes were sent.
SENDER = (
    "[ -p /tmp/p1b1-$SP.fifo ] || mkfifo /tmp/p1b1-$SP.fifo; "
    f"nc -u -p $SP {DST} {RX_PORT} < /tmp/p1b1-$SP.fifo & echo $! > /tmp/p1b1-$SP.ncpid; "
    "exec 3> /tmp/p1b1-$SP.fifo; echo $$ > /tmp/p1b1-$SP.pid; i=0; "
    'while :; do echo "$SP $i" >&3; echo $i > /tmp/p1b1-$SP.seq; i=$((i+1)); sleep 0.1; done'
)
STOPPER = "kill $(cat /tmp/p1b1-$SP.pid) $(cat /tmp/p1b1-$SP.ncpid) 2>/dev/null; true"


def tx_packets(iface: str) -> int:
    lines = docker(PROBE_NODE, "ip", "-s", "link", "show", iface).stdout.splitlines()
    i = next(n for n, ln in enumerate(lines) if ln.strip().startswith("TX:"))
    return int(lines[i + 1].split()[1])


def start_flow(sport: int) -> None:
    docker(SRC, "sh", "-c", SENDER, env={"SP": str(sport)}, detach=True)


def stop_flow(sport: int) -> None:
    docker(SRC, "sh", "-c", STOPPER, env={"SP": str(sport)})


def sent_count(sport: int) -> int:
    out = docker(SRC, "cat", f"/tmp/p1b1-{sport}.seq").stdout.strip()
    return int(out) + 1 if out.isdigit() else 0


def start_receiver() -> None:
    docker(RX_NODE, "sh", "-c", f": > {RX_LOG}")
    docker(RX_NODE, "sh", "-c", "cat > /tmp/p1b1-rx.py", stdin=RX_SCRIPT.read_text())
    docker(RX_NODE, "python3", "/tmp/p1b1-rx.py", detach=True)
    for _ in range(50):  # wait until it is bound, or the first probe counts as lost
        if docker(RX_NODE, "sh", "-c", f"grep -q ':{RX_PORT:04X} ' /proc/net/udp").returncode == 0:
            return
        time.sleep(0.1)
    raise RuntimeError("the probe receiver did not start")


def stop_receiver() -> None:
    docker(RX_NODE, "sh", "-c", "pkill -f '[p]1b1-rx.py'; true")


def read_receiver() -> list[tuple[int, int]]:
    """(source port, sequence) for every probe the receiver logged."""
    received = []
    for line in docker(RX_NODE, "cat", RX_LOG).stdout.splitlines():
        parts = line.split()
        if len(parts) == 4 and parts[1].startswith("src="):
            received.append((int(parts[1][4:]), int(parts[3])))
    return received


def longest_run(numbers: Iterable[int]) -> int:
    longest = run = 0
    prev: int | None = None
    for n in sorted(numbers):
        run = run + 1 if prev is not None and n == prev + 1 else 1
        longest = max(longest, run)
        prev = n
    return longest


def analyze(sent: dict[int, int], received: list[tuple[int, int]]) -> dict[str, Any]:
    """Loss and longest gap per flow. Recovery is the longest gap of any flow."""
    most = max(sent.values())
    dead = [port for port, n in sent.items() if n < 0.8 * most or n == 0]
    if dead:  # a sender that stopped loses nothing, which would look like a perfect recovery
        raise RuntimeError(f"probe flows {dead} stopped early: sent {sent}")
    flows: dict[str, dict[str, int]] = {}
    for sport, n in sent.items():
        got = {seq for port, seq in received if port == sport}
        lost = [s for s in range(n) if s not in got]
        gap = longest_run(lost)
        flows[str(sport)] = {
            "sent": n,
            "lost": len(lost),
            "longest_gap_probes": gap,
            "longest_gap_ms": round(gap * INTERVAL_S * 1000),
        }
    return {"flows": flows, "recovery_ms": max(f["longest_gap_ms"] for f in flows.values())}
