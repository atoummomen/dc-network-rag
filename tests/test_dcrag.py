"""Ingestion, leakage, metadata filters and scoring. No model, no Qdrant server, no LLM."""

import json
import re
from pathlib import Path
from typing import Any

import pytest
from qdrant_client import QdrantClient, models

from dcrag import dense, ingest
from dcrag.config import CHUNKS, COLLECTION, MAX_TOKENS, OVERLAP_TOKENS
from evaluation.run import first_hit, score

RUN_ID = "20261221T205846Z-S02"
FRR_LOG = """2026/12/21 20:58:55 BGP: [XP8XW-X8QHC][EC 33554452] BGP OPEN receipt failed
2026/12/21 20:59:03 BGP: [N9HHH-F8H1M] %ADJCHANGE: neighbor 10.0.2.4(spine2) in vrf default Up
"""
# Spelled out here, not imported, so that a gap in the ingest guard cannot hide.
FORBIDDEN = re.compile(
    r"\bS0[1-6]R?\b|\d{8}T\d{6}Z|link_failure|bgp_remote_as_mismatch|mtu_mismatch|firewall_drop"
    r"|nat_missing|insufficient_evidence"
)


def words(text: str) -> list[tuple[int, int]]:
    """Stand-in tokenizer: one token per word."""
    return [m.span() for m in re.finditer(r"\S+", text)]


@pytest.fixture
def run_dir(tmp_path: Path) -> Path:
    path = tmp_path / RUN_ID
    path.mkdir()
    secret = json.dumps({"run_id": RUN_ID, "fault_type": "bgp_remote_as_mismatch"})
    for name in ("manifest.json", "injection.json", "readback_during_leaf3.txt", "notes.txt"):
        (path / name).write_text(secret)
    (path / "during_bgp_leaf3.json").write_text('{"peers": {"10.0.2.4": {"state": "Idle"}}}')
    (path / "during_nft_db1.txt").write_text("tcp dport 5432 drop")
    (path / "pre_ping_web1_api1.txt").write_text("3 packets transmitted")
    (path / "frr_leaf3.log").write_text(FRR_LOG)
    (path / "frr_leaf1.log").write_text("")
    (path / "inet1_requests.log").write_text("2026-12-21T20:58:46Z [] HTTP 200\n")
    return path


def test_ingest_reads_only_the_allowlist(run_dir: Path) -> None:
    chunks = list(ingest.chunk_run(run_dir, words))
    assert {(c["device"], c["source_file"]) for c in chunks} == {
        ("leaf3", "during_bgp_leaf3.json"),
        ("db1", "during_nft_db1.txt"),
        ("web1", "pre_ping_web1_api1.txt"),
        ("leaf3", "frr_leaf3.log"),
        ("inet1", "inet1_requests.log"),
    }


def test_timestamps_come_from_the_log_lines(run_dir: Path) -> None:
    times = {c["source_file"]: c["timestamp"] for c in ingest.chunk_run(run_dir, words)}
    assert times["frr_leaf3.log"] == "2026-12-21T20:58:55Z"
    assert times["inet1_requests.log"] == "2026-12-21T20:58:46Z"
    assert times["during_bgp_leaf3.json"] is None


def test_no_chunk_gives_the_scenario_away(run_dir: Path) -> None:
    lines = [json.dumps(c) for c in ingest.chunk_run(run_dir, words)]
    if CHUNKS.exists():  # the real index input, when it has been built
        lines += CHUNKS.read_text().splitlines()
    for line in lines:
        assert not FORBIDDEN.search(line), line[:300]


@pytest.mark.parametrize(
    "leak",
    ["see S05", "one\nS01 two", "S01R", "nat_missing", RUN_ID, "x_S01_y", "s03", "T02", "H01"]
    + ["remote_as_65009", "drop_tcp_5432", "flush_postrouting", "mtu_1400", "expected_answer"],
)
def test_ingest_stops_on_a_leak(run_dir: Path, leak: str) -> None:
    (run_dir / "during_config_leaf3.txt").write_text(f"description {leak}")
    with pytest.raises(ValueError, match="would leak"):
        list(ingest.chunk_run(run_dir, words))


def test_a_tab_before_a_number_is_not_a_leak(run_dir: Path) -> None:
    (run_dir / "during_config_leaf3.txt").write_text("hostname leaf3\n\t01 x\n")
    assert list(ingest.chunk_run(run_dir, words))


def test_incident_id_is_stable_and_opaque() -> None:
    assert ingest.incident_id(RUN_ID) == ingest.incident_id(RUN_ID)
    assert ingest.incident_id(RUN_ID) != ingest.incident_id("20261221T205846Z-S03")
    assert re.fullmatch(r"[0-9a-f]{12}", ingest.incident_id(RUN_ID))


def test_split_respects_size_and_overlap() -> None:
    header = "device leaf1\n"
    body = " ".join(f"w{i}" for i in range(1000))
    parts = list(ingest.split(header, body, words))
    assert all(p.startswith(header) and len(words(p)) + 2 <= MAX_TOKENS for p in parts)
    first, second = (p[len(header) :].split() for p in parts[:2])
    assert first[-OVERLAP_TOKENS:] == second[:OVERLAP_TOKENS]
    assert parts[-1].endswith("w999")


def test_a_header_that_leaves_no_room_is_an_error() -> None:
    header = "h " * (MAX_TOKENS - OVERLAP_TOKENS)
    with pytest.raises(ValueError, match="header"):
        list(ingest.split(header, "a b c", words))


def test_search_filters_on_incident_and_device(monkeypatch: pytest.MonkeyPatch) -> None:
    client = QdrantClient(":memory:")
    client.create_collection(
        COLLECTION, models.VectorParams(size=2, distance=models.Distance.COSINE)
    )
    payload = [{"incident_id": i, "device": d} for i in ("a", "b") for d in ("leaf1", "leaf2")]
    client.upload_collection(COLLECTION, vectors=[[1.0, 0.0]] * 4, payload=payload)
    monkeypatch.setattr(dense, "QdrantClient", lambda url: client)
    monkeypatch.setattr(dense, "embed_query", lambda text: [1.0, 0.0])
    assert len(dense.search("q", 10)) == 4
    assert {c["incident_id"] for c in dense.search("q", 10, incident_id="a")} == {"a"}
    assert dense.search("q", 10, "b", "leaf2") == [{"incident_id": "b", "device": "leaf2"}]


def test_hit_needs_device_and_source_file() -> None:
    question = {"device": "leaf3", "source_file": "during_bgp_leaf3.json"}
    results: list[dict[str, Any]] = [
        {"device": "leaf3", "source_file": "pre_bgp_leaf3.json"},
        {"device": "leaf2", "source_file": "during_bgp_leaf3.json"},
        {"device": "leaf3", "source_file": "during_bgp_leaf3.json"},
    ]
    assert first_hit(question, results) == 3
    assert first_hit(question, results[:2]) is None


def test_score_counts_misses_and_ranks_past_five() -> None:
    recall, mrr = score([1, 2, None, 10])
    assert recall == 0.5
    assert mrr == pytest.approx((1 + 0.5 + 0.1) / 4)
