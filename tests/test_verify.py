import os
import shutil
import subprocess
import time
from pathlib import Path

import pytest

VERIFY = Path(__file__).resolve().parents[1] / "scripts" / "verify.sh"
needs_jq = pytest.mark.skipif(shutil.which("jq") is None, reason="verify.sh needs jq")

# Fake docker: every check passes once CONVERGE_AFTER seconds have passed since the first call.
# CONVERGE_AFTER=-1 never converges.
STUB = r"""#!/usr/bin/env bash
state="$STUB_DIR/start"
[[ -f $state ]] || date +%s > "$state"
ok=0
if [[ $CONVERGE_AFTER -ge 0 && $(( $(date +%s) - $(cat "$state") )) -ge $CONVERGE_AFTER ]]; then ok=1; fi
cmd="$*"
n=2; [[ $2 == *spine* ]] && n=4  # spines peer with 3 leaves + edge1; leaves and edge1 with 2 spines
case "$cmd" in
  *running-config*) for _ in $(seq $n); do echo " remote-as 65000"; done ;;
  *"bgp ipv4 unicast summary"*)
    st=Active; [[ $ok -eq 1 ]] && st=Established
    peers=""; for i in $(seq $n); do peers+="\"p$i\":{\"state\":\"$st\"},"; done
    echo "{\"peers\":{${peers%,}}}" ;;
  *"bfd peers"*)
    s=down; [[ $ok -eq 1 ]] && s=up
    items=""; for _ in $(seq $n); do items+="{\"status\":\"$s\"},"; done
    echo "[${items%,}]" ;;
  *"ip route"*)
    p=$(awk '{print $(NF-1)}' <<<"$cmd")
    a=false; [[ $ok -eq 1 ]] && a=true
    echo "{\"$p\":[{\"nexthops\":[{\"active\":$a},{\"active\":$a}]}]}" ;;
  *ping*) [[ $ok -eq 1 ]] ;;
esac
"""


def run_verify(
    tmp_path: Path, converge_after: int, deadline: int
) -> tuple[subprocess.CompletedProcess[str], float]:
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(STUB)
    docker.chmod(0o755)
    env = {
        **os.environ,
        "PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
        "STUB_DIR": str(tmp_path),
        "CONVERGE_AFTER": str(converge_after),
        "VERIFY_INTERVAL": "1",
        "VERIFY_DEADLINE": str(deadline),
    }
    t0 = time.monotonic()
    proc = subprocess.run(
        ["bash", str(VERIFY)], check=False, env=env, capture_output=True, text=True, timeout=120
    )
    return proc, time.monotonic() - t0


@needs_jq
def test_verify_waits_for_convergence_then_passes(tmp_path: Path) -> None:
    proc, elapsed = run_verify(tmp_path, converge_after=3, deadline=30)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "VERIFY OK" in proc.stdout
    assert elapsed >= 2, elapsed


@needs_jq
def test_verify_fails_at_deadline_when_link_never_converges(tmp_path: Path) -> None:
    proc, elapsed = run_verify(tmp_path, converge_after=-1, deadline=3)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    assert "VERIFY FAILED" in proc.stdout
    assert any(line.startswith("FAIL  ") for line in proc.stdout.splitlines())
    assert elapsed >= 3, elapsed
