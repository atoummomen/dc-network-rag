"""What decides a published number or keeps an answer out of the evidence: citations, scoring,
rules, the leak guard and the freeze."""

import json
from pathlib import Path
from typing import Any

import pytest

from dcrag import ingest, sparse
from dcrag.diagnose import ABSTAIN, Answer, Diagnosis, validate
from dcrag.events import Event
from dcrag.rules import diagnose_by_rules
from evaluation import freeze
from evaluation import run as retrieval
from evaluation.diagnose import ranking, score

CHUNK = {
    "chunk_id": "during_nft_db1.txt#0",
    "device": "db1",
    "text": "device db1, during\nTCP dport 5432 drop",
}


def reply(*quotes: str) -> str:
    cited = [{"chunk_id": CHUNK["chunk_id"], "quote": q} for q in quotes]
    found = {"decision": "diagnose", "fault_type": "firewall_drop", "node": "db1"}
    return json.dumps({**found, "citations": cited})


def test_every_citation_must_hold_exactly() -> None:
    good, bad = "TCP dport 5432 drop", "TCP dport 5432 accept"
    assert validate(reply(good), [CHUNK]).problem is None
    for quotes in ((good, bad), (bad, good), (good.lower(),)):
        assert validate(reply(*quotes), [CHUNK]).problem == "invalid_citation"


def test_a_space_between_interfaces_does_not_cost_the_answer() -> None:
    text = "device leaf1, during\nmtu 1400"
    chunk = {"chunk_id": "x#0", "device": "leaf1", "text": text}
    found = {"decision": "diagnose", "fault_type": "mtu_mismatch", "node": "leaf1"}
    cited = [{"chunk_id": "x#0", "quote": "mtu 1400"}]
    raw = json.dumps({**found, "interface": "eth1, eth2", "citations": cited})
    assert validate(raw, [chunk]).final.interface == "eth1,eth2"


def test_an_abstain_with_a_bad_quote_is_not_a_diagnosis() -> None:
    cited = [{"chunk_id": "nope", "quote": "made up"}]
    given = validate(json.dumps({"decision": "abstain", "citations": cited}), [CHUNK])
    assert given.problem == "invalid_citation"
    assert score({"a": given}, {"a": label("none", None)}).diagnoses == 0


def answer(fault: str | None, node: str = "leaf1", problem: str | None = None) -> Answer:
    if fault is None:
        named = problem == "invalid_citation"
        return Answer(ABSTAIN, problem=problem, latency_s=1, named_cause=named)
    found = {"decision": "diagnose", "fault_type": fault, "node": node}
    return Answer(Diagnosis.model_validate(found), latency_s=1, named_cause=True)


def label(fault: str, node: str | None = "leaf1") -> dict[str, Any]:
    expected = "abstain" if node is None else "diagnose"
    return {"fault_type": fault, "node": node, "interface": None, "expected_answer": expected}


def test_citations_are_counted_over_diagnoses_only() -> None:
    labels = {"a": label("mtu_mismatch"), "b": label("nat_missing"), "c": label("none", None)}
    given = {"a": answer("mtu_mismatch"), "b": answer(None, problem="invalid_citation")}
    r = score({**given, "c": answer(None)}, labels)
    assert (r.diagnoses, r.invalid_citation) == (2, 1)
    assert "| 3/3 | 1/2 |" in r.row("m", uses_llm=True)


def test_the_better_model_ranks_first() -> None:
    labels = {"a": label("mtu_mismatch"), "b": label("nat_missing")}
    good = score({"a": answer("mtu_mismatch"), "b": answer("nat_missing")}, labels)
    worse = score({"a": answer("mtu_mismatch"), "b": answer("mtu_mismatch")}, labels)
    broken = score({"a": answer(None, problem="invalid_json"), "b": answer("nat_missing")}, labels)
    assert ranking(good) < ranking(worse) < ranking(broken)


def test_recall_counts_rank_five_and_not_six() -> None:
    recall, mrr = retrieval.score([5, 6])
    assert recall == 0.5 and mrr == pytest.approx((1 / 5 + 1 / 6) / 2)
    assert retrieval.DEPTH == 50


def test_fuse_keeps_two_parts_of_one_file_apart() -> None:
    one, two = ({"incident_id": "i", "source_file": "f", "part": n} for n in (0, 1))
    assert sparse.fuse([[one, two]]) == [one, two]


def event(kind: str, subject: str, before: str, after: str, device: str = "leaf1") -> Event:
    return Event("t", device, "f", kind, subject, before, after)


@pytest.mark.parametrize(
    "harmless",
    [
        event("nft", "tcp dport 5432 drop", "present", "absent"),
        event("nft", 'oifname "eth3" masquerade', "absent", "present"),
        event("config", "neighbor 10.0.1.0 remote-as 65009", "present", "absent"),
        event("link", "eth1", "admin down", "up"),
        event("bgp", "10.0.1.0", "Established", "Idle"),
    ],
)
def test_a_repair_or_an_effect_is_not_a_cause(harmless: Event) -> None:
    assert diagnose_by_rules([harmless]) == ABSTAIN


def test_interfaces_of_another_device_are_not_named() -> None:
    events = [event("mtu", "eth1", "9500", "1400"), event("mtu", "eth2", "9500", "1400", "leaf2")]
    assert diagnose_by_rules(events).interface == "eth1"


@pytest.mark.parametrize(
    "word",
    [
        "link_failure",
        "bgp_remote_as_mismatch",
        "mtu_mismatch",
        "firewall_drop",
        "nat_missing",
        "insufficient_evidence",
    ],
)
def test_every_fault_name_is_a_leak(word: str) -> None:
    assert ingest.LEAK.search(f"x {word} y")


@pytest.mark.parametrize(
    "name",
    [
        "readback_during_leaf3.txt",
        "manifest.json",
        "injection.json",
        "calibration.json",
        "during_config_leaf3.txt.bak",
        "x_during_config_leaf3.txt",
    ],
)
def test_only_exact_evidence_names_are_read(name: str) -> None:
    assert ingest.describe(name) is None


def test_two_runs_of_a_scenario_have_different_ids() -> None:
    ids = {ingest.incident_id(f"20261221T21000{n}Z-S02") for n in range(9)}
    assert len(ids) == 9 and not any("S02" in i for i in ids)


@pytest.fixture
def frozen(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    """One dev run and one test run, an older corpus, and the paths of freeze pointed at them."""
    for name, run_id in (("dev", "R-dev"), ("test", "R-test")):
        run_dir = tmp_path / "runs" / run_id
        run_dir.mkdir(parents=True)
        (run_dir / "during_config_leaf1.txt").write_text("hostname leaf1\n")
        (run_dir / "manifest.json").write_text('{"fault_type": "link_failure"}')
        cause = {"node": "leaf1", "interface": "eth1"}
        truth = {"fault_type": "link_failure", "root_cause": cause, "expected_answer": "diagnose"}
        for folder, file, content in (("truth", run_id, truth), ("sets", name, [run_id])):
            (tmp_path / folder).mkdir(exist_ok=True)
            (tmp_path / folder / f"{file}.json").write_text(json.dumps(content))
    (tmp_path / "corpus" / "old").mkdir(parents=True)
    (tmp_path / "labels.json").write_text("old labels")
    for name, path in {
        "RUNS": "runs",
        "TRUTH": "truth",
        "SETS": "sets",
        "CORPUS": "corpus",
    }.items():
        monkeypatch.setattr(freeze, name, tmp_path / path)
    monkeypatch.setattr(freeze, "LABELS", tmp_path / "labels.json")
    monkeypatch.setattr(freeze, "read_env", lambda: {"DB_PASSWORD": "hunter2"})
    return tmp_path


def test_freeze_copies_only_evidence_and_replaces_the_old_corpus(frozen: Path) -> None:
    freeze.main()
    files = [p.relative_to(frozen / "corpus") for p in (frozen / "corpus").rglob("*.*")]
    ids = {ingest.incident_id("R-dev"), ingest.incident_id("R-test")}
    assert {(p.parent.name, p.name) for p in files} == {(i, "during_config_leaf1.txt") for i in ids}
    assert not (frozen / "corpus" / "old").exists()
    assert {w["set"] for w in json.loads((frozen / "labels.json").read_text()).values()} == {
        "dev",
        "test",
    }


@pytest.mark.parametrize("leak", ["hunter2", "link_failure", "S03"])
def test_freeze_writes_nothing_when_a_file_leaks(frozen: Path, leak: str) -> None:
    (frozen / "runs" / "R-test" / "during_config_leaf1.txt").write_text(f"description {leak}\n")
    with pytest.raises(SystemExit) as stop:
        freeze.main()
    assert "hunter2" not in str(stop.value)
    assert (frozen / "corpus" / "old").exists()
    assert (frozen / "labels.json").read_text() == "old labels"
