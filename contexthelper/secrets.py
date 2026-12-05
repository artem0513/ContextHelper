import os
from pathlib import Path

SECRETS_FILE = Path.home() / ".contexthelper" / "secrets.env"
OWNER_ONLY = 0o600


def secret_name(line: str) -> str | None:
    line = line.strip()
    if not line or line.startswith("#") or "=" not in line:
        return None
    return line.split("=", 1)[0].strip()


def read_secrets_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        name = secret_name(line)
        if name is not None:
            values[name] = line.split("=", 1)[1].strip()
    return values


def get_secret(name: str, path: Path | None = None) -> str | None:
    value = os.environ.get(name)
    if value:
        return value
    return read_secrets_file(path or SECRETS_FILE).get(name) or None


def save_secret(name: str, value: str, path: Path | None = None) -> Path:
    path = Path(path or SECRETS_FILE)
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = path.read_text(encoding="utf-8-sig").splitlines() if path.exists() else []
    entry = f"{name}={value}"
    kept, placed = [], False
    for line in lines:
        if secret_name(line) != name:
            kept.append(line)
        elif not placed:
            kept.append(entry)
            placed = True
    if not placed:
        kept.append(entry)
    path.touch(mode=OWNER_ONLY, exist_ok=True)
    path.chmod(OWNER_ONLY)
    path.write_text("\n".join(kept) + "\n", encoding="utf-8")
    return path
