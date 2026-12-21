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
| N1 | Flows were calibrated on one socket and measured on another, so their uplink labels are not valid | CONFIRMED | medium | fixed, open: measure again |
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
| N13 | Removing BFD from the generated configuration failed no test | CONFIRMED | low | see Tests |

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
