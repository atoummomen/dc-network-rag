"""Score retrieval on the gold questions: recall@5 and MRR.

The only reader of the incident-to-run mapping and of data/ground_truth, and it reads them after
retrieval. A hit is a chunk from the expected device AND the expected source file.
"""

import json
from collections import defaultdict
from pathlib import Path
from typing import Any

from dcrag import dense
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


def fault_types(questions: list[Question]) -> list[str]:
    """Fault type of each question's run. Fails when a question uses a run without ground truth."""
    run_ids = {incident_id(p.name): p.name for p in RUNS.iterdir()}
    paths: list[Path] = [TRUTH / f"{run_ids[q['incident_id']]}.json" for q in questions]
    return [json.loads(p.read_text())["fault_type"] for p in paths]


def main() -> None:
    questions = [json.loads(line) for line in QUESTIONS.read_text().splitlines()]
    ranks = [first_hit(q, dense.search(q["question"], DEPTH, q["incident_id"])) for q in questions]
    by_fault: dict[str, list[int | None]] = defaultdict(list)
    for q, rank, fault in zip(questions, ranks, fault_types(questions), strict=True):
        by_fault[fault].append(rank)
        print(f"{q['id']} rank {rank or '-':>3}  {q['device']}/{q['source_file']}")
    recall, mrr = score(ranks)
    print(f"\ndense, incident filter, {len(questions)} questions")
    print(f"recall@{TOP_K} {recall:.2f}  MRR {mrr:.3f}")
    for fault, group in sorted(by_fault.items()):
        print(f"  {fault}: recall@{TOP_K} {score(group)[0]:.2f} ({len(group)} questions)")


if __name__ == "__main__":
    main()
