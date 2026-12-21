"""Read .env. The values are secrets: never print, log or commit them."""

from dcrag.config import ROOT


def read_env() -> dict[str, str]:
    lines = (ROOT / ".env").read_text().splitlines()
    pairs = (ln.split("=", 1) for ln in lines if "=" in ln and not ln.lstrip().startswith("#"))
    return {key.strip(): value.strip().strip("\"'") for key, value in pairs}
