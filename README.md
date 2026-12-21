# dc-network-rag

This project injects faults into a small data center network, collects evidence from the devices, and tries to name the cause. Two methods are compared on the same incidents: fixed rules, and a language model that must quote the evidence it used.

The network runs in containers with [containerlab](https://containerlab.dev). The routers run FRRouting. A tool breaks one thing at a time, saves what every device reports before, during and after, and restores the network.

On the held-out test set, both methods got 6 of 6 incidents right. That set is small and similar to the development set, so read the [limitations](#limitations) with the results.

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

A run counts only if the fault was applied, its symptom was seen, and the restore gave back exactly the state from before. The evidence is then frozen under an incident id that does not reveal the scenario.

If the model returns invalid JSON, or a quote that is not in the evidence, the answer becomes "abstain" and is counted as such.

## Network

Two spines, three leaves and one edge router, with eBGP and BFD on every router link. Each leaf has two equal-cost paths to the other leaves.

| Device | Role | ASN | Attached |
|---|---|---|---|
| spine1, spine2 | spine | 65000 | all leaves and edge1 |
| leaf1 | leaf, VLAN 10 | 65101 | web1 10.10.10.11 (nginx) |
| leaf2 | leaf, VLAN 20 | 65102 | api1 10.10.20.11 (FastAPI) |
| leaf3 | leaf, VLAN 30 | 65103 | db1 10.10.30.11 (PostgreSQL) |
| edge1 | NAT to the outside | 65200 | inet1 192.0.2.2 |

inet1 requests `http://192.0.2.1/api/items` once per second. The request passes edge1, web1, api1 and db1.

## Faults

| Id | Set | Fault | Where | Symptom that must be seen |
|---|---|---|---|---|
| S01 | dev | interface down | leaf1 eth1 | leaf1 loses BFD to spine1 |
| S01R | dev | interface down | spine1 eth1 | leaf1 loses BFD within 600 to 1500 ms |
| S02 | dev | wrong BGP remote AS | leaf3 toward spine2 | session not Established |
| S03 | dev | MTU 1400 | leaf1 uplinks | 1373-byte DF ping fails, 1372 passes |
| S04 | dev | firewall drop on tcp/5432 | db1 | api1 cannot connect |
| S05 | dev | NAT rule missing | edge1 | inet1 sees the private source address |
| S06 | dev | S01 without leaf1's evidence | none | the right answer is to abstain |
| T01 | test | interface down | leaf2 eth2 | leaf2 loses BFD to spine2 |
| T02 | test | wrong BGP remote AS | leaf1 toward spine1 | session not Established |
| T03 | test | MTU 1400 | leaf2 uplinks | as S03, from api1 |
| H01 | both, 3 runs each | none | none | all sessions up, right answer is to abstain |

## Results

### Diagnosis

Test set: 6 incidents, run once, after the prompt, rules and retrieval were frozen.

| Method | Fault type | Node | Both right, or right abstention | False diagnosis on healthy runs | Valid citations | Median latency |
|---|---|---|---|---|---|---|
| rules | 3/3 | 3/3 | 6/6 | 0/3 | n/a | under 0.1 s |
| gemini-3.5-flash-lite | 3/3 | 3/3 | 6/6 | 0/3 | 6/6 | 1.30 s |

Development set: 10 incidents. The rules were written from these, and the model was selected on them.

| Method | Fault type | Node | Both right, or right abstention | False diagnosis on healthy runs | Valid citations | Median latency |
|---|---|---|---|---|---|---|
| rules | 6/6 | 6/6 | 10/10 | 0/3 | n/a | under 0.1 s |
| gemini-3.5-flash-lite | 5/6 | 5/6 | 9/10 | 0/3 | 9/10 | 1.25 s |
| gemini-3.1-flash-lite | 4/6 | 4/6 | 7/10 | 0/3 | 9/10 | 1.61 s |

gemini-3.8-flash was not evaluated. Its free tier allows 20 requests per day, and it answered 3 of 10 incidents before the limit.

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

You need [uv](https://docs.astral.sh/uv/), make, git and jq. This rebuilds both diagnosis tables from the committed evidence and saved model responses. It needs no API key, and no network after `uv sync`.

```bash
uv sync
make lint
make test
make replay
```

### With the lab

You also need Docker, containerlab (0.77.0 was used) and sudo for the deploy.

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

Set `LLM_BASE_URL` and `LLM_API_KEY` in `.env` for an OpenAI-compatible endpoint. Answers are cached, so a repeated question costs nothing.

```bash
make ask INCIDENT=4a4ba40dd6e2 Q="Why did the BGP session drop?"
```

`make ingest`, `make index` and `make eval` run the retrieval experiment. They need Docker and your own lab runs, because the raw runs are not in the repository.

## Limitations

- The test set has 6 incidents: 3 faults and 3 healthy runs. A perfect score on it says little about accuracy in general.
- Test faults are the same types as the development faults, on other devices. Firewall and NAT faults are in the development set only.
- The rules were committed 13 seconds after the first of the six test runs started. The author reports not having read any test output by then; the history cannot prove this.
- The model adds no accuracy over the rules. It receives the change events, which nearly name the cause. What it adds is a cited answer to a question in plain language.
- Healthy runs have no change events, so abstaining on them is easy.
- Abstaining on partial evidence was tested on one incident (S06).
- Each incident was asked once. The stability of the answers was not measured.
- Retrieval for diagnosis is guided by the diff: files that changed come first. Its results cannot be compared with the retrieval table.
- The device filter in the retrieval table uses the correct device from the answer key. Those rows are an upper bound.
- The 20 retrieval questions were written after seeing the evidence. One question is 5 points of recall.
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
