"""Fault registry keyed by fault_type: apply, read_back, restore, plus the symptom to observe.

read_back returns the device's own output. A fault is applied when `active` accepts that output,
and restored when the output is identical to the one read before the fault.
Addresses, ASNs and interface names come from docs/PLAN.md.
"""

import json
import re
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import yaml

from topology.generate import build

LAB = "dc-p0"
WRONG_ASN = 65009
WEB1, API1, DB1, INET1_LOOPBACK = "10.10.10.11", "10.10.20.11", "10.10.30.11", "203.0.113.10"
# DF pings start at the host behind the faulted leaf: a reply is not sent with DF.
PING_PATH = {"leaf1": ("web1", API1), "leaf2": ("api1", WEB1)}
MTU, PING_FAILS, PING_FITS, PING_SMALL = 1400, 1373, 1372, 1000  # 1372 + 28 = 1400
NAT_SOURCE = "192.0.2.1"  # edge1 on the inet1 link
DROP_RULE = "tcp dport 5432 drop"
BFD_RANGE_MS = (600, 1500)  # S01R: detection of a remote link failure
BFD_WAIT_S = 6.0

SIM = Path(__file__).parent
TOPOLOGY = SIM.parent / "topology" / "topology.yaml"

Scenario = dict[str, Any]


@cache
def _routers() -> dict[str, dict[str, Any]]:
    model = build(yaml.safe_load(TOPOLOGY.read_text()))
    return {r["name"]: r for r in model["routers"]}


def _link(s: Scenario) -> tuple[str, str, str]:
    """(neighbor name, its address, our address) on the scenario's interface."""
    i = next(i for i in _routers()[s["node"]]["ifaces"] if i["name"] == s["interface"])
    return i["peer"], i["peer_ip"].split("/")[0], i["ip"].split("/")[0]


def docker(
    node: str,
    *cmd: str,
    env: dict[str, str] | None = None,
    detach: bool = False,
    stdin: str | None = None,
) -> subprocess.CompletedProcess[str]:
    """Run a command in a lab node with docker exec. Never uses sudo."""
    args = ["docker", "exec"]
    if detach:
        args.append("-d")
    if stdin is not None:
        args.append("-i")
    for key, value in (env or {}).items():
        args += ["-e", f"{key}={value}"]
    args += [f"clab-{LAB}-{node}", *cmd]
    # Its own session: Ctrl-C in the terminal must not reach a docker client that is restoring.
    return subprocess.run(
        args, capture_output=True, text=True, check=False, input=stdin, start_new_session=True
    )


def must(node: str, *cmd: str) -> str:
    """Like docker(), but a failed command raises."""
    proc = docker(node, *cmd)
    if proc.returncode != 0:
        raise RuntimeError(f"{node}: {' '.join(cmd)}: {(proc.stderr or proc.stdout).strip()}")
    return proc.stdout


@dataclass(frozen=True)
class Symptom:
    observed: bool
    line: str
    bfd_down_ms: int | None = None


@dataclass(frozen=True)
class Fault:
    action: str
    apply: Callable[[Scenario], object]  # its result is not trusted: read_back decides
    read_back: Callable[[Scenario], str]
    active: Callable[[str], bool]
    restore: Callable[[Scenario, str], object]  # gets the read-back from before the fault
    symptom: Callable[[Scenario, float], Symptom]  # gets the monotonic time of injection
    evidence: Callable[[Scenario], tuple[str, str]]  # ground truth: (source, marker)
    # Optional check that must hold before the fault and again after the restore.
    healthy: Callable[[Scenario], Symptom] | None = None


def sidecar(node: str, script: str, *args: str) -> tuple[bool, str]:
    """Run a sim script in the pinned python image, inside a lab node's network namespace."""
    image = yaml.safe_load(TOPOLOGY.read_text())["images"]["python"]
    proc = subprocess.run(
        ["docker", "run", "--rm", "-i", "--network", f"container:clab-{LAB}-{node}"]
        + ["--cap-drop", "ALL", "--cap-add", "NET_RAW", image, "python", "-", *args],
        capture_output=True,
        text=True,
        check=False,
        input=(SIM / script).read_text(),
    )
    if not proc.stdout:  # the probe itself broke: not a symptom
        raise RuntimeError(f"{script} did not run: {proc.stderr.strip()}")
    return proc.returncode == 0, proc.stdout.strip()


# link_failure (S01, S01R, T01)


def _bfd_down(s: Scenario, t0: float) -> Symptom:
    """Time from injection until the leaf end reports BFD down, to one poll (about 60 ms)."""
    peer, peer_ip, own_ip = _link(s)
    leaf, lost = (s["node"], peer_ip) if s["node"].startswith("leaf") else (peer, own_ip)
    while time.monotonic() - t0 < BFD_WAIT_S:
        peers = json.loads(must(leaf, "vtysh", "-c", "show bfd peers json"))
        if any(p.get("peer") == lost and p.get("status") == "down" for p in peers):
            ms = round((time.monotonic() - t0) * 1000)
            return Symptom(True, f"{leaf} BFD {lost} down after {ms} ms", ms)
        time.sleep(0.02)
    return Symptom(False, f"{leaf} BFD {lost} not down within {BFD_WAIT_S:.0f} s")


def bfd_in_range(ms: int | None) -> bool:
    return ms is not None and BFD_RANGE_MS[0] <= ms <= BFD_RANGE_MS[1]


# bgp_remote_as_mismatch (S02, T02)


def _set_remote_as(s: Scenario, asn: int) -> str:
    return must(
        s["node"],
        *("vtysh", "-c", "configure terminal", "-c", f"router bgp {_routers()[s['node']]['asn']}"),
        *("-c", f"neighbor {_link(s)[1]} remote-as {asn}"),
    )


def _bgp_not_established(s: Scenario, t0: float) -> Symptom:
    time.sleep(3)  # long enough to show the session does not come back
    peer_ip = _link(s)[1]
    out = json.loads(must(s["node"], "vtysh", "-c", "show bgp ipv4 unicast summary json"))
    state = out["peers"][peer_ip]["state"]
    return Symptom(state != "Established", f"{s['node']} BGP {peer_ip} state {state}")


# mtu_mismatch (S03, T03)


def _mtus(text: str) -> dict[str, str]:
    return dict(re.findall(r"^\d+: (\w+)@.* mtu (\d+) ", text, re.MULTILINE))


def _restore_mtu(s: Scenario, before: str) -> None:
    failed = [
        iface
        for iface, mtu in _mtus(before).items()  # try all of them before giving up
        if docker(s["node"], "ip", "link", "set", iface, "mtu", mtu).returncode != 0
    ]
    if failed:
        raise RuntimeError(f"MTU not restored on {', '.join(failed)}")
    must(PING_PATH[s["node"]][0], "ip", "route", "flush", "cache")  # the path MTU it learned


def _large_ping_fails(s: Scenario, t0: float) -> Symptom:
    """DF pings from behind the leaf: one byte over the MTU fails, exactly the MTU and a small one pass."""
    sizes = (PING_FAILS, PING_FITS, PING_SMALL)
    host, target = PING_PATH[s["node"]]
    results = [sidecar(host, "ping_df.py", target, str(size)) for size in sizes]
    observed = [ok for ok, _ in results] == [False, True, True]
    return Symptom(observed, "; ".join(line for _, line in results))


def _large_ping_passes(s: Scenario) -> Symptom:
    host, target = PING_PATH[s["node"]]
    return Symptom(*sidecar(host, "ping_df.py", target, str(PING_FAILS)))


# firewall_drop (S04)

INPUT_CHAIN = ("inet", "filter", "input")


def _head_rule(text: str) -> str:
    """First rule of a listed chain: the line after the policy line."""
    lines = [ln.strip() for ln in text.splitlines()]
    policy = next((i for i, ln in enumerate(lines) if ln.startswith("type filter hook")), None)
    return "" if policy is None else lines[policy + 1]


def _delete_head_drop(s: Scenario, before: str) -> None:
    # The baseline chain ends with the same drop text, so only a drop at the head is ours.
    head = _head_rule(must("db1", "nft", "-a", "list", "chain", *INPUT_CHAIN))
    if head.startswith(DROP_RULE):
        must("db1", "nft", "delete", "rule", *INPUT_CHAIN, "handle", head.split("handle ")[1])


def _db_connects(expected: bool) -> Symptom:
    proc = docker("api1", "nc", "-zv", "-w", "3", DB1, "5432")
    line = f"api1 nc {(proc.stdout + proc.stderr).strip()}"
    return Symptom((proc.returncode == 0) is expected, line)


# nat_missing (S05)


def _echo_source(expected: str) -> Symptom:
    """Ping inet1 from api1 and compare the source address that inet1 receives."""
    # Each call uses a new ping process: conntrack keeps the NAT decision of a running one.
    ping = ("ping", "-c", "50", "-i", "0.2", "-s", "77", INET1_LOOPBACK)
    docker("api1", *ping, detach=True)
    _, line = sidecar("inet1", "echo_src.py", "77")
    docker("api1", "pkill", "-f", " ".join(ping))
    return Symptom(line == f"echo-request source: {expected}", f"inet1 {line}")


FAULTS: dict[str, Fault] = {
    "link_failure": Fault(
        action="down",
        apply=lambda s: docker(s["node"], "ip", "link", "set", s["interface"], "down"),
        read_back=lambda s: must(s["node"], "ip", "-br", "link", "show", s["interface"]),
        active=lambda text: " DOWN " in text,
        restore=lambda s, before: must(s["node"], "ip", "link", "set", s["interface"], "up"),
        symptom=_bfd_down,
        evidence=lambda s: ("interfaces", f"{s['interface']} DOWN"),
    ),
    "bgp_remote_as_mismatch": Fault(
        action="remote_as_65009",
        apply=lambda s: _set_remote_as(s, WRONG_ASN),
        read_back=lambda s: must(s["node"], "vtysh", "-c", "show running-config"),
        active=lambda text: f"remote-as {WRONG_ASN}\n" in text,
        restore=lambda s, before: _set_remote_as(s, _routers()[_link(s)[0]]["asn"]),
        symptom=_bgp_not_established,
        evidence=lambda s: ("readback", f"neighbor {_link(s)[1]} remote-as {WRONG_ASN}"),
    ),
    "mtu_mismatch": Fault(
        action="mtu_1400",
        apply=lambda s: [
            docker(s["node"], "ip", "link", "set", i, "mtu", str(MTU))
            for i in s["interface"].split(",")
        ],
        read_back=lambda s: "".join(
            must(s["node"], "ip", "link", "show", i) for i in s["interface"].split(",")
        ),
        active=lambda text: set(_mtus(text).values()) == {str(MTU)},
        restore=_restore_mtu,
        symptom=_large_ping_fails,
        evidence=lambda s: ("readback", f"mtu {MTU}"),
        healthy=_large_ping_passes,
    ),
    "firewall_drop": Fault(
        action="drop_tcp_5432",
        apply=lambda s: docker("db1", "nft", "insert", "rule", *INPUT_CHAIN, *DROP_RULE.split()),
        read_back=lambda s: must("db1", "nft", "list", "chain", *INPUT_CHAIN),
        active=lambda text: _head_rule(text) == DROP_RULE,
        restore=_delete_head_drop,
        symptom=lambda s, t0: _db_connects(False),
        evidence=lambda s: ("readback", DROP_RULE),
        healthy=lambda s: _db_connects(True),
    ),
    "nat_missing": Fault(
        action="flush_postrouting",
        apply=lambda s: docker("edge1", "nft", "flush", "chain", "ip", "nat", "postrouting"),
        read_back=lambda s: must("edge1", "nft", "list", "ruleset"),
        active=lambda text: "chain postrouting" in text and "masquerade" not in text,
        restore=lambda s, before: must("edge1", "nft", "-f", "/etc/dc/nat.nft"),
        symptom=lambda s, t0: _echo_source(API1),
        evidence=lambda s: ("readback", "no masquerade in chain postrouting"),
        healthy=lambda s: _echo_source(NAT_SOURCE),
    ),
}

LINK = re.compile(r"^\d+: (\w+)@\S+ <([^>]*)> mtu (\d+) ", re.MULTILINE)


def lab_problems() -> list[str]:
    """Everything a fault could have left behind, on every device. Empty means a clean lab."""
    problems: list[str] = []
    mtus: set[str] = set()
    for name, router in _routers().items():
        fabric = {i["name"] for i in router["ifaces"]}
        for iface, flags, mtu in LINK.findall(must(name, "ip", "link", "show")):
            if iface in fabric:
                mtus.add(mtu)
                if "UP" not in flags.split(",") or "NO-CARRIER" in flags:
                    problems.append(f"{name} {iface} is not up")
        config = must(name, "vtysh", "-c", "show running-config")
        for n in router["neighbors"]:
            if f"neighbor {n['ip']} remote-as {n['asn']}\n" not in config:
                problems.append(f"{name} has another remote-as for {n['ip']}")
    if len(mtus) != 1:
        problems.append(f"fabric interfaces have different MTUs: {sorted(mtus)}")
    first = _head_rule(must("db1", "nft", "list", "chain", *INPUT_CHAIN))
    if first != f"tcp dport 5432 ip saddr {API1} accept":
        problems.append(f"db1 input chain starts with {first!r}")
    if "masquerade" not in must("edge1", "nft", "list", "ruleset"):
        problems.append("edge1 has no masquerade rule")
    return problems
