"""Score the rule baseline and the LLM on a frozen set.

dev: compare the candidate models and print the best one. test: score the selected model once.
Labels are read only after every incident has its answer. replay: rebuild the tables of the P4 system
and of the current code from the saved responses, without a key. Usage: python -m evaluation.diagnose dev|test|replay
"""

import json
import sys
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from statistics import median
from typing import Any

from dcrag.config import CORPUS, LLM_CANDIDATES, LLM_MODEL, RESPONSES, ROOT
from dcrag.diagnose import ABSTAIN, Answer, diagnose, incident_chunks, validate
from dcrag.events import change_events
from dcrag.llm import Client, Gemini, LLMError, QuotaError, _cache_path, read_saved
from dcrag.rules import diagnose_by_rules
from evaluation.freeze import LABELS

Label = dict[str, Any]
P4_INPUTS = ROOT / "data" / "eval" / "p4_inputs.json"  # which chunks each published answer had
DOCUMENTS = (ROOT / "README.md", ROOT / "docs" / "notes" / "p6.md")


@dataclass(frozen=True)
class Report:
    """Counts over one set. Fault, node and interface are counted on the incidents with a fault."""

    total: int
    faults: int
    abstains: int  # incidents whose right answer is to abstain
    healthy: int
    fault_type: int
    node: int
    interface: int
    right: int  # top-1: fault type and node both right, or a right abstention
    abstained: int
    false_healthy: int
    invalid_json: int
    invalid_citation: int
    diagnoses: int  # replies that named a cause, before the citation check
    latency_s: float

    def row(self, name: str, uses_llm: bool) -> str:
        return (
            "| "
            + " | ".join(
                [
                    name,
                    f"{self.fault_type}/{self.faults}",
                    f"{self.node}/{self.faults}",
                    f"{self.interface}/{self.faults}",
                    f"{self.right}/{self.total}",
                    f"{self.abstained}/{self.abstains}",
                    f"{self.false_healthy}/{self.healthy}",
                    f"{self.total - self.invalid_json}/{self.total}" if uses_llm else "n/a",
                    f"{self.diagnoses - self.invalid_citation}/{self.diagnoses}"
                    if uses_llm
                    else "n/a",
                    f"{self.latency_s:.2f} s" if uses_llm else "n/a",
                ]
            )
            + " |"
        )


HEADER = (
    "| Method | Fault type | Node | Interface | Top-1 | Correct abstention "
    "| False diagnosis, healthy | Valid JSON | Valid citations | Median latency |\n"
    + "|---" * 10
    + "|"
)
FLOOR = "always abstain"  # what a system that never answers would score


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
        interface=sum(f.interface == w["interface"] and f.node == w["node"] for f, w in found),
        right=both + abstained,
        abstained=abstained,
        false_healthy=sum(f.decision == "diagnose" for f in healthy),
        invalid_json=sum(a.problem == "invalid_json" for a, _ in pairs),
        invalid_citation=sum(a.named_cause and a.problem == "invalid_citation" for a, _ in pairs),
        diagnoses=sum(a.named_cause for a, _ in pairs),
        latency_s=median(a.latency_s for a, _ in pairs),
    )


def ranking(report: Report) -> tuple[float, float, float, float]:
    """Best model first: JSON validity, citation validity, top-1 accuracy, latency."""
    parsed = report.total - report.invalid_json
    given = report.diagnoses
    cited = (given - report.invalid_citation) / given if given else 0.0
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


def incidents_of(name: str) -> list[str]:
    return [i for i, w in json.loads(LABELS.read_text()).items() if w["set"] == name]


def table(name: str, runs: dict[str, dict[str, Answer]]) -> str:
    """Print every answer of a set, and return its table with the rules and the floor."""
    incidents = incidents_of(name)
    baselines = {
        FLOOR: {i: Answer(ABSTAIN) for i in incidents},
        "rules": {i: Answer(diagnose_by_rules(change_events(CORPUS / i))) for i in incidents},
    }
    labels = json.loads(LABELS.read_text())  # only now, after every prediction
    rows = []
    for method, answers in (baselines | runs).items():
        rows.append(score(answers, labels).row(method, uses_llm=method in runs))
        if method != FLOOR:
            print(f"{method}\n{details(answers, labels)}\n")
    print(f"{name} set, {len(incidents)} incidents\n")
    text = "\n".join([HEADER, *rows])
    print(text)
    return text


def evaluate(name: str, client: Client, models: tuple[str, ...]) -> int:
    """Ask the models about one set. Returns how many of them completed it."""
    incidents = incidents_of(name)

    def run_model(model: str) -> dict[str, Answer]:
        return answer_all(model, incidents, lambda i: diagnose(client, model, i))

    with ThreadPoolExecutor() as pool:  # one thread per model
        done = dict(zip(models, pool.map(run_model, models), strict=True))
    complete = {m: answers for m, answers in done.items() if len(answers) == len(incidents)}
    table(name, complete)
    if len(complete) > 1:
        labels = json.loads(LABELS.read_text())
        print(f"\nbest model: {min(complete, key=lambda m: ranking(score(complete[m], labels)))}")
    return len(complete)


def saved_answer(model: str, incident: str, saved: dict[str, Any]) -> Answer:
    """A published P4 answer, checked against the chunks that the model was given then."""
    known = {c["chunk_id"]: c for c in incident_chunks(incident, live=False)}
    reply = read_saved(RESPONSES / model / saved["response"])
    return validate(reply["content"], [known[c] for c in saved["chunks"]], reply["latency_s"])


class Saved:
    """Answers the requests of the current code from the saved responses, never from the network."""

    def complete(self, body: dict[str, Any], incident: str) -> dict[str, Any]:
        path = _cache_path(body, incident)
        if not path.exists():
            raise SystemExit(f"{path.name} is not saved: the prompt changed since the last eval")
        return read_saved(path)


def section(document: str, heading: str) -> str:
    """The text under a heading, up to the next one."""
    return document.partition(f"\n### {heading}\n")[2].partition("\n#")[0]


def replay() -> int:
    """Rebuild the published tables from the saved answers, and check every document."""
    inputs = json.loads(P4_INPUTS.read_text())
    wrong = []
    for name, title in (("test", "test set"), ("dev", "development set")):
        incidents = incidents_of(name)
        p4 = {
            model: {i: saved_answer(model, i, saved[i]) for i in incidents}
            for model, saved in inputs.items()
            if set(incidents) <= set(saved)
        }
        models = LLM_CANDIDATES if name == "dev" else (LLM_MODEL,)
        current = {m: {i: diagnose(Saved(), m, i) for i in incidents} for m in models}
        for system, runs in (("P4 system", p4), ("Current code", current)):
            heading = f"{system}: {title}"
            print(f"== {heading}\n")
            text = table(name, runs)
            print()
            for path in DOCUMENTS:
                lines = section(path.read_text(), heading).splitlines()
                if [ln for ln in lines if ln[:1] == "|"] != text.splitlines():
                    wrong.append(f"{path.name}, {heading}")
    if wrong:
        print("REPLAY DIFFERS from " + "; ".join(wrong))
        return 1
    print(f"REPLAY OK: all four tables equal {' and '.join(p.name for p in DOCUMENTS)}")
    return 0


def main(argv: list[str]) -> int:
    name = argv[1] if len(argv) == 2 else ""
    if name == "replay":
        return replay()
    if name not in ("dev", "test"):
        print("usage: python -m evaluation.diagnose dev|test|replay", file=sys.stderr)
        return 2
    client = Gemini()
    models = LLM_CANDIDATES if name == "dev" else (LLM_MODEL,)
    try:
        missing = set(models) - client.models()
    except LLMError as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    if missing:
        print(f"not offered by the endpoint: {sorted(missing)}")
        return 1
    return 0 if evaluate(name, client, models) else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
