"""Change events: what differs between the before and during snapshots of an incident.

No LLM. Snapshot changes carry the device clock of the during snapshot, log lines their own time.
Log lines after the during snapshot are left out, because they already show the recovery.
"""

import difflib
import json
import re
from collections.abc import Iterator
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from typing import Any

import networkx as nx
import yaml

from dcrag.config import ROOT
from dcrag.ingest import describe, log_time
from topology.generate import build

LINK = re.compile(r"^\d+: (eth\d+)@\S+ <([^>]*)> mtu (\d+)", re.MULTILINE)
HTTP_CODE = re.compile(r"HTTP (\d+)$")


class EvidenceError(ValueError):
    """An evidence file is missing, empty or unreadable, so nothing can be concluded from it."""


@dataclass(frozen=True)
class Event:
    time: str
    device: str
    source_file: str
    kind: str  # link, mtu, bgp, bfd, config, nft, log or http
    subject: str
    before: str = ""
    after: str = ""

    def __str__(self) -> str:
        change = f": {self.before} -> {self.after}" if self.after else ""
        return f"{self.time} {self.device} {self.kind} {self.subject}{change} [{self.source_file}]"


# Each reader turns one snapshot into {(kind, subject): value}.


def _links(text: str) -> dict[tuple[str, str], str]:
    state: dict[tuple[str, str], str] = {}
    for name, flags, mtu in LINK.findall(text):
        words = flags.split(",")
        up = "no carrier" if "NO-CARRIER" in words else "up"
        state["link", name] = up if "UP" in words else "admin down"
        state["mtu", name] = mtu
    return state


def _bgp(text: str) -> dict[tuple[str, str], str]:
    return {("bgp", ip): p["state"] for ip, p in json.loads(text)["peers"].items()}


def _bfd(text: str) -> dict[tuple[str, str], str]:
    return {("bfd", p["peer"]): p["status"] for p in json.loads(text)}


READERS = {"interfaces": (_links, "txt"), "bgp": (_bgp, "json"), "bfd": (_bfd, "json")}


def _read(path: Path) -> str:
    """The text of a snapshot. Empty output or an error message is not a state."""
    text = _decode(path)
    if not text.strip() or text.startswith("ERROR"):
        raise EvidenceError(f"{path.name} holds no device output")
    return text


def _decode(path: Path) -> str:
    try:
        return path.read_text()
    except (OSError, UnicodeDecodeError) as err:
        raise EvidenceError(f"{path.name} cannot be read: {err}") from None


def _state_changes(root: Path, device: str, clock: str) -> Iterator[Event]:
    for name, (read, suffix) in READERS.items():
        before, during = (root / f"{tag}_{name}_{device}.{suffix}" for tag in ("pre", "during"))
        if not (before.exists() and during.exists()):
            continue
        states = []
        for path in (before, during):
            try:
                states.append(read(_read(path)))
            except (KeyError, TypeError, json.JSONDecodeError) as err:
                raise EvidenceError(f"{path.name} cannot be parsed: {err!r}") from None
        old, new = states
        for (kind, subject), value in new.items():
            was = old.get((kind, subject), value)
            if was != value:
                yield Event(clock, device, during.name, kind, subject, was, value)


def _line_changes(root: Path, device: str, clock: str) -> Iterator[Event]:
    for kind in ("config", "nft"):
        before, during = (root / f"{tag}_{kind}_{device}.txt" for tag in ("pre", "during"))
        if not (before.exists() and during.exists()):
            continue
        old, new = _read(before).splitlines(), _read(during).splitlines()
        for line in difflib.ndiff(old, new):
            if line[:2] == "- ":
                yield Event(clock, device, during.name, kind, line[2:].strip(), "present", "absent")
            elif line[:2] == "+ ":
                yield Event(clock, device, during.name, kind, line[2:].strip(), "absent", "present")


def _log_events(root: Path, device: str, clock: str) -> Iterator[Event]:
    path = root / f"frr_{device}.log"
    seen = set()
    for line in _decode(path).splitlines() if path.exists() else []:
        time, message = log_time(line), line.split("] ", 1)[-1]
        if time and time <= clock and "%" in message and message not in seen:
            seen.add(message)  # %ADJCHANGE and %NOTIFICATION; retries repeat them
            yield Event(time, device, path.name, "log", message)


def _http_events(root: Path, device: str, clock: str) -> Iterator[Event]:
    path = root / f"{device}_requests.log"
    last = None
    for line in _decode(path).splitlines() if path.exists() else []:
        time, code = log_time(line), HTTP_CODE.search(line)
        if not time or not code or time > clock:
            continue
        if last and code[1] != last:
            yield Event(time, device, path.name, "http", "GET /api/items", last, code[1])
        last = code[1]


def change_events(root: Path) -> list[Event]:
    """Every change of an incident directory, oldest first."""
    events: list[Event] = []
    for device in sorted({found[0] for p in root.iterdir() if (found := describe(p.name))}):
        clock = _read(root / f"during_clock_{device}.txt").strip()
        for find in (_state_changes, _line_changes, _log_events, _http_events):
            events += find(root, device, clock)
    return sorted(events, key=lambda e: (e.time, e.device, e.source_file, e.subject))


@cache
def _model() -> dict[str, Any]:
    return build(yaml.safe_load((ROOT / "topology" / "topology.yaml").read_text()))


def topology_graph() -> "nx.Graph[str]":
    """Devices as nodes, links as edges that name the interface at each end."""
    graph: nx.Graph[str] = nx.Graph()
    for link in _model()["links"]:
        graph.add_edge(
            link["a"], link["b"], ends=f"{link['a']} {link['a_if']} - {link['b']} {link['b_if']}"
        )
    return graph


def interfaces() -> dict[str, set[str]]:
    """The interface names of every device in the topology."""
    names: dict[str, set[str]] = {}
    for link in _model()["links"]:
        names.setdefault(link["a"], set()).add(link["a_if"])
        names.setdefault(link["b"], set()).add(link["b_if"])
    return names


def interface_to(device: str, peer_ip: str) -> str | None:
    """The interface of a router that leads to a neighbor address."""
    for router in _model()["routers"]:
        for i in router["ifaces"] if router["name"] == device else []:
            if i["peer_ip"].split("/")[0] == peer_ip:
                return str(i["name"])
    return None


def group(events: list[Event]) -> list[list[Event]]:
    """Events on adjacent devices belong together: one group per connected part of the graph."""
    affected = topology_graph().subgraph({e.device for e in events})
    parts = sorted(nx.connected_components(affected), key=lambda part: (-len(part), sorted(part)))
    return [[e for e in events if e.device in part] for part in parts]
