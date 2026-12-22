"""The generated configuration against the values in docs/PLAN.md, written out here on purpose.

Comparing generated files with the generator only finds stale files, not wrong ones.
"""

import re
from typing import Any

import pytest
import yaml

from topology.generate import OUT, TOPO_FILE, render

FILES = {
    str(p.relative_to(OUT)): t for p, t in render(yaml.safe_load(TOPO_FILE.read_text())).items()
}
# router: (ASN, loopback, outbound policy, {neighbor: ASN})
ROUTERS: dict[str, tuple[int, str, str, dict[str, int]]] = {
    "spine1": (
        65000,
        "10.255.0.1",
        "RM-OUT-ANY",
        {"10.0.1.1": 65101, "10.0.1.3": 65102, "10.0.1.5": 65103, "10.0.3.1": 65200},
    ),
    "spine2": (
        65000,
        "10.255.0.2",
        "RM-OUT-ANY",
        {"10.0.2.1": 65101, "10.0.2.3": 65102, "10.0.2.5": 65103, "10.0.3.3": 65200},
    ),
    "leaf1": (65101, "10.255.0.11", "RM-OUT-ANNOUNCE", {"10.0.1.0": 65000, "10.0.2.0": 65000}),
    "leaf2": (65102, "10.255.0.12", "RM-OUT-ANNOUNCE", {"10.0.1.2": 65000, "10.0.2.2": 65000}),
    "leaf3": (65103, "10.255.0.13", "RM-OUT-ANNOUNCE", {"10.0.1.4": 65000, "10.0.2.4": 65000}),
    "edge1": (65200, "10.255.0.254", "RM-OUT-DEFAULT", {"10.0.3.0": 65000, "10.0.3.2": 65000}),
}
LEAVES = {
    "leaf1": (10, "10.10.10.1/24", "10.10.10.0/24"),
    "leaf2": (20, "10.10.20.1/24", "10.10.20.0/24"),
    "leaf3": (30, "10.10.30.1/24", "10.10.30.0/24"),
}
HOSTS = {
    "web1": ("10.10.10.11/24", "10.10.10.1"),
    "api1": ("10.10.20.11/24", "10.10.20.1"),
    "db1": ("10.10.30.11/24", "10.10.30.1"),
    "inet1": ("192.0.2.2/30", "192.0.2.1"),
}


def lines(name: str) -> list[str]:
    return [ln.strip() for ln in FILES[name].splitlines()]


@pytest.mark.parametrize("router", ROUTERS)
def test_bgp_and_bfd(router: str) -> None:
    asn, loopback, out_map, neighbors = ROUTERS[router]
    conf = lines(f"{router}/frr.conf")
    assert f"router bgp {asn}" in conf
    assert f"bgp router-id {loopback}" in conf
    assert f"ip address {loopback}/32" in conf
    assert "maximum-paths 2" in conf
    found = dict(re.findall(r"neighbor (\S+) remote-as (\d+)", FILES[f"{router}/frr.conf"]))
    assert found == {ip: str(peer_asn) for ip, peer_asn in neighbors.items()}
    for ip in neighbors:
        for wanted in ("bfd profile FAST", "activate", "route-map RM-IN-ANY in"):
            assert f"neighbor {ip} {wanted}" in conf
        assert f"neighbor {ip} route-map {out_map} out" in conf
    start = conf.index("profile FAST")
    assert conf[start + 1 : start + 4] == [
        "transmit-interval 300",
        "receive-interval 300",
        "detect-multiplier 3",
    ]
    assert f"route-map {out_map} permit 10" in conf
    daemons = lines(f"{router}/daemons")
    assert {"zebra=yes", "bgpd=yes", "bfdd=yes"} <= set(daemons)


@pytest.mark.parametrize("leaf", LEAVES)
def test_leaf_announces_only_its_own_networks_and_separates_the_vlan(leaf: str) -> None:
    vlan, gateway, subnet = LEAVES[leaf]
    loopback = f"{ROUTERS[leaf][1]}/32"
    conf = lines(f"{leaf}/frr.conf")
    assert [ln for ln in conf if ln.startswith("network ")] == [
        f"network {loopback}",
        f"network {subnet}",
    ]
    assert [ln.split("permit ")[1] for ln in conf if ln.startswith("ip prefix-list ANNOUNCE")] == [
        loopback,
        subnet,
    ]
    at = conf.index("route-map RM-OUT-ANNOUNCE permit 10")
    assert conf[at + 1] == "match ip address prefix-list ANNOUNCE"
    setup = lines(f"{leaf}/setup.sh")
    for wanted in (
        "ip route del default dev eth0 2>/dev/null || true",
        "ip link add br0 type bridge vlan_filtering 1",
        "bridge vlan del dev eth3 vid 1",
        f"bridge vlan add dev eth3 vid {vlan} pvid untagged",
        f"bridge vlan add dev br0 vid {vlan} self",
        f"ip addr add {gateway} dev br0.{vlan}",
    ):
        assert wanted in setup


def test_edge_announces_only_a_default_route() -> None:
    conf = lines("edge1/frr.conf")
    at = conf.index("route-map RM-OUT-DEFAULT permit 10")
    assert conf[at + 1] == "match ip address prefix-list DEFAULT"
    assert [ln for ln in conf if ln.startswith("ip prefix-list")] == [
        "ip prefix-list DEFAULT seq 10 permit 0.0.0.0/0"
    ]
    assert not [ln for ln in conf if ln.startswith("network ")]
    others = [r for r in ROUTERS if r != "edge1"]
    assert not any("default-originate" in FILES[f"{r}/frr.conf"] for r in others)


@pytest.mark.parametrize("host", HOSTS)
def test_host_uses_only_the_fabric(host: str) -> None:
    address, gateway = HOSTS[host]
    setup = lines(f"{host}/setup.sh")
    at = setup.index("ip route del default dev eth0 2>/dev/null || true")
    assert f"ip addr add {address} dev eth1" in setup[at:]
    assert f"ip route add default via {gateway}" in setup[at:]
    assert not any(ln.startswith("echo") and "PASSWORD" in ln for ln in setup)


def test_every_router_hashes_on_ports_and_loads_its_files() -> None:
    nodes: dict[str, Any] = yaml.safe_load(FILES["dc-p0.clab.yml"])["topology"]["nodes"]
    assert set(nodes) == set(ROUTERS) | set(HOSTS)
    for router in ROUTERS:
        assert nodes[router]["sysctls"] == {"net.ipv4.fib_multipath_hash_policy": "1"}
        assert f"{router}/frr.conf:/etc/frr/frr.conf" in nodes[router]["binds"]
    for node, spec in nodes.items():
        assert f"{node}/setup.sh:/setup.sh:ro" in spec["binds"]
        assert spec["exec"] == ["sh /setup.sh"]


def test_database_firewall_filters_incoming_packets() -> None:
    assert "type filter hook input priority filter; policy accept;" in lines("db1/firewall.nft")
