# Blocker: the live FRR log still has the old permissions

## What is done

The fix is committed on `fix/log-permissions` (`topology/generate.py`). `make gen` now creates each router's `frr.log` with mode `666` before deploy, and it never touches a log FRR already owns.

## What is blocked

The running lab was deployed before the fix. Its `data/runs/dc-p0/<router>/frr.log` files are owned by uid 100 with mode `600`, so the host user cannot read them. Replacing them needs a redeploy. `sudo make down` and `sudo make up` need root, and this session does not have it.

## Commands for the owner

Run these from the repo on `fix/log-permissions`:

```bash
sudo make down
rm data/runs/dc-p0/*/frr.log
make gen
sudo make up
cat data/runs/dc-p0/spine1/frr.log
```

`rm` works without sudo, because the host user owns the directories. After `sudo make down`, FRR no longer holds the files. The last `cat` should work without sudo. Then run `make verify` and `make recovery`.
