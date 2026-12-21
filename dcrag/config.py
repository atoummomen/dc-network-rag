"""Every constant of the retrieval pipeline, in one place."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data" / "runs"
CHUNKS = ROOT / "data" / "index" / "chunks.jsonl"

MAX_TOKENS = 400  # per chunk, header and special tokens included
OVERLAP_TOKENS = 50

EMBED_MODEL = "BAAI/bge-small-en-v1.5"
EMBED_REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
EMBED_DIM = 384
# The model card's instruction for queries. Passages get none.
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

QDRANT_URL = "http://127.0.0.1:6333"
COLLECTION = "evidence"

RRF_K = 60  # Reciprocal Rank Fusion constant
