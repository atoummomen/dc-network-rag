#!/usr/bin/env bash
# Step 11: with leaf1 eth1 down, scripts/verify.sh must exit non-zero. The link is restored on exit.
set -uo pipefail

LEAF="clab-dc-p0-leaf1"
docker exec "$LEAF" ip link set eth1 down
trap 'docker exec "$LEAF" ip link set eth1 up' EXIT

scripts/verify.sh >/dev/null 2>&1
status=$?
if [[ $status -ne 0 ]]; then
  echo "PASS  verify exits non-zero with leaf1 eth1 down (exit $status)"
  exit 0
fi
echo "FAIL  verify exited 0 with leaf1 eth1 down"
exit 1
