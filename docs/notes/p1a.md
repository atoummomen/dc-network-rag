# P1a: services, db1 firewall, edge NAT, inet1 traffic

Branch `phase/p1a` from `phase/p0`. Scope: services, NAT and traffic only. No scenarios, injection, collection or ground truth (P1b).

Status: implemented and checked standalone. The live gate is still to run: the owner redeploys (see `docs/notes/blocker.md`).

## Pinned images

| Node | Image | Digest |
|---|---|---|
| web1 | nginx:1.27.5-alpine3.21 | sha256:65645c7bb6a0661892a8b03b89d0743208a18dd2f3f17a54ef4b76fb8e2f2a10 |
| api1 | python:3.12.10-alpine3.21 | sha256:9c51ecce261773a684c8345b2d4673700055c513b4d54bc0719337d3e4ee552e |
| db1 | postgres:16.9-alpine3.21 | sha256:36e8aabaa6fa6037537cff64011fa45a200fe2ba202141b9aca48cff3df7ad42 |
| inet1 | alpine:3.20 (unchanged) | not pinned by digest (as in P0) |
| edge1, spines, leaves | quay.io/frrouting/frr:10.7.1 (unchanged) | sha256:e995beaa50fdc9edb35eadcfefa29b7f062cc06f2b812613789b68fa541554d2 |

The digests were resolved with `docker pull` on this machine. All three images contain `ping`, `nc` (busybox), and `sh`. The postgres and api images also have `pip` and `psql` (psql only in postgres).

## Packages installed at boot

These are installed inside the containers at boot, before each node removes its management default route. They run as root in the container, with no sudo on the host. Versions are pinned.

| Node | Package | Version | Why |
|---|---|---|---|
| db1 | nftables | 1.1.1-r0 (alpine 3.21 repo) | The postgres image has no `nft`, and the firewall needs it. |
| edge1 | nftables | 1.1.3-r0 (FRR image's alpine repo) | The FRR image has no `nft`, and the NAT needs it. |
| inet1 | curl | 8.14.1-r2 (alpine 3.20 repo) | alpine:3.20 has no `curl`; the loop and the owner's gate command use it. |
| api1 | fastapi | 0.115.6 | Pinned in the setup script. |
| api1 | uvicorn | 0.32.1 | Pinned in the setup script. |
| api1 | psycopg[binary] | 3.2.3 | Pinned in the setup script. |

Installs need the package mirrors while the management route still exists. If a mirror is unreachable, the node's setup fails; `make verify` will then report the missing service. Pinned apk versions are removed from mirrors over time, so a future redeploy may need the pins updated.

## Decisions

- **Hosts no longer all use alpine:3.20.** web1, api1 and db1 use the pinned service images above. PLAN.md's "Hosts: alpine:3.20" still holds for inet1. PLAN.md was not changed; the owner's message is the spec for these services.
- **Secrets.** `make up` writes `data/secrets/db_password` from `.env` (mode 600, gitignored) and binds it into db1 (`POSTGRES_PASSWORD_FILE`) and api1. The password never enters the generated tree (`test_password_is_never_rendered`).
- **Port 5432 firewall.** db1 `accept` for `ip saddr 10.10.20.11`, then `drop` for the rest of 5432. Other ports stay `accept`, so P0 ping checks keep working.
- **Edge NAT.** DNAT 192.0.2.1:80 to 10.10.10.11:80. Masquerade 10.0.0.0/8 out of eth3. Forward policy `drop` with explicit allows: established/related; inbound to web1:80; inbound ICMP echo request to 10.0.0.0/8 (for the P0 host-to-inet1 ping checks); outbound from 10.0.0.0/8 through eth3.
- **Traffic loop.** inet1 runs `curl` once per second against `http://192.0.2.1/api/items` and appends to `data/runs/dc-p0/inet1/requests.log`. Each line: UTC timestamp, the body, then `HTTP <code>`.
- **api1 runs with `cmd: sleep infinity`.** The python image's default command is a REPL that exits without a TTY. The uvicorn process is started by the setup script.

## Rejected alternatives

- **Baking the packages into a local image with `docker build`.** Rejected. It adds a build step to the owner's workflow and a second source of truth. Boot-time installs with pinned versions are simpler.
- **Passing `DB_PASSWORD` to containerlab through `${VAR}` expansion or `sudo env`.** Rejected. It relies on how sudo handles the environment, and the value would show in the process list. A bind of a file is explicit.
- **Storing the password in the generated tree.** Rejected. Generated files are committed.
- **Hand-written app code in `topology/templates/`.** Rejected. The app is not generated config, so it lives in `services/`.
- **Splitting into the requested nine commits.** The generator, the topology hosts and the templates are shared. Each separate step would not render on its own, so the services changes are one commit. Pins, tests and notes are separate.

## Checks run here (standalone, not the lab)

The lab was not deployed, because `sudo` is needed. The checks below use containers on a scratch docker network named `p1test`, now removed.

```
$ make data/secrets/db_password && stat -c '%a %s' data/secrets/db_password
600 32
```

Seeded table, through psql inside the postgres container:

```
 id |  name  | qty 
----+--------+-----
  1 | switch |  12
  2 | cable  | 300
  3 | rack   |   4
(3 rows)
```

FastAPI on api1, queried from inside its container:

```
[{"id":1,"name":"switch","qty":12},{"id":2,"name":"cable","qty":300},{"id":3,"name":"rack","qty":4}]
```

nft syntax, using the generated files:

```
FIREWALL_SYNTAX_OK
NAT_SYNTAX_OK
```

nginx config, using the generated `default.conf`:

```
nginx: the configuration file /etc/nginx/nginx.conf syntax is ok
nginx: configuration file /etc/nginx/nginx.conf test is successful
```

Firewall behaviour on 5432, with the same rule set and the test api address substituted for 10.10.20.11:

```
api -> db:
172.18.0.2 (172.18.0.2:5432) open
rc=0
web -> db (expect drop):
nc: 172.18.0.2 (172.18.0.2:5432): Operation timed out
rc=1
```

nginx to FastAPI, through the proxy, on the test network:

```
static 200
[{"id":1,"name":"switch","qty":12},...] HTTP 200
```

The traffic line format, against an absent path:

```
2026-12-21T19:20:05Z {"detail":"Not Found"} HTTP 404
```

Generator and tests (`make lint`, `make test`):

```
All checks passed!          (ruff check)
13 files already formatted  (ruff format --check)
Success: no issues found in 6 source files   (mypy)
24 passed                   (pytest)
```

## Not verified here

- The live lab: containerlab deploy, the routing, and `make verify`. The owner runs these.
- The gate's three checks (inet1 curl through the edge, web1 and api1 to 5432) need the deployed fabric.
- Whether containerlab accepts `env:` and `cmd:` on these nodes as rendered (it accepted the earlier P0 file).
- The NAT and forwarding path end to end. The rules pass `nft -c`, and the firewall was tested on its own, but the edge NAT was not exercised with routing.

## Commits

- 450b902 chore(images): pin service images and record digests
- 2254972 feat(services): nginx, FastAPI, PostgreSQL, db1 firewall, edge NAT and inet1 loop
- f4d0c86 test(p1a): generator output checks for services, firewall, NAT and traffic
- docs(notes): this file and `docs/notes/blocker.md`

Not pushed. Not tagged.

## Review fixes

Finding 1 (edge forward chain) is not applied. `docs/notes/conflicts.md` explains why: `scripts/verify.sh` needs inbound ICMP from the WAN to 10.0.0.0/8 (inet1 is a ping source), and PLAN.md's P0 deliverable requires inet1 to reach the host addresses. Findings 2 and 3 are done.

Commits on this pass:

- cfed506 fix(hosts): fail fast in setup scripts, fail closed on db1 firewall
- cc27a3e docs(plan): update host-image line and edge forward policy
- 318ee10 test(p1a): regression tests for review findings
- docs(notes): this section and `docs/notes/conflicts.md`

Gate output, verbatim:

```
$ make lint
uv run ruff check .
All checks passed!
uv run ruff format --check .
14 files already formatted
uv run mypy
Success: no issues found in 6 source files
LINT_RC=0

$ make test
uv run pytest -q
...........................                                              [100%]
27 passed in 7.55s
TEST_RC=0

$ make gen && git diff --exit-code && echo GEN_DIFF_CLEAN
uv run python topology/generate.py
GEN_DIFF_CLEAN
```

`sh -n` on each generated setup.sh (ten files, syntax only): no errors.

nft syntax with the lab's nftables version (1.1.1-r0), standalone container with NET_ADMIN only:

```
nftables-1.1.1-r0 x86_64 {nftables} (GPL-2.0-or-later) [installed]
FIREWALL_NFT_CHECK_OK
NAT_NFT_CHECK_OK
```

Fail-closed check: rendered db1 setup.sh, nft absent, default route present, apk repository unreachable (the install cannot succeed):

```
before: default via 172.17.0.1 dev eth0 
172.17.0.0/16 dev eth0 scope link  src 172.17.0.2 
+ set -e
+ apk add --no-cache -q 'nftables=1.1.1-r0'
ERROR: unable to select packages:
  nftables (no such package):
    required by: world[nftables=1.1.1-r0]
setup exit=1
after:  default via 172.17.0.1 dev eth0 
172.17.0.0/16 dev eth0 scope link  src 172.17.0.2 
```

The script exits 1 at the install, before `ip route del`, and the default route is still there.

## Review fixes, forward rule

Resolved with option A. Full reasoning and rejected options B and C: `docs/notes/conflicts.md`. The PLAN.md Edge NAT subsection now states the same chain.

Evidence: `scripts/verify.sh` line 8 sets `HOSTS=(web1 api1 db1 inet1)`, and lines 51-52 ping every destination from every source, so inet1 must reach the three fabric host addresses across edge1.

Rendered forward chain (`topology/generated/edge1/nat.nft`), verbatim:

```
    chain forward {
        type filter hook forward priority filter; policy drop;
        ct state established,related accept
        iifname "eth3" ip daddr 10.10.10.11 tcp dport 80 accept
        iifname "eth3" ip daddr 10.0.0.0/8 icmp type echo-request accept
        ip saddr 10.0.0.0/8 oifname "eth3" icmp type echo-request accept
    }
```

The chain has four rules after `policy drop`. The earlier note said five. The template had four before this change too, so no rule was added.

Gate output, verbatim:

```
$ make lint
uv run ruff check .
All checks passed!
uv run ruff format --check .
14 files already formatted
uv run mypy
Success: no issues found in 6 source files
LINT_RC=0

$ make test
30 passed in 7.61s
TEST_RC=0

$ make gen && git diff --exit-code
(before the commits) GEN_TREE_DIFF_RC=1: the nat.nft change was not yet committed
(after the commits)  GEN_TREE_CLEAN

$ sh -n topology/generated/*/setup.sh
(no output: all ten scripts parse)

$ nft -c -f nat.nft (postgres:16.9-alpine3.21 image, nftables=1.1.1-r0, NET_ADMIN only)
nftables-1.1.1-r0 x86_64 {nftables} (GPL-2.0-or-later) [installed]
NAT_NFT_CHECK_OK
NFT_RC=0
```

## Live gate result (owner run)

The owner deployed the lab on 2026-12-21: `containerlab deploy` at 22:57:03, setup finished at 22:58:39. The owner ran the commands from `docs/notes/blocker.md`, and the lab was left running.

- `make verify`: VERIFY OK. BGP 8/8, BFD 8/8, all ECMP checks show 2 paths, and all 15 host-to-host and host-to-inet1 checks PASS.
- inet1 through edge1: `curl http://192.0.2.1/api/items` returned three rows (switch 12, cable 300, rack 4).
- Firewall, web1 to db1 port 5432: "Operation timed out" (blocked, as required).
- Firewall, api1 to db1 port 5432: "open" (allowed, as required).
- inet1 request loop: `requests.log` shows HTTP 200 on consecutive seconds.
