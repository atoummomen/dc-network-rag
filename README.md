# dc-network-rag

This project injects faults into a small data center network, collects evidence from the devices, and tries to name the cause. Two methods are compared on the same incidents: fixed rules, and a language model that must back its answer with quotes from the evidence.

The network runs in containers with [containerlab](https://containerlab.dev). The routers run FRRouting. A tool breaks one thing at a time, saves the state of the devices before, during and after, and restores the network.

With the current code, on a test set of 6 incidents, the rules got 6 right and the model 5: it reported a firewall fault in a healthy network. An earlier version of the system got 6 of 6 with both methods, when the test set was still held out. A system that never answers gets 3 of 6. The set is small and similar to the development set, so read the [limitations](#limitations) with the results.

## How it works

```mermaid
flowchart TB
    topo[topology.yaml] --> gen[generate.py] --> lab[containerlab network<br/>6 FRR routers, 4 hosts]
    scen[scenario YAML] --> inj[injector<br/>apply, check symptom, restore]
    inj --> lab
    lab --> col[collector<br/>before, during, after]
    col --> truth[(labels)]
    col --> corpus[(frozen evidence<br/>opaque incident ids)]
    corpus --> diff[change events<br/>before compared with during]
    topo --> diff
    corpus --> ret[retrieval<br/>changed files first, then BM25]
    diff --> ret
    diff --> rules[fixed rules]
    diff --> llm[LLM answer as JSON]
    ret --> llm
    llm --> val[validator<br/>every quote must be in its chunk]
    rules --> eval[evaluation]
    val --> eval
    truth --> eval
```

A run counts only if the lab was clean, the fault was applied, its symptom was seen, and the restore gave back the state from before. The evidence is then frozen under an incident id. The id is a hash, so the evidence does not name the scenario, but it is not a secret: the notes list the runs it was made from.

If the model returns invalid JSON, a quote that is not in the evidence, or a device that does not exist, the answer becomes "abstain". On an incident where abstaining is right, such a reply still earns the point. The check shows that a quote is real and that one quote is about the named device. It does not show that the quote proves the cause.

Diagnosis uses BM25 only. The embedding model and the vector store are used in the separate retrieval experiment below.

## Network

Two spines, three leaves and one edge router, with eBGP and BFD on every router link. Each leaf has two equal-cost paths to the other leaves.

| Device | Role | ASN | Attached |
|---|---|---|---|
| spine1, spine2 | spine | 65000 | all leaves and edge1 |
| leaf1 | leaf, VLAN 10 | 65101 | web1 10.10.10.11 (nginx) |
| leaf2 | leaf, VLAN 20 | 65102 | api1 10.10.20.11 (FastAPI) |
| leaf3 | leaf, VLAN 30 | 65103 | db1 10.10.30.11 (PostgreSQL) |
| edge1 | NAT to the outside | 65200 | inet1 192.0.2.2 |

inet1 requests `http://192.0.2.1/api/items` about once per second. The request passes edge1, web1, api1 and db1.

## Faults

| Id | Set | Fault | Where | Symptom that must be seen |
|---|---|---|---|---|
| S01 | dev | interface down | leaf1 eth1 | leaf1 loses BFD to spine1 |
| S01R | dev | interface down | spine1 eth1 | the BFD timer on leaf1 expires within 600 to 1500 ms |
| S02 | dev | wrong BGP remote AS | leaf3 toward spine2 | session not Established |
| S03 | dev | MTU 1400 | leaf1 uplinks | DF ping with 1373 data bytes fails, 1372 passes |
| S04 | dev | firewall drop on tcp/5432 | db1 | api1 cannot connect |
| S05 | dev | NAT rule missing | edge1 | inet1 sees the private source address |
| S06 | dev | S01 without leaf1's evidence | none | the right answer is to abstain |
| T01 | test | interface down | leaf2 eth2 | leaf2 loses BFD to spine2 |
| T02 | test | wrong BGP remote AS | leaf1 toward spine1 | session not Established |
| T03 | test | MTU 1400 | leaf2 uplinks | as S03, from api1 |
| H01 | both, 3 runs each | none | none | all sessions up, right answer is to abstain |

## Results

There are two systems. The **P4 system** (tag `p4-done`) answered while the test set was held out. An audit then changed what the model sees. The **current code** was evaluated on 2026-12-22, when the test set was no longer held out. Each incident was asked once per model in each system. Details are in [docs/notes/p6.md](docs/notes/p6.md).

"Always abstain" is what a system that never answers would score. "Top-1" counts a right fault type and node, or a right abstention. "Valid citations" counts the replies that name a cause and quote text that is really in the evidence. A wrong diagnosis can have a valid citation.

The test set has 6 incidents: 3 faults and 3 healthy runs. The development set has 10. The rules were written from the development set, the P4 prompt was revised once on it, and the model was selected on it.

### P4 system: test set

| Method | Fault type | Node | Interface | Top-1 | Correct abstention | False diagnosis, healthy | Valid JSON | Valid citations | Median latency |
|---|---|---|---|---|---|---|---|---|---|
| always abstain | 0/3 | 0/3 | 0/3 | 3/6 | 3/3 | 0/3 | n/a | n/a | n/a |
| rules | 3/3 | 3/3 | 3/3 | 6/6 | 3/3 | 0/3 | n/a | n/a | n/a |
| gemini-3.5-flash-lite | 3/3 | 3/3 | 3/3 | 6/6 | 3/3 | 0/3 | 6/6 | 3/3 | 1.30 s |

### P4 system: development set

| Method | Fault type | Node | Interface | Top-1 | Correct abstention | False diagnosis, healthy | Valid JSON | Valid citations | Median latency |
|---|---|---|---|---|---|---|---|---|---|
| always abstain | 0/6 | 0/6 | 0/6 | 4/10 | 4/4 | 0/3 | n/a | n/a | n/a |
| rules | 6/6 | 6/6 | 6/6 | 10/10 | 4/4 | 0/3 | n/a | n/a | n/a |
| gemini-3.5-flash-lite | 5/6 | 5/6 | 5/6 | 9/10 | 4/4 | 0/3 | 10/10 | 5/6 | 1.25 s |
| gemini-3.1-flash-lite | 4/6 | 4/6 | 4/6 | 7/10 | 3/4 | 0/3 | 10/10 | 5/6 | 1.61 s |

gemini-3.1-flash-lite wrongly blamed spine1 in S06, where the right answer is to abstain. gemini-3.8-flash was not evaluated: its free tier allows 20 requests per day, and it answered 3 of 10 incidents before the limit.

### Current code: test set

Evaluated on 2026-12-22. The test set is no longer held out. Each incident was asked once.

| Method | Fault type | Node | Interface | Top-1 | Correct abstention | False diagnosis, healthy | Valid JSON | Valid citations | Median latency |
|---|---|---|---|---|---|---|---|---|---|
| always abstain | 0/3 | 0/3 | 0/3 | 3/6 | 3/3 | 0/3 | n/a | n/a | n/a |
| rules | 3/3 | 3/3 | 3/3 | 6/6 | 3/3 | 0/3 | n/a | n/a | n/a |
| gemini-3.5-flash-lite | 3/3 | 3/3 | 3/3 | 5/6 | 2/3 | 1/3 | 6/6 | 4/4 | 5.11 s |

On the test set the rules scored 6/6 and gemini-3.5-flash-lite 5/6. The model diagnosed one healthy incident, `d68dbd36cb73`, as `firewall_drop` on db1. Its only citation is the quote `tcp dport 5432 drop` from `during_nft_db1.txt#0`. The quote is real, but that rule is part of the normal configuration, and the line above it lets api1 in. The cause of the mistake is not known.

### Current code: development set

Evaluated on 2026-12-22. Each incident was asked once per model.

| Method | Fault type | Node | Interface | Top-1 | Correct abstention | False diagnosis, healthy | Valid JSON | Valid citations | Median latency |
|---|---|---|---|---|---|---|---|---|---|
| always abstain | 0/6 | 0/6 | 0/6 | 4/10 | 4/4 | 0/3 | n/a | n/a | n/a |
| rules | 6/6 | 6/6 | 6/6 | 10/10 | 4/4 | 0/3 | n/a | n/a | n/a |
| gemini-3.5-flash-lite | 6/6 | 6/6 | 6/6 | 10/10 | 4/4 | 0/3 | 10/10 | 6/6 | 1.11 s |
| gemini-3.1-flash-lite | 6/6 | 6/6 | 6/6 | 9/10 | 3/4 | 1/3 | 10/10 | 7/7 | 1.00 s |

gemini-3.1-flash-lite made the same mistake with the same quote on one healthy incident.

### Failover

When leaf1 loses its own eth1, traffic from web1 to api1 recovers in 0 ms: 8 UDP flows with a probe every 100 ms lost nothing. This is local failover on the device that sees the link go down. The other direction and a failure on the far side were not measured.

### Retrieval

A separate experiment: 20 questions, each with one expected file, searched inside one incident. A hit means the right device and the right file in the first five chunks.

| Method | Device filter | Hits in first 5 | MRR |
|---|---|---|---|
| dense (bge-small) | no | 10/20 | 0.369 |
| BM25 | no | 15/20 | 0.490 |
| hybrid (RRF, k = 60) | no | 15/20 | 0.513 |
| dense (bge-small) | yes | 13/20 | 0.479 |
| BM25 | yes | 17/20 | 0.553 |
| hybrid (RRF, k = 60) | yes | 14/20 | 0.548 |

## Run it

### Without the lab

You need [uv](https://docs.astral.sh/uv/), make, git and jq. `make replay` rebuilds the diagnosis tables of both systems from the committed evidence and the saved model answers, and fails if this README differs. It needs no API key, and no network after `uv sync`.

```bash
uv sync
make lint
make test
make replay
```

### With the lab

You also need containerlab (0.77.0 was used), sudo for the deploy, and Docker that your user can run without sudo. The nodes install packages when they start, with pinned versions that the mirrors may drop some day.

```bash
cp .env.example .env    # then set DB_PASSWORD
make gen
make up                 # deploys with sudo
make verify             # BGP, BFD, equal-cost paths, reachability
make s02                # one fault; also s01, s01r, s03, s04, s05
make run-all            # the development set
make run-test           # the test set
make down
```

### With a model

Set `LLM_BASE_URL` and `LLM_API_KEY` in `.env`. The code speaks the OpenAI chat format, but the model name is a constant in `dcrag/config.py`, and only Gemini was tried. Answers are cached, so repeating the same question costs nothing.

```bash
make ask INCIDENT=4a4ba40dd6e2 Q="Why did the BGP session drop?"
```

`make ask` reads the frozen incidents in `data/eval/corpus`. `make freeze` replaces them, and the labels, with your own last `run-all` and `run-test`. After that, `make replay` no longer matches the published tables.

`make ingest` and `make index` build the retrieval index from your own lab runs, and need Docker. `make eval` works only on the author's machine: the 20 questions belong to runs that are not in the repository.

## Limitations

- The test set has 6 incidents: 3 faults and 3 healthy runs. A perfect score on it says little about accuracy in general.
- Test faults are the same types as the development faults, on other devices. Firewall and NAT faults are in the development set only.
- The rules were committed 13 seconds after the first of the six test runs started. The author reports not having read any test output by then; the history cannot prove this.
- P4 system: the prompt and the retrieval changed after the test evidence was committed, for reasons found on the development set. No test answer existed at that time; the history cannot prove that nobody looked at the evidence.
- Current code: the retrieval changed again after the test results were known, so its test score is not a held-out result.
- The model adds no accuracy over the rules, and with the current code it was worse by one test incident. It receives the change events, which nearly name the cause. What it adds is a cited answer to a question in plain language.
- Healthy runs have no change events at all, so "no events" separates them perfectly. A harmless change was never tested, and the rules would call an interface that was shut on purpose a fault.
- For the MTU and NAT faults the evidence holds only the changed setting. The failing ping and the wrong source address are checked by the injector and are not in the evidence.
- The test faults reuse the values of the development faults (AS 65009, MTU 1400).
- "Interface down" is an administrative shutdown. A cut cable, with no carrier on both ends, gives an abstention.
- The MTU fault is tested from the leaf outwards, where the sender gets an ICMP error. The other direction, where large packets disappear silently, is not tested.
- Abstaining on partial evidence was tested on one incident (S06), and one sentence of the prompt was written because of it.
- In both systems each incident was asked once, so stability was not measured. The difference between the two on the test set is one incident. Revising the prompt once changed the outcome of 2 of 10 development incidents for the selected model.
- Whether retrieval helps was not measured: there is no run with the change events alone.
- Retrieval for diagnosis is guided by the diff: files that changed come first. Its results cannot be compared with the retrieval table.
- The device filter in the retrieval table uses the correct device from the answer key. Those rows are an upper bound.
- The 20 retrieval questions were written after seeing the evidence. One question is 5 points of recall.
- A retrieval hit counts any chunk of the right file, even one without the answer.
- The retrieval table cannot be reproduced from this repository alone.

## Layout

| Path | Content |
|---|---|
| `topology/` | network definition, templates and generated configuration |
| `services/` | web page, API and database seed |
| `sim/` | fault injection and evidence collection |
| `dcrag/` | ingestion, retrieval, change events, rules and generation |
| `evaluation/` | corpus freeze and scoring |
| `data/eval/` | questions, frozen evidence, labels and saved responses |
| `docs/PLAN.md`, `docs/notes/` | the specification, and what happened in each phase |

## AI assistance

Specifications, code, tests, notes and this README were produced with AI assistants. The owner set the goal, approved the steps and ran the lab deployments. The assistant wrote the 20 retrieval questions after reading the evidence. Commits made with Claude Code carry a Co-Authored-By line.

## License

MIT, see [LICENSE](LICENSE). `dcrag/assets/bge-small-en-v1.5-tokenizer.json` is an unchanged file from [BAAI/bge-small-en-v1.5](https://huggingface.co/BAAI/bge-small-en-v1.5), also under MIT.
