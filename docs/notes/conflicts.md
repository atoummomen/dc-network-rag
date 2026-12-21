# Review finding 1 (edge forward chain): conflicts, not applied

Status: not applied. `topology/templates/nat.nft.j2` is unchanged. Findings 2 and 3 and their tests are done (see `docs/notes/p1a.md`, "Review fixes").

## What the finding asks

Remove `iifname "<wan>" ip daddr 10.0.0.0/8 icmp type echo-request accept` from the edge forward chain. Narrow `ip saddr 10.0.0.0/8 oifname "<wan>" accept` to ICMP echo-request only. The chain would then be exactly three rules after `policy drop`.

## Why it conflicts

1. **scripts/verify.sh needs inbound ICMP.** Its host-to-host matrix uses inet1 as a source (`HOSTS` includes inet1; `for src in "${HOSTS[@]}"`). Each source pings every destination's address, so inet1 pings 10.10.10.11, 10.10.20.11 and 10.10.30.11 across the edge's WAN interface. Without the inbound echo-request rule, those three checks fail. The finding's claim that "no check in scripts/verify.sh needs it" does not hold for the current script.
2. **docs/PLAN.md P0 deliverable.** "web1, api1, db1 and inet1 reach each other's host addresses across the fabric" applies to inet1 too. The inbound echo-request rule is what allows this, so removing it breaks a P0 deliverable.

Everything else in the three-rule chain works: the DNAT path, the masquerade, and the outbound echo-request rule.

## Options for the owner

- **A (recommended):** keep the inbound ICMP echo-request rule for 10.0.0.0/8 and narrow only the outbound rule. The chain then has four rules, not three.
- **B:** keep the three-rule chain and change `scripts/verify.sh` so inet1 is not a ping source. This drops the inet1-to-host checks, so the PLAN deliverable is no longer covered by verify.
- **C:** keep the three-rule chain and also stop inet1 from being a ping target. This weakens the PLAN deliverable and is not recommended.

I did not pick one, because it changes a P0 gate. Tell me which option to apply, or confirm that PLAN.md's deliverable is being changed.
