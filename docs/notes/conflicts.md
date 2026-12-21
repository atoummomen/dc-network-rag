# Edge forward-rule conflict: RESOLVED (option A)

Status: resolved on `phase/p1a`. The forward chain in `topology/templates/nat.nft.j2` is now the four rules listed in `docs/PLAN.md`, "Edge NAT (P1a)". The earlier conflict note described the chain as five rules; the template had four, and it has four now.

## The conflict

The review finding asked to remove the inbound ICMP rule from the WAN into 10.0.0.0/8 and to narrow the outbound rule to ICMP. The finding said no check needed the inbound rule. That was wrong, as this evidence shows:

- `scripts/verify.sh` line 8: `HOSTS=(web1 api1 db1 inet1)`.
- `scripts/verify.sh` lines 51-52: `for src in "${HOSTS[@]}"` pings every destination from every source, so inet1 is a source and pings the three fabric host addresses (10.10.10.11, 10.10.20.11, 10.10.30.11) across edge1.
- PLAN.md P0 deliverables: web1, api1, db1 and inet1 reach each other's host addresses across the fabric.

## Resolution: option A (applied)

Keep the inbound ICMP echo-request rule (inet1 to the fabric hosts). Narrow only the outbound rule to ICMP echo-request. Nothing else crosses the edge in either direction, so this is the smallest chain that satisfies verify.sh and the P0 deliverable.

## Rejected options

- **B: keep the three-rule chain, and remove inet1 as a ping source in verify.sh.** Rejected: it drops the inet1-to-host checks, so the P0 deliverable is no longer covered by the gate.
- **C: keep the three-rule chain, and remove inet1 as a ping target.** Rejected: inet1 would no longer be reachable by the fabric hosts, which weakens the same P0 deliverable.
