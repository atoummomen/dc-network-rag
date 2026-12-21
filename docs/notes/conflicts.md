# P2: stopped, docs/PLAN.md does not define it

Status: open. Nothing of P2 was built.

The request says to read the P2 gate in docs/PLAN.md section 3, and to stop if P2 has no defined gate or deliverable list. docs/PLAN.md has no numbered sections and does not mention P2, ingestion, Qdrant, embeddings or recall:

```
$ grep -n -i 'P2\|qdrant\|ingest\|embedding\|recall' docs/PLAN.md
(no output, rc=1)
```

To unblock: add a P2 section with the deliverables and gate, or confirm that B1 to B5 in the request are the P2 spec.

Decide these at the same time:

1. **Ground-truth leak.** `injection.json` and `manifest.json` in each run directory name the fault and node. B1 lists manifests as an ingestion source. Should the fault fields be left out of the chunks?
2. **Missing faults.** S03 and S05 are `invalid_fault` (see `docs/notes/p1b2.md`), so a gold set built now has no valid mtu_mismatch or nat_missing run.
3. **Pins.** The Qdrant image digest, the exact bge-small model and the chunk size are not specified.
