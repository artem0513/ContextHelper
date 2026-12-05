import ctypes
import sys
from ctypes import wintypes
from typing import Callable

from PySide6.QtCore import QAbstractNativeEventFilter
from PySide6.QtGui import QKeySequence

MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_WIN, MOD_NOREPEAT = 0x0001, 0x0002, 0x0004, 0x0008, 0x4000
WM_HOTKEY = 0x0312
ERROR_HOTKEY_ALREADY_REGISTERED = 1409
FIRST_ID = 1
VK_F1 = 0x70
F_KEYS = 24
MODIFIERS = {"ctrl": MOD_CONTROL, "control": MOD_CONTROL, "alt": MOD_ALT, "shift": MOD_SHIFT, "win": MOD_WIN}
KEYS = {"space": 0x20, "enter": 0x0D, "return": 0x0D, "tab": 0x09, "esc": 0x1B, "escape": 0x1B, "backspace": 0x08,
        "insert": 0x2D, "delete": 0x2E, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "left": 0x25,
        "up": 0x26, "right": 0x27, "down": 0x28, "pause": 0x13}
QT_NAMES = {"control": "ctrl", "win": "meta", "pageup": "pgup", "pagedown": "pgdown"}


def key_sequence(text: str) -> QKeySequence:
    parse_hotkey(text)
    parts = [part.strip().lower() for part in str(text).split("+")]
    return QKeySequence("+".join(QT_NAMES.get(part, part) for part in parts))


def parse_hotkey(text: str) -> tuple[int, int]:
    *names, key = [part.strip().lower() for part in str(text).split("+")]
    modifiers = 0
    for name in names:
        if name not in MODIFIERS:
            raise ValueError(f"unknown modifier {name!r} in hotkey {text!r}")
        modifiers |= MODIFIERS[name]
    return modifiers, virtual_key(key, text)


def virtual_key(key: str, text: str) -> int:
    if key in KEYS:
        return KEYS[key]
    if len(key) == 1 and key.isascii() and key.isalnum():
        return ord(key.upper())
    if key.startswith("f") and key[1:].isdigit() and 1 <= int(key[1:]) <= F_KEYS:
        return VK_F1 + int(key[1:]) - 1
    raise ValueError(f"unknown key {key!r} in hotkey {text!r}")


class GlobalHotkeys(QAbstractNativeEventFilter):
    def __init__(self):
        super().__init__()
        self.actions: dict[int, Callable[[], None]] = {}
        self.next_id = FIRST_ID
        self.user32 = ctypes.WinDLL("user32", use_last_error=True) if sys.platform == "win32" else None

    @property
    def available(self) -> bool:
        return self.user32 is not None

    def register(self, text: str, action: Callable[[], None]) -> str | None:
        try:
            modifiers, key = parse_hotkey(text)
        except ValueError as error:
            return str(error)
        if self.user32 is None:
            return f"{text}: global hotkeys work only on Windows"
        number = self.next_id
        if not self.user32.RegisterHotKey(None, number, modifiers | MOD_NOREPEAT, key):
            code = ctypes.get_last_error()
            if code == ERROR_HOTKEY_ALREADY_REGISTERED:
                return f"{text} is taken by another program"
            return f"{text}: {ctypes.FormatError(code)}"
        self.next_id += 1
        self.actions[number] = action
        return None

    def unregister_all(self) -> None:
        for number in self.actions:
            self.user32.UnregisterHotKey(None, number)
        self.actions.clear()

    def nativeEventFilter(self, event_type, message):
        if self.actions:
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam in self.actions:
                self.actions[msg.wParam]()
                return True, 0
        return False, 0
