# Data Center Network RAG Assistant: Plan

Simulated leaf-spine data center (Containerlab + FRRouting) that produces logs, configs and snapshots. Later phases build a RAG system that diagnoses injected faults with cited evidence. This document covers phase P0 only: the network fabric and its verification.

## SPEC

### Nodes

Routers (FRR): spine1, spine2, leaf1, leaf2, leaf3, edge1.
Hosts (alpine:3.20): web1, api1, db1, inet1.

| Node | ASN | Loopback |
|---|---|---|
| spine1 | 65000 | 10.255.0.1/32 |
| spine2 | 65000 | 10.255.0.2/32 |
| leaf1 | 65101 | 10.255.0.11/32 |
| leaf2 | 65102 | 10.255.0.12/32 |
| leaf3 | 65103 | 10.255.0.13/32 |
| edge1 | 65200 | 10.255.0.254/32 |

### Point-to-point links

/31 links. Spine (or edge's spine-facing side) takes the even address, leaf/edge the odd one. Interface names are eth1, eth2, ... in the order links are listed in topology.yaml.

| Link | Subnet | Addresses |
|---|---|---|
| spine1-leaf1 | 10.0.1.0/31 | .0 spine1, .1 leaf1 |
| spine1-leaf2 | 10.0.1.2/31 | .2 spine1, .3 leaf2 |
| spine1-leaf3 | 10.0.1.4/31 | .4 spine1, .5 leaf3 |
| spine2-leaf1 | 10.0.2.0/31 | .0 spine2, .1 leaf1 |
| spine2-leaf2 | 10.0.2.2/31 | .2 spine2, .3 leaf2 |
| spine2-leaf3 | 10.0.2.4/31 | .4 spine2, .5 leaf3 |
| spine1-edge1 | 10.0.3.0/31 | .0 spine1, .1 edge1 |
| spine2-edge1 | 10.0.3.2/31 | .2 spine2, .3 edge1 |
| edge1-inet1 | 192.0.2.0/30 | edge1 .1, inet1 .2 |

### Host access (decided)

- On each leaf the host-facing port is eth3, the bridge is br0 (vlan_filtering on), the SVI is br0.<vlan>.
- Inside each host the interface is eth1.

| Leaf | VLAN | Subnet | Gateway | Host |
|---|---|---|---|---|
| leaf1 | 10 | 10.10.10.0/24 | 10.10.10.1 | web1 = 10.10.10.11 |
| leaf2 | 20 | 10.10.20.0/24 | 10.10.20.1 | api1 = 10.10.20.11 |
| leaf3 | 30 | 10.10.30.0/24 | 10.10.30.1 | db1 = 10.10.30.11 |

Host default route via its gateway. inet1 also holds 203.0.113.10/32 on lo.

### Routing rules

- eBGP only. Both spines share ASN 65000. Leaves each have their own ASN. edge1 is 65200.
- Leaves announce their loopback and their VLAN subnet.
- edge1 has a static default toward inet1 and announces default-originate to both spines.
- Every eBGP neighbor has explicit route-maps in and out. Use FRR's datacenter profile.
- BFD profile FAST: transmit-interval 300, receive-interval 300, detect-multiplier 3, applied to every eBGP neighbor.
- maximum-paths 2 on every router. Sysctl net.ipv4.fib_multipath_hash_policy=1 on every router.
- Enabled daemons: zebra, bgpd, bfdd.
- FRR logs to /var/log/frr/frr.log, bind-mounted to data/runs/ so they can be collected.

### Edge NAT (P1a)

- edge1 NAT: DNAT 192.0.2.1:80 to web1 10.10.10.11:80; masquerade 10.0.0.0/8 out of the inet1-facing interface.
- Forward policy drop. The forward chain is exactly these rules after `policy drop`:
  1. `ct state established,related accept`: replies to flows that were already allowed.
  2. `iifname "<wan>" ip daddr 10.10.10.11 tcp dport 80 accept`: the DNAT path from the WAN to web1.
  3. `iifname "<wan>" ip daddr 10.0.0.0/8 icmp type echo-request accept`: inet1 pings the fabric hosts (verify.sh, PLAN P0 host reachability).
  4. `ip saddr 10.0.0.0/8 oifname "<wan>" icmp type echo-request accept`: fabric hosts ping inet1 (verify.sh).
  No other protocol crosses the edge in either direction.

### Deliverables and gate for P0

- 8 BGP sessions Established, 8 BFD sessions up.
- Every leaf has 2 ECMP paths to every other leaf loopback and VLAN subnet.
- web1, api1, db1 and inet1 reach each other's host addresses across the fabric.
- Link-down recovery measured: target 2 seconds or less.
- `make gen` is idempotent: no git diff after re-running it.
- Tests pass.

### Images

- FRR: pinned tag and digest, recorded in docs/notes/p0.md. Never `latest`.
- Hosts: web1, api1 and db1 use the pinned service images from the `images` block in topology/topology.yaml (nginx, python, postgres). inet1 stays alpine:3.20.
- Edge1 stays on the pinned FRR image.

## Steps

One commit each, in order:

1. chore: tracked generated directory and project scaffold
2. feat(topology): topology/topology.yaml
3. test(topology): schema checks
4. feat(gen): generator and Jinja2 templates
5. test(gen): idempotency test
6. feat(bgp): eBGP, route-maps, maximum-paths 2, sysctl values
7. feat(bfd): BFD profile FAST on every neighbor
8. feat(lab): leaf bridges, VLAN SVIs and host ports
9. feat(verify): scripts/verify.sh
10. feat(recovery): scripts/recovery.sh
11. test(verify): verify exits non-zero with a link down
12. docs(notes): docs/notes/p0.md

Makefile targets: gen, up, down, verify, recovery, test, lint.

- up: `sudo containerlab deploy -t topology/generated/<lab>.clab.yml`
- down: `sudo containerlab destroy -t topology/generated/<lab>.clab.yml --cleanup`

## Live lab check

1. `make gen`, then `git diff --exit-code` (must be clean).
2. `sudo make up`, wait until all routers show Established and Up.
3. `make verify`.
4. `make recovery`.
5. `make lint` and `make test`.
6. Paste the real output of steps 3 to 5 into docs/notes/p0.md.

## Tagging

When the P0 gate passes: `git tag p0-done`. Do not push.

## P1b: fault catalog and ground-truth schema

### Fault types (closed set)

link_failure, bgp_remote_as_mismatch, mtu_mismatch, firewall_drop, nat_missing, insufficient_evidence, and none (healthy runs, P4).

### Scenario files (sim/scenarios/<ID>.yaml)

Fields: `scenario_id`, `fault_type`, `node`, `interface`, `action`, `derived` (boolean), `expected_answer` ("diagnose" or "abstain").

- **S01:** fault_type `link_failure`, node `leaf1`, interface `eth1`, action `down`, derived `false`, expected_answer `diagnose`.
- **S06:** derived from S01 with leaf1 evidence removed. derived `true`, expected_answer `abstain`. Scenarios with `derived: true` are generated by run-all (P1b-2) and never injected directly. The injector rejects S06 by ID and any scenario with `derived: true`.
  Abstain is the right answer because the spine-side evidence only shows that the link lost carrier. With leaf1's evidence removed, the cause at the far end cannot be determined.
- **S03:** `mtu_mismatch`, node `leaf1`, interfaces `eth1,eth2`, MTU 1400. Symptom, with DF pings from web1 to api1: `-s 1373` fails, `-s 1372` succeeds (exactly 1400 bytes), `-s 1000` succeeds. Restore puts back the MTU read before the fault (9500).
- **S05:** `nat_missing`, node `edge1`, postrouting chain flushed. Symptom: inet1 receives api1's echo-request with source 10.10.20.11. Before the fault and after the restore the source is 192.0.2.1. Reachability is not the symptom: inet1's default route lets it answer without NAT.

### Ground-truth JSON (data/ground_truth/<run_id>.json)

All fields are required:

- `run_id`: UTC start time plus scenario ID, for example `20261221T225703Z-S01`.
- `scenario_id`, `fault_type`: copied from the scenario.
- `root_cause`: object with `node`, `interface` and `detail`. `detail` is `"<action> <interface> on <node>"`.
- `injected_at`: UTC ISO 8601 time with a `Z` suffix, written by the injector when the interface goes down.
- `expected_evidence`: list of objects with `node`, `source` and `marker`. For link_failure, the list is one item: `node` is the scenario node, `source` is `interfaces`, and `marker` is `"<interface> DOWN"`. The marker is checked against the during-fault interface snapshot.
- `expected_answer`: copied from the scenario.

### Rules

- `data/ground_truth/` is written by the runner after the collector finishes. The collector, the injector and dcrag never read it.
- `sim/` never imports `dcrag`.

## P2: evidence index and dense baseline

### B1. Ingestion (`make ingest`)

- Input: `data/runs/*/`. Only an allowlist of device evidence files is read: BGP, BFD, config, interface, nft and ping snapshots, FRR log slices, and the inet1 request log. Never `manifest.json`, `injection.json`, `readback_*` or ground truth.
- The run ID becomes an opaque `incident_id` (first 12 hex digits of its SHA-256) in text, metadata and paths. No scenario ID, fault type name or run ID may appear in a chunk or its metadata. Ingest stops if one does, and a test checks it.
- Metadata: `incident_id`, `device`, `source_file`, `part`, `timestamp`. Timestamps are parsed from log lines, in UTC. Snapshots carry none.
- Chunks: one block per command output (one file), split into windows of at most 400 tokens with 50 overlap, counted with the embedding model's tokenizer. Constants live in `dcrag/config.py`.

### B2. Dense store (`make index`)

- Qdrant v1.21.0 in Docker, pinned by digest, bound to 127.0.0.1 only.
- Embeddings: BAAI/bge-small-en-v1.5 at revision 5c38ec7c405ec4b44b94cc5a9bb96e735b38267a, on CPU.
- Search returns the top k chunks, with optional filters on `incident_id` and `device`.

### B3. Eval v0 (`make eval`)

- 20 questions in `data/eval/questions.jsonl` over valid runs. Each carries its `incident_id`, used as a filter.
- A hit is a chunk from the expected device AND the expected source file, in the top 5. Report recall@5 and MRR.
- Only the eval script maps an `incident_id` to a run and reads ground truth, and only after retrieval.

### B4. Rules and gate

- `dcrag` never reads `data/ground_truth`. `sim/` never imports `dcrag`.
- Gate: make lint, make test, make ingest (chunk count per incident), make index, make eval. The score is reported as it is, not tuned.

## P3: hybrid retrieval ablation

- BM25 (`rank_bm25`, library defaults) over the same chunks, and Reciprocal Rank Fusion with k = 60 over the first 50 results of dense and BM25.
- `make eval` reports recall@5 and MRR on the unchanged P2 questions for dense, BM25 and hybrid, each with and without the device filter, in one table. The incident filter is always on.
- No reranker and no LLM. Questions and parameters are not changed to improve a score.
- Gate: make lint, make test, make eval reproduces the table in docs/notes/p3.md.

## P4: correlation, rule baseline and grounded diagnosis

LLM: Google Gemini through its OpenAI-compatible endpoint. `LLM_BASE_URL` and `LLM_API_KEY` come from `.env`, are read in the code, and are never printed, logged or committed. Tests use a fake client only.

### Data

- **Dev set:** the original scenarios S01 to S06 and S01R, plus three healthy runs.
- **Test set (held out):** the same fault types at other locations, plus three healthy runs.
  - T01: `link_failure`, leaf2 eth2.
  - T02: `bgp_remote_as_mismatch`, leaf1 toward spine1 (10.0.1.0, on eth1), remote AS 65009.
  - T03: `mtu_mismatch`, leaf2 eth1 and eth2, MTU 1400. The DF pings start at api1, behind leaf2.
- **Healthy (H01):** fault type `none`, nothing is injected, expected_answer `abstain`. Valid when every BGP and BFD session is up.
- Same validity gate and restore read-back as P1b.
- `make freeze` copies the allowlisted evidence to `data/eval/corpus/<incident_id>/`, which is committed. It fails if a file holds a `.env` value, a scenario ID, a run ID or a fault type name. Labels are in `data/eval/labels.json`, read only by the eval.

### Correlation and rules (no LLM)

- Per incident, the before and during snapshots of each device are compared and turned into timestamped change events. FRR and HTTP log lines up to the during snapshot are added with their own time.
- The topology graph is built from topology.yaml with NetworkX. Events on adjacent devices form one group.
- The rule baseline diagnoses from the events, with fixed rules written from the dev set only.

### Grounded generation

- Evidence (since P6): only what was known at the during snapshot, so no post snapshots and no later log lines. Retrieval takes the best chunk of each change event's own file, then BM25 matches, then one during snapshot of each kind in turn, up to 10 chunks.
- Input: retrieved chunks and the correlated events. Output: `decision` (diagnose or abstain), `fault_type`, `node`, `interface`, `citations` (`chunk_id` and exact `quote`).
- A chunk_id that was not in the input, or a quote that is not a substring of its chunk, makes the answer an abstain. Since P6 so do a quote shorter than 4 characters or taken from the added header, a device or interface that does not exist, and an answer without a citation about the named device. Invalid JSON does too. Each is counted separately.
- Temperature 0. Raw responses are saved in `data/eval/responses` and reused, so a rerun repeats no completed call. HTTP 429 is retried with bounded exponential backoff.

### Eval and gate

- Up to three stable flash-class models are compared on the dev set only, ranked by JSON validity, citation validity, top-1 accuracy, then latency. The selected one runs the test set once. No prompt or rule changes after that.
- **Selected: `gemini-3.5-flash-lite`** (2026-12-22), from the two candidates that completed the dev set. The other was `gemini-3.1-flash-lite`. `gemini-3.8-flash` is not evaluated, because of its free-tier daily quota: its 3 partial answers are excluded from the ranking.
- Reported for rules and LLM, as counts: fault_type accuracy, node accuracy, citation validity, correct abstention, false diagnosis on healthy incidents, latency.
- If quota blocks the eval, it stops and reports how many incidents completed. The model is not switched mid-evaluation.
- `make ask INCIDENT=<id> Q="..."` prints the decision, cause and citations.
- Gate: make lint, make test, make gen without a diff, and the eval report in docs/notes/p4.md.
