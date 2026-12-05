from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPixmap

CANVAS = 1024
TILE = QRectF(100, 100, 824, 824)
TILE_RADIUS = 186
TILE_COLORS = ("#5b9dff", "#2f6de0")
BUBBLE = QRectF(228, 258, 568, 424)
BUBBLE_RADIUS = 132
TAIL = ((318, 620), (288, 806), (476, 668))
CHECK = ((382, 474), (482, 572), (650, 384))
CHECK_COLOR = "#2f6de0"
CHECK_WIDTH = 74
WINDOW_SIZES = (16, 24, 32, 48, 64, 128, 256)


def icon_image(size: int) -> QImage:
    image = QImage(size, size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(size / CANVAS, size / CANVAS)
    gradient = QLinearGradient(TILE.topLeft(), TILE.bottomLeft())
    gradient.setColorAt(0, QColor(TILE_COLORS[0]))
    gradient.setColorAt(1, QColor(TILE_COLORS[1]))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(gradient)
    painter.drawRoundedRect(TILE, TILE_RADIUS, TILE_RADIUS)
    bubble = QPainterPath()
    bubble.addRoundedRect(BUBBLE, BUBBLE_RADIUS, BUBBLE_RADIUS)
    tail = QPainterPath(QPointF(*TAIL[0]))
    for point in TAIL[1:]:
        tail.lineTo(*point)
    tail.closeSubpath()
    painter.setBrush(QColor("white"))
    painter.drawPath(bubble.united(tail))
    check = QPainterPath(QPointF(*CHECK[0]))
    for point in CHECK[1:]:
        check.lineTo(*point)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.setPen(QPen(QColor(CHECK_COLOR), CHECK_WIDTH, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                        Qt.PenJoinStyle.RoundJoin))
    painter.drawPath(check)
    painter.end()
    return image


def app_icon() -> QIcon:
    icon = QIcon()
    for size in WINDOW_SIZES:
        icon.addPixmap(QPixmap.fromImage(icon_image(size)))
    return icon
