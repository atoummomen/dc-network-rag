# Blocker: redeploy needed to apply two fixes

Fixes committed on `fix/edge-default-route` (on top of `fix/log-permissions`):

- edge1 default route waits for its address, then `ip route replace default via 192.0.2.2 dev eth3`.
- frr.log readable by the host user (generator creates the log with mode 666 for new labs).

The running lab predates both fixes. Applying them needs `sudo`, which this session does not have. Run from the repo on `fix/edge-default-route`:

```bash
sudo make down
rm data/runs/dc-p0/*/frr.log
make gen
sudo make up
cat data/runs/dc-p0/spine1/frr.log
make verify
make recovery
```

`rm` needs no sudo, because the host user owns those directories. After the redeploy, paste the `make verify` output into `docs/notes/p0.md` (replace the partial check), then run `make lint && make test && make gen && git diff --exit-code`.
