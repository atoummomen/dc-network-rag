"""Read .env. The values are secrets: never print, log or commit them."""

import re

from dcrag.config import ROOT

LINE = re.compile(r"""\s*(?:export\s+)?(\w+)=\s*(?:"([^"]*)"|'([^']*)'|(.*?))(?:\s+#.*)?\s*""")


def read_env() -> dict[str, str]:
    """The variables as a shell would read simple lines: quotes, comments, export. Empty if absent."""
    path = ROOT / ".env"
    lines = path.read_text().splitlines() if path.exists() else []
    found = [m for ln in lines if not ln.lstrip().startswith("#") and (m := LINE.fullmatch(ln))]
    return {m[1]: next((v for v in m.groups()[1:] if v is not None), "") for m in found}
