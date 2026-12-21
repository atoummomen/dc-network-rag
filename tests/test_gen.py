from pathlib import Path
from typing import Any

import yaml

from topology.generate import TOPO_FILE, render


def topo() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(TOPO_FILE.read_text())
    return data


def test_render_is_deterministic() -> None:
    assert render(topo()) == render(topo())


def test_committed_files_match_render() -> None:
    # Same check as `git diff --exit-code` after `make gen`: nothing on disk is stale.
    for path, text in render(topo()).items():
        assert Path(path).read_text() == text, path
