import argparse
import datetime
import os
import subprocess
import sys
from pathlib import Path

LOG_ENV = "CONTEXTHELPER_DECISION_LOG"
DEFAULT_RELATIVE = Path(".contexthelper") / "decisions.md"
SEPARATOR = " | "
HEADER = "# Decision log: date | ticket | commit | file::method | why | decided by\n"


def git(cwd: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-c", "core.quotePath=false", *args],
        cwd=cwd, capture_output=True, encoding="utf-8", check=True,
    ).stdout


def repo_root(start: Path) -> Path:
    return Path(git(start, "rev-parse", "--show-toplevel").strip())


def log_path(repo: Path) -> Path:
    configured = Path(os.environ.get(LOG_ENV, DEFAULT_RELATIVE))
    return configured if configured.is_absolute() else repo / configured


def exclude_from_git(repo: Path, path: Path) -> None:
    try:
        relative = path.resolve().relative_to(repo.resolve())
    except ValueError:
        return
    exclude = repo / git(repo, "rev-parse", "--git-path", "info/exclude").strip()
    pattern = "/" + relative.as_posix()
    existing = exclude.read_text(encoding="utf-8") if exclude.exists() else ""
    if pattern not in existing.splitlines():
        exclude.parent.mkdir(parents=True, exist_ok=True)
        with exclude.open("a", encoding="utf-8") as f:
            f.write(("" if existing.endswith("\n") or not existing else "\n") + pattern + "\n")


def clean(value: str) -> str:
    return " ".join(value.replace("|", "/").split())


def format_entry(ticket: str, commit: str, where: str, why: str, by: str, date: datetime.date) -> str:
    fields = [date.isoformat(), ticket, commit, where, why, by]
    return SEPARATOR.join(clean(f) for f in fields)


def add_entry(repo: Path, ticket: str, commit: str, where: str, why: str, by: str,
              date: datetime.date | None = None) -> Path:
    path = log_path(repo)
    path.parent.mkdir(parents=True, exist_ok=True)
    exclude_from_git(repo, path)
    line = format_entry(ticket, commit, where, why, by, date or datetime.date.today())
    with path.open("a", encoding="utf-8") as f:
        if f.tell() == 0:
            f.write(HEADER)
        f.write(line + "\n")
    return path


def search(repo: Path, terms: list[str]) -> list[str]:
    path = log_path(repo)
    if not path.exists():
        return []
    needles = [t.lower() for t in terms]
    lines = path.read_text(encoding="utf-8").splitlines()
    return [l for l in lines if not l.startswith("#") and all(n in l.lower() for n in needles)]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="contexthelper-decisions")
    parser.add_argument("--repo", default=".", help="any folder inside the work repository")
    sub = parser.add_subparsers(dest="command", required=True)
    add = sub.add_parser("add", help="append one decision entry")
    add.add_argument("--ticket", required=True)
    add.add_argument("--commit", required=True)
    add.add_argument("--where", required=True, help="file::method, not a line number")
    add.add_argument("--why", required=True)
    add.add_argument("--by", required=True, help="who decided")
    find = sub.add_parser("search", help="print entries containing all terms")
    find.add_argument("terms", nargs="+")
    sub.add_parser("path", help="print the log file path")
    args = parser.parse_args(argv)
    sys.stdout.reconfigure(encoding="utf-8")

    repo = repo_root(Path(args.repo))
    if args.command == "add":
        print(add_entry(repo, args.ticket, args.commit, args.where, args.why, args.by))
    elif args.command == "search":
        for line in search(repo, args.terms):
            print(line)
    else:
        print(log_path(repo))
    return 0


if __name__ == "__main__":
    sys.exit(main())
