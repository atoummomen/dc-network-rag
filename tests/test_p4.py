"""Change events, rules, grounded answers, the LLM client and scoring. Fake clients only."""

import json
import shutil
import subprocess
import sys
import time
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

from dcrag import diagnose, env, llm, sparse
from dcrag.ask import show
from dcrag.config import CORPUS, RETRIES, ROOT
from dcrag.diagnose import ABSTAIN, Answer, Diagnosis, request, validate
from dcrag.events import Event, EvidenceError, change_events, group, interface_to
from dcrag.ingest import LEAK, log_time
from dcrag.rules import diagnose_by_rules
from evaluation import freeze
from evaluation.diagnose import DOCUMENTS, answer_all, ranking, replay, score
from evaluation.freeze import LABELS

IP_LINK = """2: eth0@if9: <BROADCAST,MULTICAST,UP,LOWER_UP> mtu 1500 qdisc noqueue state UP
3: eth1@if10: <{flags}> mtu {mtu} qdisc noqueue state X
"""
LABELS_NOW = json.loads(LABELS.read_text())
UP = "BROADCAST,MULTICAST,UP,LOWER_UP"
NFT = "chain input {\n\ttcp dport 5432 ip saddr 10.10.20.11 accept\n\ttcp dport 5432 drop\n}\n"


def write(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    for name, text in files.items():
        (root / name).write_text(text)
    return root


@pytest.fixture
def incident(tmp_path: Path) -> Path:
    """leaf3 fails with a wrong remote AS; spine2 sees the session close."""

    def bgp(peer: str, state: str) -> str:
        return json.dumps({"peers": {peer: {"state": state}}})

    return write(
        tmp_path / "inc",
        {
            "during_clock_leaf3.txt": "2026-12-21T10:00:10Z\n",
            "during_clock_spine2.txt": "2026-12-21T10:00:11Z\n",
            "during_clock_inet1.txt": "2026-12-21T10:00:12Z\n",
            "pre_config_leaf3.txt": " neighbor 10.0.2.4 remote-as 65000\n neighbor 10.0.2.4 bfd\n",
            "during_config_leaf3.txt": " neighbor 10.0.2.4 remote-as 65009\n neighbor 10.0.2.4 bfd\n",
            "pre_bgp_leaf3.json": bgp("10.0.2.4", "Established"),
            "during_bgp_leaf3.json": bgp("10.0.2.4", "Idle"),
            "pre_bgp_spine2.json": bgp("10.0.2.5", "Established"),
            "during_bgp_spine2.json": bgp("10.0.2.5", "Idle"),
            "frr_leaf3.log": "2026/12/21 10:00:02 BGP: [A-B] %ADJCHANGE: neighbor 10.0.2.4 Down\n"
            "2026/12/21 10:00:20 BGP: [A-B] %ADJCHANGE: neighbor 10.0.2.4 Up\n",
            "inet1_requests.log": "2026-12-21T10:00:01Z [] HTTP 200\n2026-12-21T10:00:05Z  HTTP 000\n"
            "2026-12-21T10:00:30Z [] HTTP 200\n",
        },
    )


def test_events_carry_time_device_and_change(incident: Path) -> None:
    events = change_events(incident)
    assert [(e.time[-3:-1], e.device, e.kind, e.after) for e in events] == [
        ("02", "leaf3", "log", ""),  # the log line after the during snapshot is left out
        ("05", "inet1", "http", "000"),
        ("10", "leaf3", "bgp", "Idle"),
        ("10", "leaf3", "config", "absent"),
        ("10", "leaf3", "config", "present"),
        ("11", "spine2", "bgp", "Idle"),
    ]


def test_events_group_by_adjacent_devices(incident: Path) -> None:
    parts = [sorted({e.device for e in g}) for g in group(change_events(incident))]
    assert parts == [["leaf3", "spine2"], ["inet1"]]


@pytest.mark.parametrize(
    ("name", "text"),
    [
        ("during_config_leaf3.txt", ""),
        ("pre_config_leaf3.txt", "ERROR rc=1: No such container"),
        ("during_bgp_leaf3.json", "{}"),
        ("during_bgp_leaf3.json", "ERROR rc=1"),
        ("during_clock_leaf3.txt", ""),
        ("pre_bgp_spine2.json", ""),
    ],
)
def test_broken_evidence_is_an_error_not_a_diagnosis(incident: Path, name: str, text: str) -> None:
    (incident / name).write_text(text)
    with pytest.raises(EvidenceError, match=name):
        change_events(incident)


def test_a_device_without_a_clock_is_an_error(incident: Path) -> None:
    (incident / "during_clock_leaf3.txt").unlink()
    with pytest.raises(EvidenceError, match="leaf3"):
        change_events(incident)


def test_bytes_that_are_not_utf8_are_an_error(incident: Path) -> None:
    (incident / "frr_leaf3.log").write_bytes(b"2026/12/21 10:00:02 \xff\n")
    with pytest.raises(EvidenceError, match="frr_leaf3.log"):
        change_events(incident)


def test_unchanged_snapshots_give_no_events(tmp_path: Path) -> None:
    same = IP_LINK.format(flags=UP, mtu=9500)
    root = write(
        tmp_path,
        {
            "during_clock_leaf1.txt": "2026-12-21T10:00:10Z",
            "pre_interfaces_leaf1.txt": same,
            "during_interfaces_leaf1.txt": same,
        },
    )
    assert change_events(root) == []
    assert diagnose_by_rules([]) == ABSTAIN


@pytest.mark.parametrize(
    ("kind", "before", "during", "wanted"),
    [
        (
            "interfaces",
            IP_LINK.format(flags=UP, mtu=9500),
            IP_LINK.format(flags="BROADCAST,MULTICAST", mtu=9500),
            ("link_failure", "eth1"),
        ),
        (  # a lost carrier alone is an effect: the far end is unknown
            "interfaces",
            IP_LINK.format(flags=UP, mtu=9500),
            IP_LINK.format(flags="NO-CARRIER,BROADCAST,MULTICAST,UP", mtu=9500),
            (None, None),
        ),
        (
            "interfaces",
            IP_LINK.format(flags=UP, mtu=9500),
            IP_LINK.format(flags=UP, mtu=1400),
            ("mtu_mismatch", "eth1"),
        ),
        (
            "config",
            "neighbor 10.0.2.4 remote-as 65000\n",
            "neighbor 10.0.2.4 remote-as 65009\n",
            ("bgp_remote_as_mismatch", "eth2"),
        ),
        ("nft", NFT, NFT.replace("{\n", "{\n\ttcp dport 5432 drop\n", 1), ("firewall_drop", None)),
        (
            "nft",
            'chain x {\n}\noifname "eth3" masquerade\n',
            "chain x {\n}\n",
            ("nat_missing", None),
        ),
    ],
)
def test_rules(
    tmp_path: Path, kind: str, before: str, during: str, wanted: tuple[str | None, str | None]
) -> None:
    root = write(
        tmp_path,
        {
            "during_clock_leaf3.txt": "2026-12-21T10:00:10Z",
            f"pre_{kind}_leaf3.txt": before,
            f"during_{kind}_leaf3.txt": during,
        },
    )
    found = diagnose_by_rules(change_events(root))
    assert (found.fault_type, found.interface) == wanted
    assert found.node == ("leaf3" if wanted[0] else None)


def test_interface_to_uses_the_topology() -> None:
    assert interface_to("leaf3", "10.0.2.4") == "eth2"
    assert interface_to("leaf3", "10.9.9.9") is None


# Grounded answers

HEADER = "device db1, during, nft list ruleset\n"
CHUNKS = [
    {
        "chunk_id": "during_nft_db1.txt#0",
        "device": "db1",
        "source_file": "during_nft_db1.txt",
        "text": HEADER + "tcp dport 5432 drop\nother",
    },
    {
        "chunk_id": "frr_leaf1.log#0",
        "device": "leaf1",
        "source_file": "frr_leaf1.log",
        "text": "device leaf1, FRR log\nneighbor 10.0.1.0 Down",
    },
]


def reply(**changes: Any) -> str:
    base = {
        "decision": "diagnose",
        "fault_type": "firewall_drop",
        "node": "db1",
        "interface": None,
        "citations": [{"chunk_id": "during_nft_db1.txt#0", "quote": "dport 5432 drop"}],
    }
    return json.dumps(base | changes)


def cite(chunk_id: str, quote: str) -> list[dict[str, str]]:
    return [{"chunk_id": chunk_id, "quote": quote}]


def test_a_grounded_reply_is_kept() -> None:
    answer = validate(reply(), CHUNKS)
    assert answer.problem is None and answer.final.node == "db1"


@pytest.mark.parametrize(
    ("raw", "problem"),
    [
        ("not json", "invalid_json"),
        ("", "invalid_json"),
        (reply(fault_type="cable_cut"), "invalid_json"),
        (reply(node=None), "invalid_json"),
        (reply(citations=[]), "invalid_citation"),
        (reply(citations=cite("other.txt#0", "dport 5432 drop")), "invalid_citation"),
        (reply(citations=cite("during_nft_db1.txt#0", "dport 5432  drop")), "invalid_citation"),
        (reply(citations=cite("during_nft_db1.txt#0", "")), "invalid_json"),
        # Quotes that are in the chunk but show nothing
        (reply(citations=cite("during_nft_db1.txt#0", " ")), "invalid_citation"),
        (reply(citations=cite("during_nft_db1.txt#0", "\n")), "invalid_citation"),
        (reply(citations=cite("during_nft_db1.txt#0", "e")), "invalid_citation"),
        (reply(citations=cite("during_nft_db1.txt#0", HEADER.strip())), "invalid_citation"),
        # A cause that does not exist, or that no citation is about
        (reply(node="mars"), "invalid_citation"),
        (reply(node="leaf1", interface="eth77"), "invalid_citation"),
        (reply(citations=cite("frr_leaf1.log#0", "neighbor 10.0.1.0 Down")), "invalid_citation"),
    ],
)
def test_a_reply_that_fails_a_check_becomes_an_abstain(raw: str, problem: str) -> None:
    answer = validate(raw, CHUNKS)
    assert answer.final == ABSTAIN and answer.problem == problem


def test_an_abstain_needs_no_citation() -> None:
    answer = validate('{"decision": "abstain", "citations": []}', CHUNKS)
    assert answer.problem is None and answer.final.decision == "abstain"


def test_request_is_deterministic_and_carries_the_evidence() -> None:
    events = [Event("t", "db1", "during_nft_db1.txt", "nft", "rule", "absent", "present")]
    body = request("m", "why?", events, CHUNKS)
    assert body["temperature"] == 0 and body == request("m", "why?", events, CHUNKS)
    user = body["messages"][1]["content"]
    assert '<chunk id="during_nft_db1.txt#0">' in user and str(events[0]) in user


def test_diagnose_end_to_end_with_a_fake_client(
    monkeypatch: pytest.MonkeyPatch, incident: Path
) -> None:
    class Fake:
        def complete(self, body: dict[str, Any], incident: str) -> dict[str, Any]:
            assert "remote-as 65009" in body["messages"][1]["content"]
            quote = cite("during_config_leaf3.txt#0", "neighbor 10.0.2.4 remote-as 65009")
            content = reply(fault_type="bgp_remote_as_mismatch", node="leaf3", citations=quote)
            return {"content": content, "latency_s": 1.5}

    monkeypatch.setattr(diagnose, "CORPUS", incident.parent)
    monkeypatch.setattr(
        diagnose, "token_spans", lambda text: [(i, i + 1) for i in range(len(text))]
    )
    diagnose.incident_chunks.cache_clear()
    answer = diagnose.diagnose(Fake(), "m", "inc")
    assert answer.problem is None and answer.latency_s == 1.5
    assert "cause: bgp_remote_as_mismatch on leaf3" in show(answer)


# LLM client

SECRET = "sk-very-secret-value-0123456789abcdefghij"


@pytest.fixture
def gemini(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> Callable[[list[httpx.Response]], tuple[llm.Gemini, list[float]]]:
    def make(replies: list[httpx.Response]) -> tuple[llm.Gemini, list[float]]:
        settings = {"LLM_BASE_URL": "https://example.test/v1", "LLM_API_KEY": SECRET}
        waits: list[float] = []
        monkeypatch.setattr(llm, "read_env", lambda: settings)
        monkeypatch.setattr(llm, "RESPONSES", tmp_path / "responses")
        monkeypatch.setattr(time, "sleep", waits.append)
        client = llm.Gemini()
        client._http = httpx.Client(
            base_url="https://example.test/v1/",
            transport=httpx.MockTransport(lambda request: replies.pop(0)),
        )
        return client, waits

    return make


def ok(text: str) -> httpx.Response:
    choice = {"finish_reason": "stop", "message": {"content": text}}
    response = httpx.Response(200, json={"choices": [choice]})
    response.elapsed = timedelta(seconds=1.5)
    return response


def test_429_backs_off_then_succeeds_and_is_cached(gemini: Any) -> None:
    client, waits = gemini([httpx.Response(429), httpx.Response(429), ok("hi")])
    body = {"model": "m", "messages": []}
    assert client.complete(body, "inc") == {"content": "hi", "latency_s": 1.5}  # not the waits
    assert waits == [2, 4]
    assert client.complete(body, "inc")["content"] == "hi"  # no reply left: this is the cache


def test_429_gives_up_after_the_last_retry_and_caches_nothing(gemini: Any, tmp_path: Path) -> None:
    client, waits = gemini([httpx.Response(429)] * RETRIES)
    with pytest.raises(llm.QuotaError):
        client.complete({"model": "m"}, "inc")
    assert waits == [2, 4, 8, 16, 32]
    assert not (tmp_path / "responses").exists()


@pytest.mark.parametrize(
    "bad",
    [
        {"json": {"error": {"message": "overloaded"}}},
        {"json": {"choices": []}},
        {"json": {"choices": [{"finish_reason": "stop", "message": None}]}},
        {"json": []},
        {"text": "<html>gateway</html>"},
    ],
)
def test_a_bad_reply_with_status_200_is_an_error_and_not_cached(
    gemini: Any, bad: dict[str, Any]
) -> None:
    client, _ = gemini([httpx.Response(200, **bad), ok("fine")])
    with pytest.raises(llm.LLMError):
        client.complete({"model": "m"}, "inc")
    assert client.complete({"model": "m"}, "inc")["content"] == "fine"


@pytest.mark.parametrize("reason", ["length", "content_filter"])
def test_a_cut_or_blocked_reply_is_an_answer_that_scores_as_invalid(
    gemini: Any, reason: str
) -> None:
    # At temperature 0 it would come back the same, so the model must lose the point, not the set.
    message = {"content": '{"de' if reason == "length" else None}
    choice = {"finish_reason": reason, "message": message}
    response = httpx.Response(200, json={"choices": [choice]})
    response.elapsed = timedelta(seconds=1)
    client, _ = gemini([response])
    content = client.complete({"model": "m"}, "inc")["content"]
    assert validate(content, CHUNKS).problem == "invalid_json"


def test_retry_after_is_followed_up_to_a_minute(gemini: Any) -> None:
    client, waits = gemini(
        [
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(429, headers={"Retry-After": "36540"}),
            ok("hi"),
        ]
    )
    client.complete({"model": "m"}, "inc")
    assert waits == [7, 60]


def test_a_saved_answer_needs_no_key(monkeypatch: pytest.MonkeyPatch, gemini: Any) -> None:
    client, _ = gemini([ok("saved")])
    client.complete({"model": "m"}, "inc")
    monkeypatch.setattr(llm, "read_env", dict)
    assert llm.Gemini().complete({"model": "m"}, "inc")["content"] == "saved"
    with pytest.raises(llm.LLMError, match="LLM_BASE_URL and LLM_API_KEY"):
        llm.Gemini().complete({"model": "other"}, "inc")


@pytest.mark.parametrize(
    "args",
    [
        ["dcrag.ask", "4a4ba40dd6e2", "a question that was never asked"],
        ["evaluation.diagnose"],
        ["evaluation.diagnose", "bogus"],
        ["evaluation.diagnose", "dev"],
        ["evaluation.freeze"],
        ["sim.run_all"],
        ["sim.run_all", "bogus"],
    ],
)
def test_commands_explain_what_is_missing(tmp_path: Path, args: list[str]) -> None:
    # A copy without .env and without raw runs, like a fresh clone.
    clone = tmp_path / "clone"
    for part in ("dcrag", "evaluation", "sim", "topology", "data/eval"):
        shutil.copytree(ROOT / part, clone / part)
    done = subprocess.run(
        [sys.executable, "-m", *args], cwd=clone, capture_output=True, text=True, check=False
    )
    assert done.returncode != 0
    assert "Traceback" not in done.stderr and (done.stderr + done.stdout).strip()
    assert (clone / "data/eval/corpus/4a4ba40dd6e2").is_dir()


def test_short_keys_are_hidden_too(monkeypatch: pytest.MonkeyPatch, gemini: Any) -> None:
    client, _ = gemini([httpx.Response(400, text="bad key short-key-12")])
    settings = {"LLM_BASE_URL": "https://x.test", "LLM_API_KEY": "short-key-12"}
    monkeypatch.setattr(llm, "read_env", lambda: settings)
    with pytest.raises(llm.LLMError) as err:
        client.complete({"model": "m"}, "inc")
    assert "short-key-12" not in str(err.value)


def test_errors_never_show_the_key(gemini: Any) -> None:
    client, waits = gemini([httpx.Response(400, text=f"bad key {SECRET} at https://example.test")])
    with pytest.raises(llm.LLMError) as err:
        client.complete({"model": "m"}, "inc")
    assert SECRET not in str(err.value) and "example.test" not in str(err.value)
    assert waits == []


def test_env_file_is_parsed(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    (tmp_path / ".env").write_text(
        '# note=1\nA=x=y\nB="quo # ted"\n\nC=\nD=plain  # a note\nexport E=out\nF=a#b\nG= x \n'
    )
    monkeypatch.setattr(env, "ROOT", tmp_path)
    wanted = {"A": "x=y", "B": "quo # ted", "C": "", "D": "plain", "E": "out", "F": "a#b", "G": "x"}
    assert env.read_env() == wanted


# Freeze and scoring


@pytest.mark.parametrize(
    "text", ["see T02", "H01", "S05", "nat_missing", "20261221T100000Z", "hunter2"]
)
def test_freeze_finds_leaks_and_never_repeats_a_secret(text: str) -> None:
    found = freeze.problem("pre_config_leaf1.txt", f"line {text}", ["hunter2"])
    assert found and "hunter2" not in found


def test_a_failed_freeze_keeps_the_old_corpus(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    old = write(tmp_path / "corpus" / "old", {"a.txt": "kept"})
    monkeypatch.setattr(freeze, "CORPUS", tmp_path / "corpus")

    def disk_full(self: Path, text: str) -> int:
        raise OSError("no space left")

    monkeypatch.setattr(Path, "write_text", disk_full)
    with pytest.raises(OSError, match="no space"):
        freeze.replace_corpus({("new", "b.txt"): "text"})
    assert (old / "a.txt").read_text() == "kept"


def test_committed_corpus_is_clean() -> None:
    paths = list(CORPUS.rglob("*.*"))
    assert len(paths) > 1000  # committed: a missing corpus is a failure, not a skip
    for path in paths:
        assert not LEAK.search(f"{path.name}\n{path.read_text()}"), path


def test_score_counts() -> None:
    def found(fault: str, node: str) -> Diagnosis:
        return Diagnosis.model_validate(
            {"decision": "diagnose", "fault_type": fault, "node": node, "citations": []}
        )

    def label(fault: str, node: str | None, expected: str) -> dict[str, Any]:
        return {
            "fault_type": fault,
            "node": node,
            "interface": None,
            "expected_answer": expected,
        }

    labels = {
        "a": label("link_failure", "leaf1", "diagnose"),
        "b": label("mtu_mismatch", "leaf1", "diagnose"),
        "c": label("none", None, "abstain"),
        "d": label("none", None, "abstain"),
        "e": label("insufficient_evidence", None, "abstain"),
    }
    answers = {
        "a": Answer(found("link_failure", "leaf1"), latency_s=1, named_cause=True),
        "b": Answer(found("mtu_mismatch", "leaf2"), latency_s=2, named_cause=True),
        "c": Answer(ABSTAIN, latency_s=3),
        "d": Answer(found("nat_missing", "edge1"), latency_s=4, named_cause=True),
        "e": Answer(ABSTAIN, problem="invalid_json", latency_s=5),
    }
    r = score(answers, labels)
    assert (r.fault_type, r.node, r.faults) == (2, 1, 2)
    assert (r.abstained, r.abstains, r.false_healthy, r.healthy) == (2, 3, 1, 2)
    assert (r.right, r.total, r.invalid_json, r.latency_s) == (3, 5, 1, 3)
    assert (r.diagnoses, r.interface) == (3, 1)
    assert ranking(r) == (-0.8, -1.0, -0.6, 3)


def test_an_abstain_that_names_a_fault_earns_nothing() -> None:
    filled = Diagnosis(decision="abstain", fault_type="link_failure", node="leaf1")
    label = {
        "fault_type": "link_failure",
        "node": "leaf1",
        "interface": None,
        "expected_answer": "diagnose",
    }
    r = score({"a": Answer(filled)}, {"a": label})
    assert (r.fault_type, r.node, r.right) == (0, 0, 0)


HEALTHY = [i for i, w in LABELS_NOW.items() if w["fault_type"] == "none"]


@pytest.mark.parametrize("incident", LABELS_NOW)
def test_the_model_never_sees_what_happened_after_the_during_snapshot(incident: str) -> None:
    root = CORPUS / incident
    events = change_events(root)
    for chunk in diagnose.retrieve(diagnose.incident_chunks(incident), diagnose.QUESTION, events):
        assert not chunk["source_file"].startswith("post_"), chunk["chunk_id"]
        clock = (root / f"during_clock_{chunk['device']}.txt").read_text().strip()
        for line in chunk["text"].splitlines():
            assert (log_time(line) or "") <= clock or not chunk["source_file"].endswith(".log")


@pytest.mark.parametrize("incident", [i for i, w in LABELS_NOW.items() if w["node"]])
def test_the_model_sees_every_changed_line(incident: str) -> None:
    events = change_events(CORPUS / incident)
    chunks = diagnose.retrieve(diagnose.incident_chunks(incident), diagnose.QUESTION, events)
    for e in events:
        if e.kind in ("link", "mtu", "config", "nft") and e.after != "absent":
            files = [c["text"] for c in chunks if c["source_file"] == e.source_file]
            assert any(e.subject in text for text in files), e


@pytest.mark.parametrize("incident", HEALTHY)
def test_without_events_the_model_sees_every_kind_of_snapshot(incident: str) -> None:
    chunks = diagnose.retrieve(diagnose.incident_chunks(incident), diagnose.QUESTION, [])
    kinds = {
        c["source_file"].split("_")[1] for c in chunks if c["source_file"].startswith("during")
    }
    assert {"bfd", "bgp", "config", "interfaces", "nft"} <= kinds


def test_rank_returns_only_chunks_that_match() -> None:
    chunks = [{"text": "alpha beta"}, {"text": "gamma"}, {"text": "delta"}]
    assert sparse.rank("alpha", chunks, 3) == [chunks[0]]
    assert sparse.rank("nothing here", chunks, 3) == []


def test_quota_stops_the_eval_and_reports_progress(capsys: pytest.CaptureFixture[str]) -> None:
    def ask(incident: str) -> Answer:
        if incident == "b":
            raise llm.QuotaError("HTTP 429")
        return Answer(ABSTAIN)

    with pytest.raises(SystemExit):
        answer_all("m", ["a", "b", "c"], ask)
    assert "stopped after 1 of 3 incidents" in capsys.readouterr().out


def test_an_overloaded_model_is_left_incomplete() -> None:
    def ask(incident: str) -> Answer:
        if incident == "b":
            raise llm.LLMError("HTTP 503")
        return Answer(ABSTAIN)

    assert list(answer_all("m", ["a", "b", "c"], ask)) == ["a"]


def test_replay_accepts_the_published_documents() -> None:
    assert replay() == 0


@pytest.mark.parametrize("document", [0, 1])
@pytest.mark.parametrize("change", ["row", "current row", "swap", "prose row"])
def test_replay_notices_a_changed_document(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, document: int, change: str
) -> None:
    text = DOCUMENTS[document].read_text()
    rules = [ln for ln in text.splitlines() if ln.startswith("| rules |")]
    if change == "row":
        text = text.replace(rules[0], rules[0].replace("6/6", "5/6"))
    elif change == "current row":
        head, current = text.split("### Current code: test set")
        text = head + "### Current code: test set" + current.replace("| 5/6 |", "| 6/6 |", 1)
    elif change == "swap":
        text = text.replace("### P4 system:", "### X:").replace(
            "### Current code:", "### P4 system:"
        )
        text = text.replace("### X:", "### Current code:")
    else:
        text = text.replace(rules[0], f"{rules[0]}\n{rules[1]}")
    edited = tmp_path / "edited.md"
    edited.write_text(text)
    monkeypatch.setattr("evaluation.diagnose.DOCUMENTS", (edited,))
    assert replay() == 1


def test_replay_stops_when_the_prompt_changed(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("dcrag.diagnose.SYSTEM", "another prompt")
    with pytest.raises(SystemExit, match="is not saved"):
        replay()


@pytest.mark.parametrize("field", ["fault_type", "node", "interface"])
def test_replay_notices_a_changed_label(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, field: str
) -> None:
    labels = json.loads(LABELS.read_text())
    next(w for w in labels.values() if w["interface"])[field] = "changed"
    edited = tmp_path / "labels.json"
    edited.write_text(json.dumps(labels))
    monkeypatch.setattr("evaluation.diagnose.LABELS", edited)
    assert replay() == 1
