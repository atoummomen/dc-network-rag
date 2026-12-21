"""UDP probe flows from web1 to api1, one source port per flow.

ICMP has no ports, so with fib_multipath_hash_policy=1 every ping uses one path. Each probe flow
here has its own UDP source port, so the L4 hash can place flows on eth1 or eth2 of leaf1.
Which uplink a flow uses is measured with leaf1's TX counters, not predicted: the kernel's
`ip route get` answers did not match the counters in a live check (see docs/notes/p1b1.md).
"""

import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from sim.inject import docker

SRC, DST = "web1", "10.10.20.11"  # api1
RX_NODE, RX_PORT = "api1", 9999
PROBE_NODE = "leaf1"
UPLINKS = ("eth1", "eth2")  # eth1 = spine1 uplink, eth2 = spine2 uplink
FLOW_PORTS = tuple(range(41001, 41009))
INTERVAL_S = 0.1  # one probe per flow every 100 ms
CAL_S = 6.0  # calibration window per flow, and the idle window before it
MIN_EXTRA, MAX_OTHER = 30, 15  # packets over the idle baseline that assign a flow to an uplink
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


def tx_all() -> dict[str, int]:
    return {u: tx_packets(u) for u in UPLINKS}


def start_flow(sport: int) -> None:
    docker(SRC, "sh", "-c", SENDER, env={"SP": str(sport)}, detach=True)


def stop_flow(sport: int) -> None:
    docker(SRC, "sh", "-c", STOPPER, env={"SP": str(sport)})


def sent_count(sport: int) -> int:
    out = docker(SRC, "cat", f"/tmp/p1b1-{sport}.seq").stdout.strip()
    return int(out) + 1 if out.isdigit() else 0


def classify(delta: dict[str, int]) -> str:
    """Assign a flow to the uplink whose TX count rose well above idle; otherwise unknown."""
    e1, e2 = delta["eth1"], delta["eth2"]
    if e1 >= MIN_EXTRA and e2 <= MAX_OTHER:
        return "eth1"
    if e2 >= MIN_EXTRA and e1 <= MAX_OTHER:
        return "eth2"
    return "unknown"


def calibrate() -> dict[int, dict[str, Any]]:
    """Measure each flow alone with link UP. Returns {sport: {path, tx_extra}}."""
    before = tx_all()
    time.sleep(CAL_S)
    after = tx_all()
    idle = {u: after[u] - before[u] for u in UPLINKS}
    result: dict[int, dict[str, Any]] = {}
    for sport in FLOW_PORTS:
        b = tx_all()
        start_flow(sport)
        time.sleep(CAL_S)
        stop_flow(sport)
        a = tx_all()
        extra = {u: (a[u] - b[u]) - idle[u] for u in UPLINKS}
        result[sport] = {"path": classify(extra), "tx_extra": extra}
    return result


def start_receiver() -> None:
    docker(RX_NODE, "sh", "-c", f": > {RX_LOG}")
    docker(RX_NODE, "sh", "-c", "cat > /tmp/p1b1-rx.py", stdin=RX_SCRIPT.read_text())
    docker(RX_NODE, "python3", "/tmp/p1b1-rx.py", detach=True)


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


def analyze(
    sent: dict[int, int], received: list[tuple[int, int]], paths: dict[int, str]
) -> dict[str, Any]:
    """Loss and longest gap per flow and per uplink. Recovery is the gap on the eth1 flows."""
    flows: dict[str, Any] = {}
    for sport, n in sent.items():
        got = {seq for port, seq in received if port == sport}
        lost = [s for s in range(n) if s not in got]
        gap = longest_run(lost)
        flows[str(sport)] = {
            "path": paths.get(sport, "unknown"),
            "sent": n,
            "received": n - len(lost),
            "lost": len(lost),
            "longest_gap_probes": gap,
            "longest_gap_ms": round(gap * INTERVAL_S * 1000),
        }
    per_path = {
        u: {
            "flows": sum(1 for f in flows.values() if f["path"] == u),
            "sent": sum(f["sent"] for f in flows.values() if f["path"] == u),
            "lost": sum(f["lost"] for f in flows.values() if f["path"] == u),
        }
        for u in UPLINKS
    }
    eth1_gaps = [f["longest_gap_ms"] for f in flows.values() if f["path"] == "eth1"]
    return {
        "flows": flows,
        "per_path": per_path,
        "recovery_ms": max(eth1_gaps) if eth1_gaps else None,
    }
