import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import pytest
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QSize
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QApplication

from contexthelper.ui.images import MAX_BYTES, is_blank, pick_screen, prepare_image

APP = QApplication.instance() or QApplication([])
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def picture(width: int, height: int, color: str = "#f4f4f4") -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor(color))
    painter = QPainter(image)
    painter.fillRect(width // 4, height // 3, width // 2, height // 6, QColor("#ffe08a"))
    painter.end()
    return image


def encoded(image: QImage, kind: str) -> bytes:
    data = QByteArray()
    buffer = QBuffer(data)
    buffer.open(QIODevice.OpenModeFlag.WriteOnly)
    assert image.save(buffer, kind)
    buffer.close()
    return data.data()


def size(png: bytes) -> QSize:
    return QImage.fromData(png).size()


def test_a_big_image_is_scaled_to_1600_on_the_long_side_and_saved_as_png():
    png = prepare_image(picture(3200, 1000))
    assert png.startswith(PNG_MAGIC) and size(png) == QSize(1600, 500)
    tall = prepare_image(encoded(picture(900, 2400), "JPG"))
    assert tall.startswith(PNG_MAGIC) and size(tall) == QSize(600, 1600)


def test_a_small_image_keeps_its_size_and_jpeg_or_png_bytes_become_png():
    jpeg = prepare_image(encoded(picture(640, 200), "JPG"))
    assert jpeg.startswith(PNG_MAGIC) and size(jpeg) == QSize(640, 200)
    assert size(prepare_image(encoded(picture(1600, 900), "PNG"))) == QSize(1600, 900)


def test_not_an_image_is_rejected():
    for source in (b"", b"hello, not a picture", QImage()):
        with pytest.raises(ValueError, match="not an image"):
            prepare_image(source)


def test_an_image_over_the_limit_after_scaling_is_rejected():
    noise = QImage(os.urandom(1600 * 1400 * 3), 1600, 1400, 1600 * 3, QImage.Format.Format_RGB888).copy()
    with pytest.raises(ValueError, match=r"the image is \d+\.\d MB after scaling; the limit is 5 MB"):
        prepare_image(noise)
    assert MAX_BYTES == 5 * 1024 * 1024


def test_a_single_colour_picture_is_blank():
    assert is_blank(QImage())
    black = QImage(1920, 1080, QImage.Format.Format_RGB32)
    black.fill(QColor("#000000"))
    assert is_blank(black)
    assert not is_blank(picture(1920, 1080))


def test_the_screenshot_is_taken_of_another_screen_or_the_primary_one():
    left, right, third = "left", "right", "third"
    assert pick_screen([left], left, left) == left
    assert pick_screen([], None, left) == left
    assert pick_screen([left, right], left, left) == right
    assert pick_screen([left, right], right, left) == left
    assert pick_screen([left, right, third], third, left) == left
    assert pick_screen([left, right, third], left, left) == right
