#!/usr/bin/env bash
# Measure fabric recovery when leaf1 eth1 (its spine1 uplink) goes down.
# web1 pings api1 every 100 ms; recovery time = longest run of lost probes x 100 ms.
# Exits 1 if recovery is above the 2 s target.
set -uo pipefail

LAB=dc-p0
SRC="clab-$LAB-web1"
LEAF="clab-$LAB-leaf1"
DST=10.10.20.11
LOG=/tmp/recovery-ping.log
TARGET_MS=2000

# Parses the ping log (stdin). Probes are numbered from 1; the summary gives how many were sent.
PARSE='
import re, sys
text = sys.stdin.read()
sent = int(re.search(r"(\d+) packets transmitted", text).group(1))
got = {int(s) for s in re.findall(r"seq=(\d+)", text)}
missing = sorted(set(range(1, sent + 1)) - got)
longest = run = 0
prev = None
for m in missing:
    run = run + 1 if prev is not None and m == prev + 1 else 1
    longest = max(longest, run)
    prev = m
recovery_ms = longest * 100
print(f"probes sent {sent}, lost {len(missing)}, longest loss run {longest}")
print(f"measured recovery: {recovery_ms} ms (target <= {sys.argv[1]} ms)")
sys.exit(0 if recovery_ms <= int(sys.argv[1]) else 1)
'

docker exec "$SRC" rm -f "$LOG"
docker exec -d "$SRC" sh -c "ping -i 0.1 -W 1 $DST > $LOG 2>&1"
sleep 3
docker exec "$LEAF" ip link set eth1 down
sleep 5
docker exec "$SRC" pkill -INT ping
docker exec "$LEAF" ip link set eth1 up

docker exec "$SRC" cat "$LOG" | python3 -c "$PARSE" "$TARGET_MS"
status=$?
if [[ $status -eq 0 ]]; then echo "RECOVERY OK"; else echo "RECOVERY FAILED"; fi
exit $status
