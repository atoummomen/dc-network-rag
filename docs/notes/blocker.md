# Blocker: P1a live gate needs a redeploy (owner runs, needs sudo)

Branch `phase/p1a`. The code is committed and checked standalone (see `docs/notes/p1a.md`). The gate needs the lab redeployed with the new config. I did not run `sudo`.

Before you start: `.env` must exist with `DB_PASSWORD` set (it does on this machine; it is gitignored). `make up` creates `data/secrets/db_password` from it and fails if it is empty.

Run these in the repo on `phase/p1a`:

```bash
sudo make down
```

```bash
rm -f data/runs/dc-p0/*/frr.log
```

```bash
make gen
```

```bash
sudo make up
```

```bash
sleep 60; make verify
```

```bash
docker exec clab-dc-p0-inet1 curl -s http://192.0.2.1/api/items
```

```bash
docker exec clab-dc-p0-web1 nc -zv -w 3 10.10.30.11 5432
```

```bash
docker exec clab-dc-p0-api1 nc -zv -w 3 10.10.30.11 5432
```

Expected:

- `make verify` ends with `VERIFY OK`.
- The curl prints JSON rows from `inventory.items`.
- The web1 `nc` is refused or times out (the firewall works).
- The api1 `nc` reports the port open (the allowed path works).

Also check the traffic loop, which runs without a command:

```bash
tail -3 data/runs/dc-p0/inet1/requests.log
```

Then run the checks before you answer:

```bash
make lint && make test && make gen && git diff --exit-code
```

If any gate check fails twice, or a container exits, write the output to `docs/notes/conflicts.md` and stop.
