#!/usr/bin/env bash
# P0 recovery check. Measurement lives in sim/recovery.py and sim/probe.py, shared with the
# P1b collector: UDP probe flows (one source port each) from web1 to api1, leaf1 eth1 down.
# Exit 0 only if probes crossed eth1 and the longest gap of any flow is at most 2 s.
set -uo pipefail
exec uv run python -m sim.recovery
