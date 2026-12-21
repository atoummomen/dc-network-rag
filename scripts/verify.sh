#!/usr/bin/env bash
# Check the live P0 fabric against docs/PLAN.md. Exits 1 on any failure.
set -uo pipefail

LAB=dc-p0
ROUTERS=(spine1 spine2 leaf1 leaf2 leaf3 edge1)
LEAVES=(leaf1 leaf2 leaf3)
HOSTS=(web1 api1 db1 inet1)
declare -A LOOPBACK=([leaf1]=10.255.0.11 [leaf2]=10.255.0.12 [leaf3]=10.255.0.13)
declare -A SUBNET=([leaf1]=10.10.10.0/24 [leaf2]=10.10.20.0/24 [leaf3]=10.10.30.0/24)
declare -A HOST_ADDR=([web1]="10.10.10.11" [api1]="10.10.20.11" [db1]="10.10.30.11" [inet1]="192.0.2.2 203.0.113.10")

fails=0
pass() { echo "PASS  $*"; }
fail() { echo "FAIL  $*"; fails=$((fails + 1)); }
vtysh() { docker exec "clab-$LAB-$1" vtysh -c "$2"; }

# One pass over every check. Prints PASS/FAIL lines and sets $fails.
checks() {
fails=0

# 8 eBGP sessions and 8 BFD sessions; each session is seen from both ends (16 ends).
total_bgp=0
total_bfd=0
for r in "${ROUTERS[@]}"; do
  configured=$(docker exec "clab-$LAB-$r" vtysh -c 'show running-config' | grep -c ' remote-as')
  est=$(vtysh "$r" 'show bgp ipv4 unicast summary json' |
    jq '[(.peers // {})[] | select(.state == "Established")] | length' 2>/dev/null || echo 0)
  bfd=$(vtysh "$r" 'show bfd peers json' | jq '[.[]? | select(.status == "up")] | length' 2>/dev/null || echo 0)
  total_bgp=$((total_bgp + est))
  total_bfd=$((total_bfd + bfd))
  if [[ $est -eq $configured ]]; then pass "$r BGP Established $est/$configured"; else fail "$r BGP Established $est/$configured"; fi
  if [[ $bfd -eq $configured ]]; then pass "$r BFD up $bfd/$configured"; else fail "$r BFD up $bfd/$configured"; fi
done
if [[ $total_bgp -eq 16 ]]; then pass "BGP sessions: $((total_bgp / 2))/8"; else fail "BGP sessions: $((total_bgp / 2))/8 (want 8)"; fi
if [[ $total_bfd -eq 16 ]]; then pass "BFD sessions: $((total_bfd / 2))/8"; else fail "BFD sessions: $((total_bfd / 2))/8 (want 8)"; fi

# Every leaf has 2 active ECMP paths to every other leaf's loopback and VLAN subnet.
for l in "${LEAVES[@]}"; do
  for m in "${LEAVES[@]}"; do
    [[ $l == "$m" ]] && continue
    for p in "${LOOPBACK[$m]}/32" "${SUBNET[$m]}"; do
      n=$(vtysh "$l" "show ip route $p json" |
        jq --arg p "$p" '[(.[$p] // [])[] | .nexthops[]? | select(.active == true)] | length' 2>/dev/null || echo 0)
      if [[ $n -eq 2 ]]; then pass "$l ECMP to $p: $n paths"; else fail "$l ECMP to $p: $n paths (want 2)"; fi
    done
  done
done

# Each host reaches every address of every other host.
for src in "${HOSTS[@]}"; do
  for dst in "${HOSTS[@]}"; do
    [[ $src == "$dst" ]] && continue
    for addr in ${HOST_ADDR[$dst]}; do
      if docker exec "clab-$LAB-$src" ping -c 2 -W 2 "$addr" >/dev/null 2>&1; then
        pass "$src -> $dst $addr"
      else
        fail "$src -> $dst $addr unreachable"
      fi
    done
  done
done

}

# Re-check every 5 s until all pass or 120 s pass. VERIFY_* overrides exist for tests only.
interval=${VERIFY_INTERVAL:-5}
deadline=${VERIFY_DEADLINE:-120}
start=$(date +%s%N)  # nanoseconds: $SECONDS is whole seconds and can end the wait early
while :; do
  out=$(checks)
  fails=$(grep -c '^FAIL' <<<"$out")
  if [[ $fails -eq 0 ]]; then
    echo "$out"
    echo "VERIFY OK"
    exit 0
  fi
  if (( $(date +%s%N) - start >= deadline * 1000000000 )); then
    grep '^FAIL' <<<"$out"
    echo "VERIFY FAILED: $fails check(s) after ${deadline}s"
    exit 1
  fi
  sleep "$interval"
done
