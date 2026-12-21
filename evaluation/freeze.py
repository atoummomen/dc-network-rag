"""Freeze the evidence of the dev and test sets into data/eval/corpus/<incident_id>/.

Only allowlisted device evidence is copied. Nothing is written if any file holds a .env value, a
scenario ID, a run ID or a fault type name. The answers go to data/eval/labels.json instead.
"""

import json
import shutil
from typing import Any

from dcrag.config import CORPUS, ROOT, RUNS
from dcrag.env import read_env
from dcrag.ingest import LEAK, describe, incident_id
from evaluation.run import TRUTH

SETS = ROOT / "data" / "sets"
LABELS = ROOT / "data" / "eval" / "labels.json"


def problem(name: str, text: str, secrets: list[str]) -> str | None:
    """Why a file must not be frozen. Never repeats a secret."""
    if any(secret in text for secret in secrets):
        return f"{name} holds a value from .env"
    leak = LEAK.search(f"{name}\n{text}")
    return f"{name} holds {leak[0]!r}" if leak else None


def replace_corpus(files: dict[tuple[str, str], str]) -> None:
    """Write the new corpus beside the old one, and swap them only when it is complete."""
    new = CORPUS.with_name(CORPUS.name + ".new")
    shutil.rmtree(new, ignore_errors=True)
    for (incident, name), text in files.items():
        (new / incident).mkdir(parents=True, exist_ok=True)
        (new / incident / name).write_text(text)
    if CORPUS.exists():
        shutil.rmtree(CORPUS)
    new.replace(CORPUS)


def main() -> None:
    secrets = [value for value in read_env().values() if value]
    if not secrets:
        raise SystemExit("no .env, so the files cannot be checked for its values")
    if not all((SETS / f"{name}.json").exists() for name in ("dev", "test")):
        raise SystemExit("run make run-all and make run-test first")
    files: dict[tuple[str, str], str] = {}
    labels: dict[str, dict[str, Any]] = {}
    for name in ("dev", "test"):
        for run_id in json.loads((SETS / f"{name}.json").read_text()):
            truth = json.loads((TRUTH / f"{run_id}.json").read_text())  # valid runs only have one
            incident = incident_id(run_id)
            labels[incident] = {
                "set": name,
                "fault_type": truth["fault_type"],
                "node": truth["root_cause"]["node"],
                "interface": truth["root_cause"]["interface"],
                "expected_answer": truth["expected_answer"],
            }
            for path in sorted((RUNS / run_id).iterdir()):
                if describe(path.name):
                    files[incident, path.name] = path.read_text()
    problems = [p for (_, n), text in files.items() if (p := problem(n, text, secrets))]
    if problems:
        raise SystemExit("not frozen:\n" + "\n".join(problems))
    replace_corpus(files)
    LABELS.write_text(json.dumps(labels, indent=2) + "\n")
    print(f"froze {len(files)} files of {len(labels)} incidents, no leaks found")


if __name__ == "__main__":
    main()
