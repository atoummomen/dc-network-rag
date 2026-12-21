import ipaddress
from pathlib import Path
from typing import Any

import yaml

TOPO = Path(__file__).resolve().parents[1] / "topology" / "topology.yaml"


def load() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(TOPO.read_text())
    return data


def interface_map(topo: dict[str, Any]) -> dict[tuple[str, str], str]:
    """(node, peer) -> interface name; eth<N> numbered in link order per node."""
    counters: dict[str, int] = {}
    names: dict[tuple[str, str], str] = {}
    for link in topo["links"]:
        for node, peer in ((link["a"], link["b"]), (link["b"], link["a"])):
            counters[node] = counters.get(node, 0) + 1
            names[(node, peer)] = f"eth{counters[node]}"
    return names


def test_link_endpoints_exist() -> None:
    topo = load()
    nodes = set(topo["routers"]) | set(topo["hosts"])
    for link in topo["links"]:
        assert link["a"] in nodes and link["b"] in nodes, link


def test_ips_are_unique() -> None:
    topo = load()
    addrs: list[str] = []
    for router in topo["routers"].values():
        addrs.append(router["loopback"].split("/")[0])
        if "gateway" in router:
            addrs.append(router["gateway"])
    for host in topo["hosts"].values():
        if "ip" in host:
            addrs.append(host["ip"].split("/")[0])
        if "loopback" in host:
            addrs.append(host["loopback"].split("/")[0])
    for link in topo["links"]:
        for key in ("a_ip", "b_ip"):
            if key in link:
                addrs.append(link[key].split("/")[0])
    assert len(addrs) == len(set(addrs)), sorted(a for a in addrs if addrs.count(a) > 1)


def test_point_to_point_pairs_are_valid() -> None:
    for link in load()["links"]:
        if "a_ip" not in link:
            continue  # host access port, no IP on the link
        a = ipaddress.ip_interface(link["a_ip"])
        b = ipaddress.ip_interface(link["b_ip"])
        assert a.network == b.network, link
        assert a.network.prefixlen in (30, 31), link
        assert a.ip != b.ip, link
        if a.network.prefixlen == 31:
            # /31: the spine-facing side (the spine, named spine*) takes the even address.
            spine_ip = a.ip if link["a"].startswith("spine") else b.ip
            other_ip = b.ip if spine_ip == a.ip else a.ip
            assert int(spine_ip) % 2 == 0 and int(other_ip) == int(spine_ip) + 1, link


def test_interface_names_are_deterministic() -> None:
    topo = load()
    first = interface_map(topo)
    assert first == interface_map(topo)
    # Host-facing port on each leaf is eth3; edge1 uplinks are eth1, eth2.
    assert first[("leaf1", "web1")] == "eth3"
    assert first[("leaf2", "api1")] == "eth3"
    assert first[("leaf3", "db1")] == "eth3"
    assert first[("edge1", "spine1")] == "eth1"
    assert first[("edge1", "spine2")] == "eth2"
    assert first[("edge1", "inet1")] == "eth3"
    assert first[("web1", "leaf1")] == "eth1"


def test_hosts_sit_in_their_leaf_subnet() -> None:
    topo = load()
    for name, host in topo["hosts"].items():
        if "leaf" not in host:
            continue
        leaf = topo["routers"][host["leaf"]]
        assert ipaddress.ip_address(host["ip"].split("/")[0]) in ipaddress.ip_network(
            leaf["subnet"]
        ), name
        assert host["gateway"] == leaf["gateway"], name
