import re
from pathlib import Path
from typing import Any

import yaml

from topology.generate import OUT, TOPO_FILE, prepare_runs, render

ROOT = Path(__file__).resolve().parents[1]


def topo() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(TOPO_FILE.read_text())
    return data


def rendered() -> dict[Path, str]:
    return render(topo())


def text_of(name: str) -> str:
    return rendered()[OUT / name]


def test_service_images_are_pinned_by_digest() -> None:
    images = topo()["images"]
    for key in ("nginx", "python", "postgres"):
        assert "@sha256:" in images[key], key
        assert "latest" not in images[key], key


def test_db_firewall_accepts_only_api1_on_5432() -> None:
    fw = text_of("db1/firewall.nft")
    accept = "tcp dport 5432 ip saddr 10.10.20.11 accept"
    drop = "tcp dport 5432 drop"
    assert accept in fw and drop in fw
    assert fw.index(accept) < fw.index(drop)  # accept is checked before the drop
    assert "dport 5432" not in fw.replace(accept, "").replace(drop, "")


def test_web_proxies_api_under_api_prefix_on_8000() -> None:
    conf = text_of("web1/default.conf")
    assert "location /api/" in conf
    assert "proxy_pass http://10.10.20.11:8000/;" in conf


def test_edge_nat_dnat_masquerade_and_default_drop() -> None:
    nat = text_of("edge1/nat.nft")
    assert "ip daddr 192.0.2.1 tcp dport 80 dnat to 10.10.10.11:80" in nat
    assert 'oifname "eth3" ip saddr 10.0.0.0/8 masquerade' in nat
    assert "policy drop" in nat
    assert "ct state established,related accept" in nat


def test_edge_loads_nat_after_default_route() -> None:
    setup = text_of("edge1/setup.sh")
    assert "nft -f /etc/dc/nat.nft" in setup
    assert setup.index("ip route replace default") < setup.index("nft -f /etc/dc/nat.nft")


def test_inet1_traffic_loop_requests_edge_api_into_run_dir() -> None:
    setup = text_of("inet1/setup.sh")
    assert "http://192.0.2.1/api/items" in setup
    assert "/var/log/traffic/requests.log" in setup
    assert "../../data/runs/dc-p0/inet1:/var/log/traffic" in text_of("dc-p0.clab.yml")


def test_inet1_run_dir_is_created(tmp_path: Path) -> None:
    prepare_runs(topo(), tmp_path)
    assert (tmp_path / "dc-p0" / "inet1").is_dir()


def test_seed_has_three_rows() -> None:
    seed = (ROOT / "services" / "db" / "seed.sql").read_text()
    assert len(re.findall(r"\(\d+, '", seed)) == 3


def test_password_is_never_rendered() -> None:
    for path, text in rendered().items():
        # A literal value would follow "=" directly; reading it with $(cat ...) is allowed.
        assert not re.search(r"PASSWORD=[A-Za-z0-9]", text), path
    # The secret reaches containers only as a bind of data/secrets, never as file content.
    assert "../../data/secrets/db_password:/run/secrets/db_password:ro" in text_of("dc-p0.clab.yml")


def test_env_example_lists_db_password_empty() -> None:
    lines = (ROOT / ".env.example").read_text().splitlines()
    assert "DB_PASSWORD=" in lines
    assert ".env" in (ROOT / ".gitignore").read_text().splitlines()


def test_api1_keeps_container_alive_after_setup() -> None:
    # The python image's default command is a REPL that exits without a TTY.
    clab = text_of("dc-p0.clab.yml")
    api_block = clab.split("    api1:")[1].split("    db1:")[0]
    assert "cmd: sleep infinity" in api_block
