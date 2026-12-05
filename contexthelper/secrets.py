import os
from pathlib import Path

SECRETS_FILE = Path.home() / ".contexthelper" / "secrets.env"


def read_secrets_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        values[key.strip()] = value.strip()
    return values


def get_secret(name: str, path: Path | None = None) -> str | None:
    value = os.environ.get(name)
    if value:
        return value
    return read_secrets_file(path or SECRETS_FILE).get(name) or None
