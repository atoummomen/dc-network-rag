# Blocker: redeploy needs sudo

## State

- The FRR `vtysh.conf` and log-directory fixes are committed and generated (see `docs/notes/p0.md`).
- The lab running now was deployed before those fixes. Verify and recovery pass on it, but the gate requires a redeploy from the fixed config.
- `sudo make down && sudo make up` needs a sudo password. This session cannot provide one.

## Exact error

```
$ sudo -n true
sudo: a password is required
```

## Commands for the user

From the repo on `phase/p0`:

```bash
sudo make down
sudo make up
make verify
make recovery
scripts/test-verify-link-down.sh
```

After that, paste the output into `docs/notes/p0.md` (replace the "Outputs" section with the redeploy results), then `make lint && make test && make gen && git diff --exit-code`. Tag `p0-done` only after all gates pass.
