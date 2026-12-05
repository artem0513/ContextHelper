from PySide6.QtCore import QBuffer, QByteArray, QIODevice, Qt
from PySide6.QtGui import QImage

MAX_SIDE = 1600
MAX_BYTES = 5 * 1024 * 1024
MB = 1024 * 1024
BLANK_SAMPLES = 32


def prepare_image(source: QImage | bytes) -> bytes:
    image = source if isinstance(source, QImage) else QImage.fromData(bytes(source))
    if image.isNull():
        raise ValueError("not an image (PNG or JPEG expected)")
    if max(image.width(), image.height()) > MAX_SIDE:
        image = image.scaled(MAX_SIDE, MAX_SIDE, Qt.AspectRatioMode.KeepAspectRatio,
                             Qt.TransformationMode.SmoothTransformation)
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    saved = image.save(buffer, "PNG")
    buffer.close()
    if not saved:
        raise ValueError("the image could not be converted to PNG")
    if data.size() > MAX_BYTES:
        raise ValueError(f"the image is {data.size() / MB:.1f} MB after scaling; the limit is {MAX_BYTES // MB} MB")
    return data.data()


def is_blank(image: QImage) -> bool:
    if image.isNull():
        return True
    first = image.pixel(0, 0)
    xs = range(0, image.width(), max(1, image.width() // BLANK_SAMPLES))
    ys = range(0, image.height(), max(1, image.height() // BLANK_SAMPLES))
    return all(image.pixel(x, y) == first for x in xs for y in ys)


def pick_screen(screens: list, current, primary):
    others = [screen for screen in screens if screen != current]
    if len(screens) < 2 or not others:
        return primary
    return primary if primary in others else others[0]
