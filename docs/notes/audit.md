# Audit of the repository (P6)

Six auditors worked on separate read-only copies of `main` (d33741d). None was told that earlier checks had passed. Other agents then tried to disprove each finding with their own scripts. "Severity" is the one after that second round. No model was called and nothing was changed on the lab.

Nobody found a wrong number in the published P4 result tables, a wrong injected fault in a label, or a published answer accepted because of a bug.

Status: **fixed**, **text** (a claim was corrected), **open** (needs the lab, new model calls or a decision), **accepted** (left as it is, with the reason).

## Leakage (L)

| ID | Finding | Verdict | Severity | Status |
|---|---|---|---|---|
| L1 | With no change events, BM25 matched nothing, and all 6 healthy prompts held the same 10 BFD chunks | CONFIRMED | medium | fixed |
| L2 | "No change events" separates healthy runs perfectly; no harmless change was ever tested | CONFIRMED | medium | text, open |
| L3 | All 9 fault prompts held evidence from after the restore, no healthy prompt did (S06 held such HTTP lines) | CONFIRMED | medium to high | fixed |
| L4, N5 | For S03, T03 and S05 the symptom is not in the evidence, only the changed setting | CONFIRMED | medium | text, open |
| L5 | Test faults reuse the values of the dev faults | CONFIRMED | low | text |
| L6 | The incident ID can be recomputed from committed data | CONFIRMED | low | text |
| L7 | S06 looks different: 102 files, not 118, and re-indented JSON | CONFIRMED | low | accepted: none of it reaches the prompt |
| L8 | One prompt rule was written because of S06 | CONFIRMED | medium | text |
| L9 | The time between snapshots correlates with the label | CONFIRMED | low | mostly fixed: S01 no longer calibrates for 54 s |
| L10 | Counters from earlier runs remain in the evidence | CONFIRMED | low | accepted: they show the order of the runs, not the label |
| L11 | The leak guard missed some spellings; the corpus holds none of them | CONFIRMED | low | fixed |

## Scoring (M)

| ID | Finding | Verdict | Severity | Status |
|---|---|---|---|---|
| M1, Q10 | `make replay` ignored README, swapped tables and wrong interfaces; CI missed orphan files | CONFIRMED | medium | fixed |
| M2 | README did not show that gemini-3.1-flash-lite wrongly blamed spine1 in S06 | CONFIRMED | low to medium | fixed |
| M3, Q5 | A model that returns garbage scores 4/10 and 3/6, and no floor was shown | CONFIRMED | medium | fixed: the floor is in the tables |
| M4, Q4 | "Valid citations" counted abstentions without citations: 6/6 is really 3/3 | CONFIRMED | medium | fixed |
| M5 | The prompt revision made some dev results worse, not said in README | PARTLY CONFIRMED | low to medium | text: the top-1 of the selected model did not get worse |
| M6 | The interface was never scored | CONFIRMED | low | fixed |
| M7 | A retrieval hit counts any chunk of the right file | CONFIRMED | low | text |
| M8 | The rule latency was a fixed text; model latency leaves out retries and retrieval | CONFIRMED | low | fixed |

## Networking (N)

| ID | Finding | Verdict | Severity | Status |
|---|---|---|---|---|
| N1 | Flows were calibrated on one socket and measured on another, so their uplink labels are not valid | CONFIRMED | medium | fixed; measured again on 2026-12-22 |
| N2 | "Recovery 0 ms" covers one direction and one failure | CONFIRMED | low to medium | text, open |
| N3 | BFD never brought BGP down: on veth the other end loses carrier first | CONFIRMED | medium | text |
| N4 | The MTU fault is tested only in the direction where the sender gets an ICMP error | CONFIRMED | medium | text, open |
| N6 | S04 would pass with PostgreSQL stopped | CONFIRMED | low to medium | fixed |
| N7 | A healthy run and `verify.sh` pass while an MTU, firewall or NAT fault is active | CONFIRMED | low to medium | fixed for runs; accepted for `verify.sh` |
| N8 | A cut cable gives an abstention | CONFIRMED | low | text |
| N9 | Spine loopbacks are not announced; unknown 10/8 addresses follow the default to inet1 | CONFIRMED | low to medium | open: design change |
| N10 | The management network bypasses the edge policy | REJECTED | low | the PLAN sentence is about edge1, and this traffic never crosses it. It is the normal containerlab management network |
| N11 | p0.md says staticd does not run; it does | CONFIRMED | low | text |
| N12 | edge1 keeps announcing a default route when its uplink is down (shown with FRR 10.7.1 in a private namespace) | CONFIRMED | low | accepted: there is only one edge |
| N13 | Removing BFD from the generated configuration failed no test | CONFIRMED | low | fixed: see T3 |

## Failure paths (F)

| ID | Finding | Verdict | Severity | Status |
|---|---|---|---|---|
| F1 | A leftover fault was not noticed, and the next run got a clean label | CONFIRMED | high | fixed |
| F2 | A second Ctrl-C during the restore left the fault in place | CONFIRMED | medium to high | fixed |
| F3 | SIGHUP was not handled, nor SIGTERM in `make recovery` | CONFIRMED | high | fixed |
| F4 | Output of failed commands was saved as evidence and read as a fault | CONFIRMED | high | fixed |
| F5, Q6 | The citation check accepted " ", "e", its own header, and devices that do not exist | CONFIRMED | high | fixed |
| F6 | An abstention that names a fault scored as a right diagnosis | CONFIRMED | medium | fixed |
| F7 | Truncated and error replies with status 200 were saved for ever | CONFIRMED | medium | fixed |
| F8 | Probe flows kept running after an interruption | CONFIRMED | medium | fixed |
| F9 | Some restore errors were not reported, and no manifest was written | CONFIRMED | low to medium | fixed |
| F10 | The MTU restore stopped at the first failing interface | CONFIRMED | medium | fixed |
| F11 | `.env` comments were read as part of the value, so the secret scan could miss it | PARTLY CONFIRMED | low | fixed; `export` did not hide a value |
| F12 | Cache files could be half written; the key ignores the provider | CONFIRMED | low | fixed; the provider is accepted: the model name is in the path |
| F13 | `make freeze` deleted the corpus before writing the new one | CONFIRMED | low | fixed |
| F14 | Retry-After was ignored; short keys were not hidden | CONFIRMED | low | fixed |
| F15 | Some commands ended with a traceback | CONFIRMED | low | fixed |
| F16 | `split()` looped for ever with a very long header | CONFIRMED | low | fixed |

## README and new users (Q)

| ID | Finding | Verdict | Severity | Status |
|---|---|---|---|---|
| Q1 | `make eval` cannot work with somebody else's runs | CONFIRMED | medium | text |
| Q2 | Prompt and retrieval changed after the test evidence was committed | CONFIRMED | medium | text |
| Q3 | The `make ask` example ended with a traceback without a key | CONFIRMED | medium | fixed |
| Q7 | "Each incident was asked once" was not true for dev | CONFIRMED | medium | text |
| Q8 | `make freeze` replaces the published corpus, and README did not say so | CONFIRMED | low | text |
| Q9 | "OpenAI-compatible" hides that the model name is fixed | CONFIRMED | low | text |
| Q11 | README did not say that Docker must work without sudo | PARTLY CONFIRMED | low | text; jq was listed |
| Q12 | No run shows whether retrieval helps the diagnosis | CONFIRMED | medium | text, open |
| Q13 | "Every device", "once per second" were not exact | CONFIRMED | low | text |

## Tests (T)

230 single defects were put into the code of `p5-done`. 89 were caught by the tests, 140 were not, and 1 changed nothing. The verdicts are from an agent that put more than 90 such defects into the code after the fixes of the other findings, before the tests below were written. Only the gaps that could change a result, leak an answer or leave the lab broken were closed.

| ID | Defects that no test noticed | Verdict | Severity | Status |
|---|---|---|---|---|
| T1, T15 | "During" evidence taken after the restore, or from the wrong command | CONFIRMED, T15 partly | high | closed: a whole fake run must lead back to the injected fault |
| T2 | `make freeze` without its secret and leak checks | CONFIRMED | high | closed |
| T3 | Generated configuration: route-maps, BFD, multipath, VLANs, ASNs, firewall hook | PARTLY CONFIRMED | medium | closed: `tests/test_config.py` compares with the values of PLAN |
| T4 | Convergence checks that always succeed | CONFIRMED | medium to high | closed |
| T5 | `verify.sh` with most of its checks removed | CONFIRMED | medium to high | closed: each check fails on its own |
| T6 | Restore skipped after an interruption | REJECTED for the fixed code | n/a | closed |
| T7 | Citation check loosened | CONFIRMED | medium | closed |
| T8 | Replay that never fails, wrong model ranking | PARTLY CONFIRMED | low to medium | closed |
| T10, T11 | Fault validity limits, side effects of the restore | CONFIRMED | medium to high | closed |
| T12 | S06 that keeps evidence of leaf1, wrong sets in run-all | CONFIRMED | medium to high | closed |
| T13 | Leak guard without some fault names | PARTLY CONFIRMED | medium | closed |
| T16 | Rules that take a repair for a cause | CONFIRMED | low to medium | closed |
| T9 | Retrieval experiment: search depth, device filter, embedding (pooling, mask, prefix) | CONFIRMED | medium | recall and fusion closed, the rest open |
| T14 | `make recovery`: target, exit code, `min` instead of `max` | PARTLY CONFIRMED | medium | open, except for a flow that died |
| T17 | LLM client: which errors are retried, 503 reported as quota | CONFIRMED | low to medium | open |
| T18 | Makefile targets, `make ask` output, the probe scripts themselves, the API and the seed data | CONFIRMED | low | open |

32 defects of these kinds were put back one at a time into the final code. 31 are caught, and one changes nothing.

## Second audit, of the changed code (R)

One more agent looked only at the changes. It found nothing of high severity. Each finding was reproduced with a failing test before its fix.

| ID | Finding | Severity | Status |
|---|---|---|---|
| R1 | Ctrl-C during a restore was lost, and run-all went on injecting faults | medium | fixed (caused by the fix of F2) |
| R2 | For T02 the changed `remote-as` line never reached the model | medium | fixed (older than the audit; the text of L3 and PLAN was wrong) |
| R3 | An interruption while the probes stop left some of them running | medium | fixed |
| R4 | A probe flow that died counted as a recovery of 0 ms | medium | fixed |
| R5 | One cut or blocked reply removed a model from the evaluation | medium | fixed (caused by the fix of F7) |
| R6 | "eth1, eth2" was rejected because of the space | low | fixed (caused by the fix of F5) |
| R7 | The leak guard missed an ID at the start of a line | low | fixed |
| R8 | `.env` with a space after "=" was read wrongly | low | fixed (caused by the fix of F11) |
| R9 | An abstention with a bad quote counted under "valid citations" | low | fixed |
| R10 | A dirty lab was refused without saying what to do | low | fixed |
| R11 | Answers from a new eval run are not part of replay | low | fixed: replay checks the P4 system and the current code |
| R12 | This file had no section about the tests | low | fixed |

## Run by the owner on 2026-12-22

All of these were run. The results are in `docs/notes/p6.md`.

| For | Command | What it tells |
|---|---|---|
| N1, N2, all changed injector code | `make verify && make s01 && make recovery` | whether the new probes and checks work on the real lab, and a valid gap for web1 to api1 |
| F1 to F10 on the real lab | `make run-all && make run-test && make verify` | every scenario with the new checks. Do not run `make freeze` afterwards if the published evidence should stay |
| L1, L3, R2: answers from the current code | `make eval-dev`, then `make eval-test` | new model results: 26 calls. The test set is known now, so they are not held-out results |

## Still open

These need a decision or new work first, so there is no command yet:

- L2: a healthy run with a harmless change.
- L4, N5: symptoms (failing ping, source address) as evidence.
- N2, N4: the other direction, a failure on the far side, one without carrier loss.
- N9: announce the spine loopbacks, and a blackhole route for 10.0.0.0/8 on edge1. Both change the generated configuration and need a redeploy.
- Q12: answers with the change events alone, to see what retrieval adds.

## What nobody covered

- An interrupted or failed restore on the real lab. The normal runs of 2026-12-22 passed there, but these paths have only run against a fake lab.
- Docker commands that hang: there is no timeout, so a restore could wait for ever.
- The CI workflow on GitHub, and how the Mermaid diagram looks.
- Whether the pinned packages can still be installed when the nodes start.
- Two runs at the same time.
- Whether the 20 retrieval questions ask for the best file.
