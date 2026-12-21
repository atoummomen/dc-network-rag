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
    hosts = [
        {
            "name": n,
            "ip": spec.get("ip") or ifaces[n][0]["ip"],  # inet1 takes its address from its link
            "gateway": spec["gateway"],
            "loopback": spec.get("loopback", ""),
        }
        for n, spec in topo["hosts"].items()
    ]
    return {
        "lab": topo["lab"],
        "images": topo["images"],
        "routers": routers,
        "hosts": hosts,
        "links": links,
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
    files: dict[Path, str] = {
        OUT / f"{model['lab']}.clab.yml": env.get_template("clab.yml.j2").render(**model),
    }
    for r in model["routers"]:
        d = OUT / r["name"]
        files[d / "frr.conf"] = env.get_template("frr.conf.j2").render(r=r)
        files[d / "daemons"] = env.get_template("daemons.j2").render()
        files[d / "vtysh.conf"] = env.get_template("vtysh.conf.j2").render()
        files[d / "setup.sh"] = env.get_template("setup-router.sh.j2").render(r=r)
    for h in model["hosts"]:
        files[OUT / h["name"] / "setup.sh"] = env.get_template("setup-host.sh.j2").render(h=h)
    return files


def prepare_runs(topo: dict[str, Any], runs: Path) -> None:
    """Create each router's FRR log dir and an frr.log that FRR (uid 100) can write."""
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


def main() -> None:
    topo: dict[str, Any] = yaml.safe_load(TOPO_FILE.read_text())
    for path, text in render(topo).items():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    prepare_runs(topo, ROOT / "data" / "runs")


if __name__ == "__main__":
    main()
