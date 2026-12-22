"""BM25 over the chunk file, and Reciprocal Rank Fusion of two rankings."""

import re
from functools import cache
from typing import Any

from rank_bm25 import BM25Okapi

from dcrag.config import RRF_K
from dcrag.dense import filters, load_chunks

Chunk = dict[str, Any]


def tokenize(text: str) -> list[str]:
    """Lower-case words. Addresses and names such as 10.0.2.4 and remote-as stay whole."""
    return re.findall(r"\w+(?:[.\-/]\w+)*", text.lower())


@cache
def _index() -> tuple[list[Chunk], BM25Okapi]:
    chunks = load_chunks()
    return chunks, BM25Okapi([tokenize(c["text"]) for c in chunks])  # library defaults


def search(
    query: str, k: int, incident_id: str | None = None, device: str | None = None
) -> list[Chunk]:
    """The k best chunks that share a word with the query. Word weights come from all chunks."""
    chunks, bm25 = _index()
    wanted = filters(incident_id, device).items()
    scored = [
        (score, chunk)
        for score, chunk in zip(bm25.get_scores(tokenize(query)), chunks, strict=True)
        if score > 0 and all(chunk[key] == value for key, value in wanted)
    ]
    return [chunk for _, chunk in sorted(scored, key=lambda pair: -pair[0])[:k]]


def _scores(query: str, chunks: list[Chunk]) -> list[float]:
    scores = BM25Okapi([tokenize(c["text"]) for c in chunks]).get_scores(tokenize(query))
    return [float(s) for s in scores]


def best(query: str, chunks: list[Chunk]) -> Chunk:
    """The chunk that shares the most different words with the query, the first one on a tie.

    Not BM25: with two chunks, a word in one of them weighs zero and a word in both less than
    zero, so the worse chunk wins.
    """
    words = set(tokenize(query))
    return max(chunks, key=lambda c: len(words & set(tokenize(c["text"]))))


def rank(query: str, chunks: list[Chunk], k: int) -> list[Chunk]:
    """The k best chunks that match the query, with word weights from these chunks alone."""
    scores = _scores(query, chunks)
    order = sorted(range(len(chunks)), key=lambda i: -scores[i])
    return [chunks[i] for i in order if scores[i] > 0][:k]


def fuse(rankings: list[list[Chunk]]) -> list[Chunk]:
    """Reciprocal Rank Fusion: each ranking gives a chunk 1 / (RRF_K + rank)."""
    scores: dict[tuple[str, str, int], float] = {}
    by_key: dict[tuple[str, str, int], Chunk] = {}
    for ranking in rankings:
        for rank, chunk in enumerate(ranking, 1):
            key = (chunk["incident_id"], chunk["source_file"], chunk["part"])
            scores[key] = scores.get(key, 0.0) + 1 / (RRF_K + rank)
            by_key[key] = chunk
    return [by_key[key] for key in sorted(scores, key=lambda key: -scores[key])]
