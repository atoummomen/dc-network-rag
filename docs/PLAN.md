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
