from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPixmap,
                           QRadialGradient)

CANVAS = 1024
TILE = QRectF(64, 64, 896, 896)
TILE_RADIUS = 200
TILE_COLORS = ("#3b3fd8", "#6d28d9", "#2a1f7a")
GLOW_COLOR = QColor(255, 255, 255, 46)
BUBBLE = QRectF(196, 300, 560, 400)
BUBBLE_RADIUS = 120
TAIL = ((286, 640), (250, 822), (444, 692))
BUBBLE_COLOR = "#ffffff"
LINES = ((268, 392, 372, "#f59e0b", 58), (268, 492, 330, "#c7cdfa", 44), (268, 576, 230, "#c7cdfa", 44))
SPARK_CENTER = (792, 244)
SPARK_SIZE = 150
SPARK_WAIST = 0.26
SPARK_COLOR = "#fbbf24"
SMALL_SPARK_CENTER = (880, 392)
SMALL_SPARK_SIZE = 62
WINDOW_SIZES = (16, 24, 32, 48, 64, 128, 256)


def spark(center: tuple[float, float], size: float) -> QPainterPath:
    x, y = center
    waist = size * SPARK_WAIST
    path = QPainterPath(QPointF(x, y - size))
    path.quadTo(x + waist, y - waist, x + size, y)
    path.quadTo(x + waist, y + waist, x, y + size)
    path.quadTo(x - waist, y + waist, x - size, y)
    path.quadTo(x - waist, y - waist, x, y - size)
    return path


def bubble() -> QPainterPath:
    body = QPainterPath()
    body.addRoundedRect(BUBBLE, BUBBLE_RADIUS, BUBBLE_RADIUS)
    tail = QPainterPath(QPointF(*TAIL[0]))
    for point in TAIL[1:]:
        tail.lineTo(*point)
    tail.closeSubpath()
    return body.united(tail)


def icon_image(size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / CANVAS, size / CANVAS)
    painter.setPen(Qt.PenStyle.NoPen)
    gradient = QLinearGradient(TILE.topLeft(), TILE.bottomRight())
    gradient.setColorAt(0, QColor(TILE_COLORS[0]))
    gradient.setColorAt(0.6, QColor(TILE_COLORS[1]))
    gradient.setColorAt(1, QColor(TILE_COLORS[2]))
    painter.setBrush(gradient)
    painter.drawRoundedRect(TILE, TILE_RADIUS, TILE_RADIUS)
    glow = QRadialGradient(QPointF(TILE.left() + 180, TILE.top() + 120), 620)
    glow.setColorAt(0, GLOW_COLOR)
    glow.setColorAt(1, QColor(255, 255, 255, 0))
    painter.setBrush(glow)
    painter.drawRoundedRect(TILE, TILE_RADIUS, TILE_RADIUS)
    painter.setBrush(QColor(BUBBLE_COLOR))
    painter.drawPath(bubble())
    for left, top, width, color, height in LINES:
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(QRectF(left, top, width, height), height / 2, height / 2)
    painter.setBrush(QColor(SPARK_COLOR))
    painter.drawPath(spark(SPARK_CENTER, SPARK_SIZE))
    painter.drawPath(spark(SMALL_SPARK_CENTER, SMALL_SPARK_SIZE))
    painter.end()
    return image


def app_icon() -> QIcon:
    icon = QIcon()
    for size in WINDOW_SIZES:
        icon.addPixmap(QPixmap.fromImage(icon_image(size)))
    return icon
