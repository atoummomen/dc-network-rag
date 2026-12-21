from pathlib import Path
from typing import Any

import yaml

from topology.generate import OUT, TOPO_FILE, prepare_runs, render


def topo() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(TOPO_FILE.read_text())
    return data


def test_render_is_deterministic() -> None:
    assert render(topo()) == render(topo())


def test_committed_files_match_render() -> None:
    # Same check as `git diff --exit-code` after `make gen`: nothing on disk is stale.
    for path, text in render(topo()).items():
        assert Path(path).read_text() == text, path


def test_run_dirs_are_writable(tmp_path: Path) -> None:
    prepare_runs(topo(), tmp_path)
    for router in topo()["routers"]:
        log_dir = tmp_path / "dc-p0" / router
        assert log_dir.is_dir(), log_dir
        assert log_dir.stat().st_mode & 0o777 == 0o777, log_dir


def test_frr_log_is_readable_by_host_user(tmp_path: Path) -> None:
    # FRR (uid 100) reuses an existing frr.log, so the host user can read it without sudo.
    prepare_runs(topo(), tmp_path)
    for router in topo()["routers"]:
        log = tmp_path / "dc-p0" / router / "frr.log"
        assert log.is_file(), log
        assert log.stat().st_mode & 0o777 == 0o666, log


def test_edge_default_route_waits_for_address_then_names_device() -> None:
    # eth3's address is applied by FRR after exec may start, so the script must wait for it first.
    lines = (OUT / "edge1" / "setup.sh").read_text().splitlines()
    routes = [i for i, line in enumerate(lines) if line.startswith("ip route replace default")]
    waits = [i for i, line in enumerate(lines) if "192.0.2.1/30" in line]
    assert len(routes) == 1, lines
    assert "via 192.0.2.2 dev eth3" in lines[routes[0]], lines[routes[0]]
    assert waits and waits[0] < routes[0], lines


def test_edge_default_originate_to_both_spines() -> None:
    text = (OUT / "edge1" / "frr.conf").read_text()
    for spine_ip in ("10.0.3.0", "10.0.3.2"):
        assert f"neighbor {spine_ip} default-originate" in text, spine_ip
