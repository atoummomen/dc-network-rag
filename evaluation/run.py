"""Ablation on the gold questions: dense, BM25 and hybrid, with and without the device filter.

The only reader of the incident-to-run mapping and of data/ground_truth, and it reads them after
retrieval. A hit is a chunk from the expected device AND the expected source file.
"""

import json
from collections import defaultdict
from typing import Any

from dcrag import dense, sparse
from dcrag.config import ROOT, RUNS
from dcrag.ingest import incident_id

QUESTIONS = ROOT / "data" / "eval" / "questions.jsonl"
TRUTH = ROOT / "data" / "ground_truth"
TOP_K = 5
DEPTH = 50  # how far down the ranking MRR looks

Question = dict[str, Any]


def first_hit(question: Question, results: list[dict[str, Any]]) -> int | None:
    """Rank, from 1, of the first chunk with the expected device and source file."""
    for rank, chunk in enumerate(results, 1):
        if (chunk["device"], chunk["source_file"]) == (question["device"], question["source_file"]):
            return rank
    return None


def score(ranks: list[int | None]) -> tuple[float, float]:
    """(recall@TOP_K, MRR)."""
    recall = sum(r is not None and r <= TOP_K for r in ranks) / len(ranks)
    mrr = sum(1 / r for r in ranks if r) / len(ranks)
    return recall, mrr


def check_valid(questions: list[Question]) -> None:
    """Fail when a question uses a run without ground truth, that is, an invalid run."""
    run_ids = {incident_id(p.name): p.name for p in RUNS.iterdir()}
    for q in questions:
        truth = json.loads((TRUTH / f"{run_ids[q['incident_id']]}.json").read_text())
        if truth["expected_answer"] != "diagnose":
            raise ValueError(f"{q['id']} uses a run whose right answer is to abstain")


def retrieve(question: Question, device: str | None) -> dict[str, list[dict[str, Any]]]:
    """The first DEPTH results of each method. Hybrid fuses the other two."""
    args = (question["question"], DEPTH, question["incident_id"], device)
    found = {"dense": dense.search(*args), "BM25": sparse.search(*args)}
    return found | {"hybrid": sparse.fuse(list(found.values()))[:DEPTH]}


def main() -> None:
    questions = [json.loads(line) for line in QUESTIONS.read_text().splitlines()]
    ranks: dict[tuple[str, str], list[int | None]] = defaultdict(list)
    for q in questions:
        # The device filter uses the expected device, so its rows assume a perfect device guess.
        for label, device in (("no", None), ("yes", q["device"])):
            for method, results in retrieve(q, device).items():
                ranks[method, label].append(first_hit(q, results))
    check_valid(questions)

    print("Rank of the first hit (- is none in the first 50):")
    print("id   " + "".join(f"{m + ('+dev' if d == 'yes' else ''):>12}" for m, d in ranks))
    for i, q in enumerate(questions):
        print(f"{q['id']}  " + "".join(f"{r[i] or '-':>12}" for r in ranks.values()))
    print(f"\n{len(questions)} questions, incident filter always on\n")
    print(f"| Method | Device filter | recall@{TOP_K} | MRR |\n|---|---|---|---|")
    for (method, label), group in sorted(ranks.items(), key=lambda item: item[0][1]):
        recall, mrr = score(group)
        print(f"| {method} | {label} | {recall:.2f} | {mrr:.3f} |")


if __name__ == "__main__":
    main()
