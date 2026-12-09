from pathlib import Path
from typing import Callable

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QColor, QIcon, QIconEngine, QImage, QPainter, QPixmap
from PySide6.QtSvg import QSvgRenderer

FOLDER = Path(__file__).resolve().parent / "icons"
renderers: dict[str, QSvgRenderer] = {}


def names() -> list[str]:
    return sorted(path.stem for path in FOLDER.glob("*.svg"))


def renderer(name: str) -> QSvgRenderer:
    if name not in renderers:
        found = QSvgRenderer(str(FOLDER / f"{name}.svg"))
        if not found.isValid():
            raise ValueError(f"icon {name!r} is missing or broken")
        renderers[name] = found
    return renderers[name]


def image(name: str, tint: QColor, size: int) -> QImage:
    result = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    result.fill(Qt.GlobalColor.transparent)
    painter = QPainter(result)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    renderer(name).render(painter, QRectF(0, 0, size, size))
    painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
    painter.fillRect(result.rect(), tint)
    painter.end()
    return result


def pixmap(name: str, tint: QColor, size: int, ratio: float = 1.0) -> QPixmap:
    result = QPixmap.fromImage(image(name, tint, max(1, round(size * ratio))))
    result.setDevicePixelRatio(ratio)
    return result


def save_png(name: str, tint: QColor, size: int, path: Path) -> None:
    if not image(name, tint, size).save(str(path), "PNG"):
        raise OSError(f"cannot write {path}")


class TintedEngine(QIconEngine):
    def __init__(self, name: str, tint: Callable[[], QColor], disabled: Callable[[], QColor] | None = None):
        super().__init__()
        self.name = name
        self.tint = tint
        self.disabled = disabled or tint

    def color(self, mode) -> QColor:
        return self.disabled() if mode == QIcon.Mode.Disabled else self.tint()

    def paint(self, painter, rect, mode, state) -> None:
        ratio = painter.device().devicePixelRatioF() if painter.device() else 1.0
        side = min(rect.width(), rect.height())
        picture = pixmap(self.name, self.color(mode), side, ratio)
        painter.drawPixmap(rect.x() + (rect.width() - side) // 2, rect.y() + (rect.height() - side) // 2, picture)

    def pixmap(self, size: QSize, mode, state) -> QPixmap:
        return pixmap(self.name, self.color(mode), min(size.width(), size.height()))

    def scaledPixmap(self, size: QSize, mode, state, scale: float) -> QPixmap:
        return pixmap(self.name, self.color(mode), min(size.width(), size.height()), scale)

    def clone(self) -> QIconEngine:
        return TintedEngine(self.name, self.tint, self.disabled)

    def key(self) -> str:
        return "contexthelper-tinted"


def icon(name: str, tint: Callable[[], QColor], disabled: Callable[[], QColor] | None = None) -> QIcon:
    renderer(name)
    return QIcon(TintedEngine(name, tint, disabled))
