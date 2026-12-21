# Blocker: live lab cannot start from this session

## What is blocked

Everything that needs root: sysctl changes, `sudo make up`, `make verify` on a live lab, `make recovery`, the link-down test (step 11), and the notes output (step 12). Containerlab needs root to create network namespaces and veth pairs.

## Exact error

```
$ sudo -n true
sudo: a password is required
$ sudo sysctl -w fs.inotify.max_user_instances=64000 fs.inotify.max_user_watches=1048576
sudo: a terminal is required to read the password; either use the -S option to read from standard input or configure an askpass helper
```

## Current state

- Host tools: docker 29.1.3, containerlab 0.77.0, uv 0.13.8, ruff 0.17.8, mypy 2.5.0, pytest 9.2.0, git 2.43.0. All present.
- inotify: `fs.inotify.max_user_instances=128`, `max_user_watches=65536`. Target values not applied.
- Generated lab file parses in containerlab (bind paths exist after `make gen`).
- Lint, unit tests and `make gen` idempotency pass.

## Commands for the user

Run these in a terminal on the host:

```bash
sudo sysctl -w fs.inotify.max_user_instances=64000 fs.inotify.max_user_watches=1048576
printf 'fs.inotify.max_user_instances=64000\nfs.inotify.max_user_watches=1048576\n' | sudo tee /etc/sysctl.d/99-inotify.conf
```

Then, from the repo on `phase/p0`:

```bash
sudo make up
make verify
make recovery
```

`make up` needs `sudo`, so it stays with the user unless the session is given sudo.
