"""Render topology/generated/ from topology/topology.yaml and topology/templates/."""

from pathlib import Path
from typing import Any

import jinja2
import yaml

ROOT = Path(__file__).resolve().parents[1]
TOPO_FILE = ROOT / "topology" / "topology.yaml"
TEMPLATES = ROOT / "topology" / "templates"
OUT = ROOT / "topology" / "generated"
# Outbound eBGP policy by router role; RM-IN-ANY is the inbound policy for every neighbor.
OUT_MAP = {"spine": "RM-OUT-ANY", "leaf": "RM-OUT-ANNOUNCE", "edge": "RM-OUT-DEFAULT"}
# Paths are relative to the generated clab file (topology/generated/).
SERVICES = "../../services"
SECRET = "../../data/secrets/db_password"  # written by `make up` from .env, never committed
DB_ENV = {"POSTGRES_DB": "inventory", "POSTGRES_PASSWORD_FILE": "/run/secrets/db_password"}


def build(topo: dict[str, Any]) -> dict[str, Any]:
    """Assign eth<N> per node in link order and collect per-node and per-link facts."""
    names = [*topo["routers"], *topo["hosts"]]
    ifaces: dict[str, list[dict[str, str]]] = {n: [] for n in names}
    links: list[dict[str, str]] = []
    for link in topo["links"]:
        a, b = link["a"], link["b"]
        a_if = f"eth{len(ifaces[a]) + 1}"
        b_if = f"eth{len(ifaces[b]) + 1}"
        ifaces[a].append(
            {"name": a_if, "ip": link.get("a_ip", ""), "peer": b, "peer_ip": link.get("b_ip", "")}
        )
        ifaces[b].append(
            {"name": b_if, "ip": link.get("b_ip", ""), "peer": a, "peer_ip": link.get("a_ip", "")}
        )
        links.append({"a": a, "a_if": a_if, "b": b, "b_if": b_if})

    routers = []
    for n, spec in topo["routers"].items():
        neighbors = [
            {"ip": i["peer_ip"].split("/")[0], "asn": topo["routers"][i["peer"]]["asn"]}
            for i in ifaces[n]
            if i["peer"] in topo["routers"]
        ]
        routers.append(
            {
                **spec,
                "name": n,
                "router_id": spec["loopback"].split("/")[0],
                "ifaces": ifaces[n],
                "neighbors": neighbors,
                "out_map": OUT_MAP[spec["role"]],
                "default_if": next(
                    (
                        i
                        for i in ifaces[n]
                        if spec.get("default_via")
                        and i["peer_ip"].split("/")[0] == spec["default_via"]
                    ),
                    None,
                ),
                "host_ports": [i["name"] for i in ifaces[n] if i["peer"] in topo["hosts"]],
            }
        )

    hosts = []
    for n, spec in topo["hosts"].items():
        image_key = spec.get("image", "host")
        service = spec.get("service", "")
        traffic = bool(spec.get("traffic", False))
        binds = [f"{n}/setup.sh:/setup.sh:ro"]
        if service == "web":
            binds += [
                f"{n}/default.conf:/etc/nginx/conf.d/default.conf:ro",
                f"{SERVICES}/web/index.html:/usr/share/nginx/html/index.html:ro",
            ]
        elif service == "api":
            binds += [
                f"{SERVICES}/api/app.py:/srv/api/app.py:ro",
                f"{SECRET}:/run/secrets/db_password:ro",
            ]
        elif service == "db":
            binds += [
                f"{SERVICES}/db/seed.sql:/docker-entrypoint-initdb.d/seed.sql:ro",
                f"{SECRET}:/run/secrets/db_password:ro",
                f"{n}/firewall.nft:/etc/dc/firewall.nft:ro",
            ]
        if traffic:
            binds.append(f"../../data/runs/{topo['lab']}/{n}:/var/log/traffic")
        hosts.append(
            {
                "name": n,
                "ip": spec.get("ip") or ifaces[n][0]["ip"],  # inet1 takes its address from its link
                "gateway": spec["gateway"],
                "loopback": spec.get("loopback", ""),
                "service": service,
                "traffic": traffic,
                "image": topo["images"][image_key],
                "cmd": "sleep infinity" if image_key in ("host", "python") else "",
                "env": DB_ENV if service == "db" else {},
                "binds": binds,
                "packages": (["nftables=1.1.1-r0"] if service == "db" else [])
                + (["curl=8.14.1-r2"] if traffic else []),
            }
        )

    # Service addresses from the host table; edge_wan is edge1's address on its inet1 link.
    addr = {h["service"]: h["ip"].split("/")[0] for h in hosts if h["service"]}
    edge = next(r for r in routers if r["role"] == "edge")
    addr["edge_wan"] = edge["default_if"]["ip"].split("/")[0]
    return {
        "lab": topo["lab"],
        "images": topo["images"],
        "routers": routers,
        "hosts": hosts,
        "links": links,
        "addr": addr,
    }


def render(topo: dict[str, Any]) -> dict[Path, str]:
    """Return {path: content} for every generated file. Pure: no writes."""
    model = build(topo)
    env = jinja2.Environment(
        loader=jinja2.FileSystemLoader(TEMPLATES),
        undefined=jinja2.StrictUndefined,
        trim_blocks=True,
        lstrip_blocks=True,
        keep_trailing_newline=True,
    )
    addr = model["addr"]
    files: dict[Path, str] = {
        OUT / f"{model['lab']}.clab.yml": env.get_template("clab.yml.j2").render(**model),
    }
    for r in model["routers"]:
        d = OUT / r["name"]
        files[d / "frr.conf"] = env.get_template("frr.conf.j2").render(r=r)
        files[d / "daemons"] = env.get_template("daemons.j2").render()
        files[d / "vtysh.conf"] = env.get_template("vtysh.conf.j2").render()
        files[d / "setup.sh"] = env.get_template("setup-router.sh.j2").render(r=r)
        if r["role"] == "edge":
            files[d / "nat.nft"] = env.get_template("nat.nft.j2").render(r=r, addr=addr)
    for h in model["hosts"]:
        d = OUT / h["name"]
        files[d / "setup.sh"] = env.get_template("setup-host.sh.j2").render(h=h, addr=addr)
        if h["service"] == "web":
            files[d / "default.conf"] = env.get_template("nginx.conf.j2").render(addr=addr)
        if h["service"] == "db":
            files[d / "firewall.nft"] = env.get_template("firewall.nft.j2").render(addr=addr)
    return files


def prepare_runs(topo: dict[str, Any], runs: Path) -> None:
    """Create each node's log dir: FRR logs for routers, the traffic log dir for inet1."""
    for name in topo["routers"]:
        log_dir = runs / topo["lab"] / name
        log_dir.mkdir(parents=True, exist_ok=True)
        log_dir.chmod(0o777)
        log = log_dir / "frr.log"
        if not log.exists():  # never touch a log FRR already owns
            log.touch()
            log.chmod(
                0o666
            )  # FRR keeps an existing file's mode, so this stays readable on the host
    for name, spec in topo["hosts"].items():
        if spec.get("traffic"):
            log_dir = runs / topo["lab"] / name
            log_dir.mkdir(parents=True, exist_ok=True)
            log_dir.chmod(0o777)


def main() -> None:
    topo: dict[str, Any] = yaml.safe_load(TOPO_FILE.read_text())
    for path, text in render(topo).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    prepare_runs(topo, ROOT / "data" / "runs")


if __name__ == "__main__":
    main()
