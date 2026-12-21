"""Score the rule baseline and the LLM on a frozen set.

dev: compare the candidate models and print the best one. test: score the selected model once.
Labels are read only after every incident has its answer. replay: rebuild both tables from the saved
responses, without a key. Usage: python -m evaluation.diagnose dev|test|replay
"""

import json
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from statistics import median
from typing import Any

from dcrag.config import CORPUS, LLM_CANDIDATES, LLM_MODEL, ROOT
from dcrag.diagnose import Answer, diagnose
from dcrag.events import change_events
from dcrag.llm import Client, Gemini, LLMError, QuotaError, Replay
from dcrag.rules import diagnose_by_rules
from evaluation.freeze import LABELS

Label = dict[str, Any]
NOTES = ROOT / "docs" / "notes" / "p4.md"
HEADER_CELLS = 10  # "|" characters in a row of the result table


@dataclass(frozen=True)
class Report:
    """Counts over one set. Fault and node are counted on the incidents that have a fault."""

    total: int
    faults: int
    abstains: int  # incidents whose right answer is to abstain
    healthy: int
    fault_type: int
    node: int
    right: int  # top-1: fault type and node both right, or a right abstention
    abstained: int
    false_healthy: int
    invalid_json: int
    invalid_citation: int
    latency_s: float

    def row(self, name: str, uses_llm: bool) -> str:
        parsed = self.total - self.invalid_json
        return (
            "| "
            + " | ".join(
                [
                    name,
                    f"{self.fault_type}/{self.faults}",
                    f"{self.node}/{self.faults}",
                    f"{self.right}/{self.total}",
                    f"{self.abstained}/{self.abstains}",
                    f"{self.false_healthy}/{self.healthy}",
                    f"{parsed}/{self.total}" if uses_llm else "n/a",
                    f"{parsed - self.invalid_citation}/{parsed}" if uses_llm else "n/a",
                    f"{self.latency_s:.2f} s" if uses_llm else "under 0.1 s",
                ]
            )
            + " |"
        )


HEADER = (
    "| Method | Fault type | Node | Top-1 | Correct abstention | False diagnosis, healthy "
    "| Valid JSON | Valid citations | Median latency |\n" + "|---" * 9 + "|"
)


def score(answers: dict[str, Answer], labels: dict[str, Label]) -> Report:
    pairs = [(a, labels[i]) for i, a in answers.items()]
    faults = [(a.final, w) for a, w in pairs if w["expected_answer"] == "diagnose"]
    abstains = [(a.final, w) for a, w in pairs if w["expected_answer"] == "abstain"]
    healthy = [f for f, w in abstains if w["fault_type"] == "none"]
    abstained = sum(f.decision == "abstain" for f, _ in abstains)
    found = [(f, w) for f, w in faults if f.decision == "diagnose"]  # an abstain names no fault
    both = sum((f.fault_type, f.node) == (w["fault_type"], w["node"]) for f, w in found)
    return Report(
        total=len(pairs),
        faults=len(faults),
        abstains=len(abstains),
        healthy=len(healthy),
        fault_type=sum(f.fault_type == w["fault_type"] for f, w in found),
        node=sum(f.node == w["node"] for f, w in found),
        right=both + abstained,
        abstained=abstained,
        false_healthy=sum(f.decision == "diagnose" for f in healthy),
        invalid_json=sum(a.problem == "invalid_json" for a, _ in pairs),
        invalid_citation=sum(a.problem == "invalid_citation" for a, _ in pairs),
        latency_s=median(a.latency_s for a, _ in pairs),
    )


def ranking(report: Report) -> tuple[float, float, float, float]:
    """Best model first: JSON validity, citation validity, top-1 accuracy, latency."""
    parsed = report.total - report.invalid_json
    cited = (parsed - report.invalid_citation) / parsed if parsed else 0.0
    return -parsed / report.total, -cited, -report.right / report.total, report.latency_s


def answer_all(name: str, incidents: list[str], ask: Callable[[str], Answer]) -> dict[str, Answer]:
    """Ask about every incident, or as many as complete before an error. Quota stops the eval."""
    answers: dict[str, Answer] = {}
    for incident in incidents:
        try:
            answers[incident] = ask(incident)
        except LLMError as err:
            print(f"{name}: stopped after {len(answers)} of {len(incidents)} incidents: {err}")
            if isinstance(err, QuotaError):
                raise SystemExit(1) from None
            break
    return answers


def details(answers: dict[str, Answer], labels: dict[str, Label]) -> str:
    lines = []
    for incident, a in answers.items():
        f, w = a.final, labels[incident]
        got = (
            f"{f.fault_type} {f.node} {f.interface or ''}"
            if f.decision == "diagnose"
            else "abstain"
        )
        want = f"{w['fault_type']} {w['node'] or ''} {w['interface'] or ''}"
        note = f" ({a.problem}: {a.detail})" if a.problem else ""
        lines.append(
            f"  {incident} want {want.strip()} [{w['expected_answer']}], got {got.strip()}{note}"
        )
    return "\n".join(lines)


def evaluate(name: str, client: Client, models: tuple[str, ...]) -> dict[str, str]:
    """Print the answers and the table of one set. Returns the table row of each method."""
    # Only the set of each incident is used here. The answers are read after the predictions.
    incidents = [i for i, w in json.loads(LABELS.read_text()).items() if w["set"] == name]
    runs = {"rules": {i: Answer(diagnose_by_rules(change_events(CORPUS / i))) for i in incidents}}

    def run_model(model: str) -> dict[str, Answer]:
        return answer_all(model, incidents, lambda i: diagnose(client, model, i))

    with ThreadPoolExecutor() as pool:  # one thread per model
        for model, answers in zip(models, pool.map(run_model, models), strict=True):
            if len(answers) == len(incidents):
                runs[model] = answers

    labels = json.loads(LABELS.read_text())
    reports = {n: score(answers, labels) for n, answers in runs.items()}
    rows = {n: report.row(n, uses_llm=n != "rules") for n, report in reports.items()}
    for n, answers in runs.items():
        print(f"{n}\n{details(answers, labels)}\n")
    print(f"{name} set, {len(incidents)} incidents\n\n{HEADER}\n" + "\n".join(rows.values()))
    if len(models) > 1 and len(runs) > 1:
        print(f"\nbest model: {min(set(runs) - {'rules'}, key=lambda m: ranking(reports[m]))}")
    return rows


def replay() -> int:
    """Rebuild both tables from the saved responses and compare them with docs/notes/p4.md."""
    rebuilt = set(evaluate("dev", Replay(), LLM_CANDIDATES).values())
    print()
    rebuilt |= set(evaluate("test", Replay(), (LLM_MODEL,)).values())
    reported = {ln for ln in NOTES.read_text().splitlines() if ln.count("|") == HEADER_CELLS}
    reported -= set(HEADER.splitlines())
    if rebuilt != reported:
        print("\nREPLAY DIFFERS from docs/notes/p4.md:")
        print("\n".join(f"  {row}" for row in sorted(rebuilt ^ reported)))
        return 1
    print(f"\nREPLAY OK: all {len(rebuilt)} rows equal docs/notes/p4.md")
    return 0


def main(argv: list[str]) -> int:
    name = argv[1]
    if name == "replay":
        return replay()
    if name == "test" and not LLM_MODEL:
        print("no model is selected yet: set LLM_MODEL after make eval-dev")
        return 2
    client = Gemini()
    models = LLM_CANDIDATES if name == "dev" else (LLM_MODEL,)
    missing = set(models) - client.models()
    if missing:
        print(f"not offered by the endpoint: {sorted(missing)}")
        return 1
    if len(evaluate(name, client, models)) == 1:
        print("no model completed the set, so only the rules are scored")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
