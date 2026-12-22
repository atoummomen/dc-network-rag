"""Turn the device evidence of each run into chunks: data/runs/*/ to data/index/chunks.jsonl.

Only files on the allowlist are read. The run directory name becomes an opaque incident_id, and
a chunk that would still give the scenario away stops the ingest.
"""

import hashlib
import json
import re
from collections import Counter
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

from dcrag.config import CHUNKS, MAX_TOKENS, OVERLAP_TOKENS, RUNS

Spans = list[tuple[int, int]]  # character offsets of each token

DEVICE = r"(?P<device>spine[12]|leaf[123]|edge1|web1|api1|db1|inet1)"
ALLOWED = re.compile(
    rf"(?P<phase>pre|during|post)_(?P<kind>bgp|bfd|clock|config|interfaces|nft|ping)_{DEVICE}(_api1)?\.(json|txt)"
    rf"|(?P<log>frr)_(?P<router>spine[12]|leaf[123]|edge1)\.log"
    r"|(?P<requests>inet1)_requests\.log"
)
COMMANDS = {
    "bgp": "show bgp ipv4 unicast summary json",
    "bfd": "show bfd peers json",
    "clock": "date -u",
    "config": "show running-config",
    "interfaces": "ip link show",
    "nft": "nft list ruleset",
    "ping": "ping 10.10.20.11",
}
# Scenario IDs, run IDs, fault types and the injector's own words
LEAK = re.compile(
    r"(?<![A-Za-z0-9])[STH]0\d+R?(?![A-Za-z0-9])|\d{8}T\d{6}Z"
    r"|link_failure|bgp_remote_as_mismatch|mtu_mismatch|firewall_drop|nat_missing"
    r"|insufficient_evidence|remote_as_65009|mtu_1400|drop_tcp_5432|flush_postrouting"
    r"|injected_at|expected_answer",
    re.IGNORECASE,
)
TIME = re.compile(r"(\d{4})[-/](\d\d)[-/](\d\d)[T ](\d\d:\d\d:\d\d)")


def incident_id(run_id: str) -> str:
    return hashlib.sha256(run_id.encode()).hexdigest()[:12]


def describe(name: str) -> tuple[str, str] | None:
    """(device, header) of an evidence file, or None when it is not on the allowlist."""
    m = ALLOWED.fullmatch(name)
    if not m:
        return None
    if m["log"]:
        return m["router"], f"device {m['router']}, FRR log\n"
    if m["requests"]:
        return "inet1", "device inet1, HTTP request log\n"
    return m["device"], f"device {m['device']}, {m['phase']}, {COMMANDS[m['kind']]}\n"


def split(header: str, body: str, spans: Callable[[str], Spans]) -> Iterator[str]:
    """Windows of at most MAX_TOKENS, each starting with the header."""
    size = MAX_TOKENS - len(spans(header)) - 2  # the model adds [CLS] and [SEP]
    if size <= OVERLAP_TOKENS:
        raise ValueError("the header leaves no room for text in a chunk")
    tokens = spans(body)
    start = 0
    while start < len(tokens):
        window = tokens[start : start + size]
        yield header + body[window[0][0] : window[-1][1]]
        if start + size >= len(tokens):
            return
        start += size - OVERLAP_TOKENS


def log_time(text: str) -> str | None:
    """First log timestamp in the text, as UTC ISO 8601. Snapshots carry none."""
    m = TIME.search(text)
    return f"{m[1]}-{m[2]}-{m[3]}T{m[4]}Z" if m else None


def chunk_run(
    run_dir: Path,
    spans: Callable[[str], Spans],
    incident: str | None = None,
    live: bool = False,
) -> Iterator[dict[str, Any]]:
    """Chunks of one run directory. A corpus directory is already named by its incident ID.

    live: only what was known at the during snapshot. No post snapshots, no later log lines.
    """
    incident = incident or incident_id(run_dir.name)
    for path in sorted(run_dir.iterdir()):
        described = describe(path.name)
        if described is None or "_clock_" in path.name:  # a clock only dates the other snapshots
            continue
        if live and path.name.startswith("post_"):
            continue
        device, header = described
        body = path.read_text()
        if live and path.suffix == ".log":
            clock = (run_dir / f"during_clock_{device}.txt").read_text().strip()
            lines = body.splitlines(keepends=True)
            body = "".join(ln for ln in lines if (log_time(ln) or clock) <= clock)
        for part, text in enumerate(split(header, body, spans)):
            chunk = {
                "incident_id": incident,
                "device": device,
                "source_file": path.name,
                "part": part,
                "timestamp": log_time(text) if path.suffix == ".log" else None,
                "text": text,
            }
            leak = LEAK.search("\n".join(map(str, chunk.values())))
            if leak:
                raise ValueError(f"{path.name} would leak {leak[0]!r} into the index")
            yield chunk


def main() -> None:
    from dcrag.embed import token_spans

    CHUNKS.parent.mkdir(parents=True, exist_ok=True)
    counts: Counter[str] = Counter()
    with CHUNKS.open("w") as out:
        for run_dir in sorted(p for p in RUNS.iterdir() if p.is_dir()):
            for chunk in chunk_run(run_dir, token_spans):
                out.write(json.dumps(chunk) + "\n")
                counts[chunk["incident_id"]] += 1
    for incident, n in counts.items():
        print(f"incident {incident}: {n} chunks")
    print(f"total: {counts.total()} chunks from {len(counts)} runs")


if __name__ == "__main__":
    main()
