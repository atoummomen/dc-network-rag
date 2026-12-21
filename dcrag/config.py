"""Every constant of the retrieval pipeline, in one place."""

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data" / "runs"
CHUNKS = ROOT / "data" / "index" / "chunks.jsonl"
CORPUS = ROOT / "data" / "eval" / "corpus"  # frozen evidence, one directory per incident

MAX_TOKENS = 400  # per chunk, header and special tokens included
OVERLAP_TOKENS = 50

EMBED_MODEL = "BAAI/bge-small-en-v1.5"
EMBED_REVISION = "5c38ec7c405ec4b44b94cc5a9bb96e735b38267a"
EMBED_DIM = 384
# tokenizer.json of that revision, unchanged (MIT), so that chunking needs no download.
TOKENIZER = ROOT / "dcrag" / "assets" / "bge-small-en-v1.5-tokenizer.json"
# The model card's instruction for queries. Passages get none.
QUERY_PREFIX = "Represent this sentence for searching relevant passages: "

QDRANT_URL = "http://127.0.0.1:6333"
COLLECTION = "evidence"

RRF_K = 60  # Reciprocal Rank Fusion constant

# LLM: Gemini through its OpenAI-compatible endpoint (LLM_BASE_URL and LLM_API_KEY in .env).
LLM_CANDIDATES = ("gemini-3.8-flash", "gemini-3.5-flash-lite", "gemini-3.1-flash-lite")
LLM_MODEL = "gemini-3.5-flash-lite"  # selected on the dev set, see docs/PLAN.md "P4"
RESPONSES = ROOT / "data" / "eval" / "responses"
CONTEXT_CHUNKS = 10
RETRIES = 6  # HTTP 429, 5xx and timeouts; waits 2, 4, 8, 16, 32 s
