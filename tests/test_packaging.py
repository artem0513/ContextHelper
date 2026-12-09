import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_the_installed_app_starts_outside_the_package_so_no_module_hides_a_standard_one():
    spec = (ROOT / "packaging" / "ContextHelper.spec").read_text(encoding="utf-8")
    entry = re.search(r"Analysis\(\s*\[str\(ROOT / \"([^\"]+)\" / \"([^\"]+)\"\)\]", spec)
    assert entry and entry.groups() == ("packaging", "launch.py")
    mine = {path.stem for path in (ROOT / "contexthelper").glob("*.py")}
    assert mine & set(sys.stdlib_module_names) == {"secrets"}, "a new module name shadows the standard library"


def test_the_launcher_runs_the_app():
    env = {**os.environ, "PYTHONPATH": str(ROOT)}
    result = subprocess.run([sys.executable, str(ROOT / "packaging" / "launch.py"), "--help"], cwd=ROOT, env=env,
                            capture_output=True, text=True, timeout=60)
    assert result.returncode == 0 and "--check-live" in result.stdout
