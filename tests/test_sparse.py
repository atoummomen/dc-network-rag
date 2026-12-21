"""BM25 search and rank fusion on fixed chunks."""

from typing import Any

import pytest

from dcrag import sparse
from dcrag.config import RRF_K


def chunk(incident: str, device: str, text: str) -> dict[str, Any]:
    return {
        "incident_id": incident,
        "device": device,
        "source_file": f"during_config_{device}.txt",
        "part": 0,
        "text": text,
    }


A = chunk("a", "leaf3", "neighbor 10.0.2.4 remote-as 65009")
B = chunk("a", "leaf1", "neighbor 10.0.1.0 remote-as 65000")
C = chunk("b", "leaf3", "neighbor 10.0.2.4 remote-as 65000")
D = chunk("a", "db1", "tcp dport 5432 drop")
E = chunk("b", "db1", "table inet filter")


@pytest.fixture(autouse=True)
def corpus(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(sparse, "load_chunks", lambda: [A, B, C, D, E])
    sparse._index.cache_clear()


def test_tokenize_keeps_addresses_and_names_whole() -> None:
    assert sparse.tokenize("Neighbor 10.0.2.4 remote-as 65009?") == [
        "neighbor",
        "10.0.2.4",
        "remote-as",
        "65009",
    ]


def test_bm25_ranks_the_exact_match_first_and_drops_non_matches() -> None:
    found = sparse.search("10.0.2.4 65009", 10)
    assert found[0] == A
    assert D not in found and E not in found


def test_bm25_filters_on_incident_and_device() -> None:
    assert sparse.search("10.0.2.4", 10, incident_id="b") == [C]
    assert sparse.search("5432", 10, "a", "leaf3") == []


def test_fuse_adds_reciprocal_ranks() -> None:
    assert RRF_K == 60
    # B: 1/62 + 1/61 beats A: 1/61 alone and D: 1/62 alone.
    assert sparse.fuse([[A, B], [B, D]]) == [B, A, D]
