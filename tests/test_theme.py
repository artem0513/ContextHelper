import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import re
from pathlib import Path

import pytest
from PySide6.QtCore import QSize
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from contexthelper.ui import icons, theme
from contexthelper.ui.widgets import button, wrapped_lines

APP = QApplication.instance() or QApplication([])
ROOT = Path(__file__).resolve().parent.parent
USED_ICONS = re.compile(r'(?:theme\.icon|icon_button|IconLabel|set_icon)\(\s*"([a-z0-9-]+)"')


@pytest.fixture(autouse=True)
def back_to_light():
    yield
    theme.apply(APP, False)


@pytest.mark.parametrize("dark", [False, True])
def test_theme_applies_the_tokens_on_fusion(dark):
    theme.apply(APP, dark)
    tokens = theme.DARK if dark else theme.LIGHT
    assert theme.is_dark() is dark and theme.state["style"] == "fusion"
    palette = APP.palette()
    assert palette.color(QPalette.ColorRole.Window) == QColor(tokens["background"])
    assert palette.color(QPalette.ColorRole.Base) == QColor(tokens["surface"])
    assert palette.color(QPalette.ColorRole.Text) == QColor(tokens["text"])
    assert palette.color(QPalette.ColorRole.Highlight) == QColor(tokens["accent"])
    sheet = APP.styleSheet()
    assert "@" not in sheet and tokens["accent"] in sheet and tokens["danger_tint"] in sheet
    assert theme.color("accent") == QColor(tokens["accent"]) and theme.hex_color("muted") == tokens["muted"]


def test_light_and_dark_follow_the_spec():
    spec = {"background": ("#F7F7FB", "#15141B"), "surface": ("#FFFFFF", "#1E1D26"),
            "surface_2": ("#F1F0F7", "#272631"), "border": ("#E3E1EE", "#363445"), "text": ("#1B1A23", "#EDEBF5"),
            "muted": ("#6B6880", "#A19EB3"), "accent": ("#5B4BE0", "#8F80FF"),
            "accent_tint": ("#EEEBFF", "#2C2850"), "amber": ("#F59E0B", "#FBBF24"),
            "amber_tint": ("#FFF4DB", "#3A2E12"), "danger": ("#E5484D", "#FF6B70"),
            "danger_tint": ("#FDECEC", "#3B1D20"), "success": ("#2F9E5B", "#4CC38A")}
    for name, (light, dark) in spec.items():
        assert (theme.LIGHT[name], theme.DARK[name]) == (light, dark), name
    assert set(theme.LIGHT) == set(theme.DARK)


def test_type_ramp_uses_pixel_sizes():
    assert [theme.font(kind).pixelSize() for kind in ("caption", "body", "strong", "subtitle", "title", "hero",
                                                      "mini")] == [12, 14, 14, 18, 22, 24, 18]
    assert theme.font("hero").weight() == theme.font("strong").weight() > theme.font("body").weight()


def test_buttons_get_their_variant_and_height():
    theme.apply(APP, False)
    primary, plain = button("Go", "primary", "play"), button("Later")
    assert (primary.property("variant"), primary.height(), plain.height()) == ("primary", 40, 36)
    assert not primary.icon().isNull()


@pytest.mark.parametrize("dark", [False, True])
def test_icons_render_tinted_from_svg(dark):
    theme.apply(APP, dark)
    for name in icons.names():
        image = icons.image(name, QColor("#5B4BE0"), 32)
        colored = {image.pixelColor(x, y).name() for x in range(32) for y in range(32)
                   if image.pixelColor(x, y).alpha() == 255}
        assert colored == {"#5b4be0"}, name
    picture = theme.icon("settings", "accent").pixmap(QSize(16, 16), 2.0)
    assert picture.size() == QSize(32, 32) and picture.devicePixelRatio() == 2.0
    with pytest.raises(ValueError):
        icons.renderer("no-such-icon")


def test_every_icon_the_ui_uses_is_vendored_with_its_license():
    used = set()
    for path in (ROOT / "contexthelper" / "ui").glob("*.py"):
        used.update(USED_ICONS.findall(path.read_text(encoding="utf-8")))
    assert len(used) > 10 and used <= set(icons.names())
    assert (icons.FOLDER / "LICENSE-lucide.txt").read_text(encoding="utf-8").startswith("ISC License")
    assert "Lucide" in (ROOT / "THIRD_PARTY_NOTICES.md").read_text(encoding="utf-8")


def test_the_installer_bundles_the_icons_and_keeps_qtsvg():
    spec = (ROOT / "packaging" / "ContextHelper.spec").read_text(encoding="utf-8")
    assert '"contexthelper" / "ui" / "icons"' in spec and '"contexthelper/ui/icons"' in spec
    excluded = re.search(r"QT_UNUSED = \[(.*?)\]", spec, re.S).group(1)
    assert '"QtSvg"' not in excluded


def test_long_lines_wrap_and_end_with_an_ellipsis():
    font = theme.font("hero")
    text = "We retry twice because a third retry pushed p99 latency past the gateway timeout " * 4
    lines = wrapped_lines(text, font, 300, 3)
    assert len(lines) == 3 and lines[-1].endswith("…") and lines[0].startswith("We retry")
    assert wrapped_lines("Short line", font, 300, 3) == ["Short line"] and wrapped_lines("", font, 300, 3) == []
    assert wrapped_lines("Мы повторяем 😀 дважды", font, 2000, 3) == ["Мы повторяем 😀 дважды"]
