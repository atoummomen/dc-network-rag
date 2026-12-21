"""Ask about one frozen incident. Usage: python -m dcrag.ask <incident_id> [question]"""

import sys

from dcrag.config import CORPUS, LLM_MODEL
from dcrag.diagnose import QUESTION, Answer, diagnose
from dcrag.events import EvidenceError
from dcrag.llm import Gemini, LLMError


def show(answer: Answer) -> str:
    final = answer.final
    lines = [f"decision: {final.decision}"]
    if answer.problem:
        lines.append(f"reason: the reply failed a check ({answer.problem}: {answer.detail})")
    if final.decision == "diagnose":
        where = f"{final.node} {final.interface}" if final.interface else final.node
        lines.append(f"cause: {final.fault_type} on {where}")
    lines += [f'citation: {c.chunk_id}: "{c.quote}"' for c in final.citations]
    return "\n".join(lines)


def main(argv: list[str]) -> int:
    incident = argv[1] if len(argv) > 1 else ""
    known = sorted(p.name for p in CORPUS.iterdir()) if CORPUS.exists() else []
    if incident not in known:
        print(f"unknown incident {incident!r}. Known: {', '.join(known)}", file=sys.stderr)
        return 2
    if not LLM_MODEL:
        print("no model is selected yet: set LLM_MODEL after make eval-dev", file=sys.stderr)
        return 2
    question = " ".join(argv[2:]).strip() or QUESTION
    try:
        print(show(diagnose(Gemini(), LLM_MODEL, incident, question)))
    except (LLMError, EvidenceError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
