from pathlib import Path
from typing import Any

import yaml

from topology.generate import TOPO_FILE, prepare_runs, render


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
