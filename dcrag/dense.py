"""Dense store: index the chunks in Qdrant, and search them with metadata filters."""

import json
from typing import Any

from qdrant_client import QdrantClient, models

from dcrag.config import CHUNKS, COLLECTION, EMBED_DIM, QDRANT_URL
from dcrag.embed import embed, embed_query


def load_chunks() -> list[dict[str, Any]]:
    return [json.loads(line) for line in CHUNKS.read_text().splitlines()]


def filters(incident_id: str | None, device: str | None) -> dict[str, str]:
    """The metadata a chunk must match, without the filters that are not set."""
    wanted = {"incident_id": incident_id, "device": device}
    return {k: v for k, v in wanted.items() if v is not None}


def search(
    query: str, k: int, incident_id: str | None = None, device: str | None = None
) -> list[dict[str, Any]]:
    """The k nearest chunks, best first."""
    must: list[Any] = [
        models.FieldCondition(key=key, match=models.MatchValue(value=value))
        for key, value in filters(incident_id, device).items()
    ]
    found = QdrantClient(QDRANT_URL).query_points(
        COLLECTION, query=embed_query(query), query_filter=models.Filter(must=must), limit=k
    )
    return [p.payload for p in found.points if p.payload]


def main() -> None:
    """Rebuild the collection from the chunk file."""
    chunks = load_chunks()
    vectors = embed([c["text"] for c in chunks])
    client = QdrantClient(QDRANT_URL)
    if client.collection_exists(COLLECTION):
        client.delete_collection(COLLECTION)
    client.create_collection(
        COLLECTION,
        vectors_config=models.VectorParams(size=EMBED_DIM, distance=models.Distance.COSINE),
    )
    client.upload_collection(COLLECTION, vectors=vectors, payload=chunks, wait=True)
    print(f"indexed {client.count(COLLECTION).count} chunks in {COLLECTION}")


if __name__ == "__main__":
    main()
