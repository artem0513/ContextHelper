import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import ctypes
import sys

import pytest
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QApplication

from contexthelper.ui.hotkeys import MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, WM_HOTKEY, GlobalHotkeys, parse_hotkey

APP = QApplication.instance() or QApplication([])
UNUSED = "ctrl+alt+shift+f24"
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="global hotkeys are Win32")


@pytest.mark.parametrize("text, expected", [
    ("ctrl+alt+space", (MOD_CONTROL | MOD_ALT, 0x20)),
    ("ctrl+alt+a", (MOD_CONTROL | MOD_ALT, 0x41)),
    (" Ctrl + Alt + A ", (MOD_CONTROL | MOD_ALT, 0x41)),
    ("control+shift+7", (MOD_CONTROL | MOD_SHIFT, 0x37)),
    ("win+f9", (MOD_WIN, 0x78)),
    ("shift+F24", (MOD_SHIFT, 0x87)),
    ("alt+pagedown", (MOD_ALT, 0x22)),
    ("f8", (0, 0x77)),
])
def test_parse_hotkey(text, expected):
    assert parse_hotkey(text) == expected


@pytest.mark.parametrize("text", ["", "ctrl+", "ctrl+alt", "hyper+a", "ctrl+a+b", "ctrl+f25", "ctrl+é", "ctrl+spacebar"])
def test_parse_hotkey_rejects_bad_strings(text):
    with pytest.raises(ValueError):
        parse_hotkey(text)


def test_bad_hotkey_string_is_reported_not_raised():
    hotkeys = GlobalHotkeys()
    assert "unknown modifier 'hyper'" in hotkeys.register("hyper+a", lambda: None)
    assert hotkeys.actions == {}


@windows_only
def test_registered_hotkey_message_runs_its_action_and_a_taken_one_is_reported():
    hotkeys = GlobalHotkeys()
    APP.installNativeEventFilter(hotkeys)
    fired = []
    try:
        assert hotkeys.register(UNUSED, lambda: fired.append("first")) is None
        assert hotkeys.register(UNUSED, lambda: fired.append("second")) == f"{UNUSED} is taken by another program"
        assert list(hotkeys.actions) == [1]
        thread = ctypes.windll.kernel32.GetCurrentThreadId()
        assert ctypes.windll.user32.PostThreadMessageW(thread, WM_HOTKEY, 1, 0)
        for _ in range(20):
            QCoreApplication.processEvents()
            if fired:
                break
        assert fired == ["first"]
    finally:
        hotkeys.unregister_all()
        APP.removeNativeEventFilter(hotkeys)
    assert hotkeys.actions == {}
    second = GlobalHotkeys()
    assert second.register(UNUSED, lambda: None) is None
    second.unregister_all()
