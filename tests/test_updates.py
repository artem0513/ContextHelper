import hashlib
import io
import json
from pathlib import Path

import pytest

from contexthelper import updates
from contexthelper.updates import (INSTALLER_FLAGS, Update, check, download, install_command, parse_version,
                                   pick_update, start_install)

INSTALLER = b"MZ fake installer bytes" * 100


def release(tag="v0.6.0", digest=None, **extra):
    data = {"tag_name": tag, "html_url": "https://github.com/artem0513/ContextHelper/releases/tag/" + tag,
            "body": "## What's new\n- voices", "draft": False, "prerelease": False,
            "assets": [{"name": f"ContextHelper-Setup-{tag[1:]}.exe", "size": len(INSTALLER),
                        "browser_download_url": f"https://example.test/ContextHelper-Setup-{tag[1:]}.exe",
                        "digest": digest or "sha256:" + hashlib.sha256(INSTALLER).hexdigest()},
                       {"name": f"ContextHelper-{tag[1:]}-arm64.dmg", "size": 10,
                        "browser_download_url": "https://example.test/mac.dmg", "digest": "sha256:" + "ab" * 32}]}
    data.update(extra)
    return data


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()


def test_versions_compare_as_numbers():
    assert parse_version("v0.10.0") > parse_version("0.9.9") and parse_version("bad") is None


def test_a_newer_release_offers_the_installer_of_this_platform():
    update = pick_update(release(), current="0.5.1", platform="win32")
    assert (update.version, update.name, update.size) == ("0.6.0", "ContextHelper-Setup-0.6.0.exe", len(INSTALLER))
    assert update.sha256 == hashlib.sha256(INSTALLER).hexdigest() and "voices" in update.notes
    assert pick_update(release(), current="0.5.1", platform="darwin").name == "ContextHelper-0.6.0-arm64.dmg"
    assert pick_update(release(), current="0.5.1", platform="linux") is None


@pytest.mark.parametrize("data", [release(tag="v0.5.1"), release(tag="v0.4.9"), release(draft=True),
                                  release(prerelease=True), release(digest="md5:abc"), release(tag="nightly"),
                                  {"tag_name": "v0.6.0", "assets": []}])
def test_no_update_for_the_same_older_unfinished_unverifiable_or_empty_release(data):
    assert pick_update(data, current="0.5.1", platform="win32") is None


def test_check_reads_the_manifest_with_a_user_agent():
    seen = []

    def opener(request, timeout):
        seen.append((request.full_url, request.get_header("User-agent"), timeout))
        return Response(json.dumps(release()).encode())

    assert check("https://example.test/latest", "0.5.1", "win32", opener).version == "0.6.0"
    assert seen == [("https://example.test/latest", f"ContextHelper/{updates.VERSION}", updates.CHECK_TIMEOUT_S)]


def test_download_keeps_a_matching_installer_and_reports_progress(tmp_path):
    update = pick_update(release(), current="0.5.1", platform="win32")
    progress = []
    path = download(update, tmp_path, lambda done, total: progress.append((done, total)),
                    lambda request, timeout: Response(INSTALLER))
    assert path == tmp_path / "ContextHelper-Setup-0.6.0.exe" and path.read_bytes() == INSTALLER
    assert progress[-1] == (len(INSTALLER), len(INSTALLER))


def test_a_download_that_does_not_match_is_deleted_and_never_run(tmp_path):
    update = pick_update(release(), current="0.5.1", platform="win32")
    with pytest.raises(RuntimeError, match="does not match"):
        download(update, tmp_path, opener=lambda request, timeout: Response(INSTALLER[:-1] + b"X"))
    assert list(tmp_path.iterdir()) == []


def test_the_installer_runs_quietly_closes_the_app_and_starts_it_again():
    assert install_command(Path("C:/t/Setup.exe"), "win32") == [str(Path("C:/t/Setup.exe"))] + INSTALLER_FLAGS
    assert {"/SILENT", "/CLOSEAPPLICATIONS", "/RELAUNCH=1"} <= set(INSTALLER_FLAGS)
    assert install_command(Path("/t/a.dmg"), "darwin") == ["open", str(Path("/t/a.dmg"))]
    started = []
    start_install(Path("C:/t/Setup.exe"), "win32", lambda command, **options: started.append(command))
    assert started == [[str(Path("C:/t/Setup.exe"))] + INSTALLER_FLAGS]


def test_the_installer_relaunches_only_when_the_updater_asks():
    script = (Path(__file__).resolve().parents[1] / "packaging" / "ContextHelper.iss").read_text(encoding="utf-8")
    assert "Check: Relaunch" in script and "{param:relaunch|0}" in script
