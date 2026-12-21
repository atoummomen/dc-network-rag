"""bge-small embeddings on CPU, from the model repository's own ONNX file at a pinned revision."""

from functools import cache

import numpy as np
import onnxruntime
from huggingface_hub import hf_hub_download
from tokenizers import Tokenizer

from dcrag.config import EMBED_MODEL, EMBED_REVISION, MAX_TOKENS, QUERY_PREFIX

BATCH = 16


def _file(name: str) -> str:
    return hf_hub_download(EMBED_MODEL, name, revision=EMBED_REVISION)


@cache
def _tokenizer() -> Tokenizer:
    tokenizer = Tokenizer.from_file(_file("tokenizer.json"))
    tokenizer.no_truncation()  # chunks are sized here, so nothing may be cut silently
    tokenizer.no_padding()
    return tokenizer


@cache
def _session() -> onnxruntime.InferenceSession:
    return onnxruntime.InferenceSession(
        _file("onnx/model.onnx"), providers=["CPUExecutionProvider"]
    )


def token_spans(text: str) -> list[tuple[int, int]]:
    offsets: list[tuple[int, int]] = _tokenizer().encode(text, add_special_tokens=False).offsets
    return offsets


def embed(texts: list[str]) -> list[list[float]]:
    """Normalised [CLS] vectors, as the model card prescribes."""
    vectors: list[list[float]] = []
    for i in range(0, len(texts), BATCH):
        encoded = [e.ids for e in _tokenizer().encode_batch(texts[i : i + BATCH])]
        width = max(map(len, encoded))
        if width > MAX_TOKENS:
            raise ValueError(f"text of {width} tokens is over the {MAX_TOKENS} token limit")
        ids = np.array([e + [0] * (width - len(e)) for e in encoded], dtype=np.int64)
        mask = np.array([[1] * len(e) + [0] * (width - len(e)) for e in encoded], dtype=np.int64)
        inputs = {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
        cls = _session().run(None, inputs)[0][:, 0]
        vectors += (cls / np.linalg.norm(cls, axis=1, keepdims=True)).tolist()
    return vectors


def embed_query(text: str) -> list[float]:
    return embed([QUERY_PREFIX + text])[0]
