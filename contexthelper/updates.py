"""Self-update: find a newer release, download its installer, check it, and run it quietly.

The manifest has the shape of a GitHub release ("tag_name", "html_url", "body", and "assets" with "name",
"browser_download_url", "size" and "digest" = "sha256:<hex>"). Today it is the public GitHub API of this
repository; a private distribution can serve the same JSON from its own storage (setting update_url).
"""
import hashlib
import json
import logging
import re
import subprocess
import sys
import tempfile
import urllib.request
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

from contexthelper.version import VERSION

log = logging.getLogger(__name__)

RELEASES_URL = "https://api.github.com/repos/artem0513/ContextHelper/releases/latest"
USER_AGENT = f"ContextHelper/{VERSION}"
CHECK_TIMEOUT_S = 10
DOWNLOAD_TIMEOUT_S = 60
CHUNK = 256 * 1024
VERSION_TAG = re.compile(r"^v?(\d+)\.(\d+)\.(\d+)$")
WINDOWS_ASSET = "ContextHelper-Setup-{version}.exe"
MAC_ASSET = "ContextHelper-{version}-arm64.dmg"
# Inno Setup: no questions, close the running app, and start it again after the install (see [Run] in the .iss).
INSTALLER_FLAGS = ["/SILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS", "/RELAUNCH=1"]
NO_CONSOLE = getattr(subprocess, "CREATE_NO_WINDOW", 0)


@dataclass
class Update:
    version: str
    url: str
    name: str
    size: int
    sha256: str
    page: str
    notes: str


def parse_version(text: str) -> tuple[int, int, int] | None:
    match = VERSION_TAG.match(text.strip())
    return tuple(int(part) for part in match.groups()) if match else None


def asset_name(version: str, platform: str = sys.platform) -> str | None:
    if platform == "win32":
        return WINDOWS_ASSET.format(version=version)
    if platform == "darwin":
        return MAC_ASSET.format(version=version)
    return None


def pick_update(release: dict, current: str = VERSION, platform: str = sys.platform) -> Update | None:
    """The update a release offers to this platform, or None if it is not newer or has no installer for it."""
    tag = str(release.get("tag_name") or "")
    newer, mine = parse_version(tag), parse_version(current)
    if newer is None or mine is None or newer <= mine or release.get("draft") or release.get("prerelease"):
        return None
    version = ".".join(map(str, newer))
    wanted = asset_name(version, platform)
    asset = next((item for item in release.get("assets") or [] if item.get("name") == wanted), None)
    digest = str((asset or {}).get("digest") or "")
    if asset is None or not digest.startswith("sha256:"):
        return None
    return Update(version, asset["browser_download_url"], wanted, int(asset.get("size") or 0),
                  digest.split(":", 1)[1].lower(), str(release.get("html_url") or ""), str(release.get("body") or ""))


def check(url: str = RELEASES_URL, current: str = VERSION, platform: str = sys.platform,
          opener: Callable = urllib.request.urlopen) -> Update | None:
    request = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json", "User-Agent": USER_AGENT})
    with opener(request, timeout=CHECK_TIMEOUT_S) as response:
        release = json.loads(response.read().decode("utf-8"))
    return pick_update(release, current, platform)


def download(update: Update, folder: Path | None = None, progress: Callable[[int, int], None] | None = None,
             opener: Callable = urllib.request.urlopen) -> Path:
    """Download the installer and check its size and SHA-256; a file that does not match is deleted."""
    folder = Path(folder or tempfile.mkdtemp(prefix="contexthelper-update-"))
    folder.mkdir(parents=True, exist_ok=True)
    target = folder / update.name
    digest, received = hashlib.sha256(), 0
    request = urllib.request.Request(update.url, headers={"User-Agent": USER_AGENT})
    with opener(request, timeout=DOWNLOAD_TIMEOUT_S) as response, target.open("wb") as out:
        while True:
            chunk = response.read(CHUNK)
            if not chunk:
                break
            out.write(chunk)
            digest.update(chunk)
            received += len(chunk)
            if progress is not None:
                progress(received, update.size)
    if (update.size and received != update.size) or digest.hexdigest() != update.sha256:
        target.unlink(missing_ok=True)
        raise RuntimeError("the downloaded installer does not match the release (size or SHA-256), so it was not run")
    return target


def install_command(installer: Path, platform: str = sys.platform) -> list[str]:
    if platform == "win32":
        return [str(installer)] + INSTALLER_FLAGS
    if platform == "darwin":
        return ["open", str(installer)]
    raise RuntimeError(f"no installer for {platform}")


def start_install(installer: Path, platform: str = sys.platform, popen: Callable = subprocess.Popen) -> None:
    """Start the installer and return at once; the caller then quits so the installer can replace the files."""
    popen(install_command(installer, platform), creationflags=NO_CONSOLE if platform == "win32" else 0,
          close_fds=True)


class Updater:
    """What the window uses: check for an update, download it, start its installer."""

    def __init__(self, url: str = ""):
        self.url = url or RELEASES_URL

    def check(self) -> Update | None:
        return check(self.url)

    def download(self, update: Update, progress: Callable[[int, int], None] | None = None) -> Path:
        return download(update, progress=progress)

    def start_install(self, installer: Path) -> None:
        start_install(installer)
