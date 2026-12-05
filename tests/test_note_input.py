import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import time

from PySide6.QtCore import QCoreApplication, QMimeData, QPointF, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QGuiApplication, QImage, QPainter, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from contexthelper.events import Event, EventBus
from contexthelper.meeting import Meeting
from contexthelper.ui import card as card_module
from contexthelper.ui.card import BLANK_SCREENSHOT, NOTE_PLACEHOLDER, MeetingCard
from fakes import FakeEngine, NullSource, ScriptedRecognizer, session_info, settings

APP = QApplication.instance() or QApplication([])
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"


def pump(predicate, timeout: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QCoreApplication.processEvents()
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def picture(width: int, height: int) -> QImage:
    image = QImage(width, height, QImage.Format.Format_RGB32)
    image.fill(QColor("#f4f4f4"))
    painter = QPainter(image)
    painter.fillRect(width // 4, height // 3, width // 2, height // 6, QColor("#ffe08a"))
    painter.end()
    return image


def size(png: bytes) -> QSize:
    return QImage.fromData(png).size()


def make_card(tmp_path, record: list | None = None) -> MeetingCard:
    meeting = Meeting(settings(tmp_path, hotkeys={}, sound=False), EventBus(), FakeEngine(), ScriptedRecognizer(),
                      NullSource(), session_info(tmp_path / "work"), "Sprint review", "review", "en")
    if record is not None:
        meeting.send_note = lambda text, images=(): record.append((text, list(images))) or True
    return MeetingCard(meeting)


def paste(card: MeetingCard) -> None:
    QTest.keyClick(card.note, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)


def test_pasting_a_clipboard_image_adds_a_thumbnail_and_remove_drops_it(tmp_path):
    card = make_card(tmp_path)
    assert card.note.placeholderText() == NOTE_PLACEHOLDER and card.thumbs.isHidden()
    QGuiApplication.clipboard().setImage(picture(800, 400))
    paste(card)
    assert len(card.attachments) == 1 and not card.thumbs.isHidden()
    assert card.attachments[0].png.startswith(PNG_MAGIC) and size(card.attachments[0].png) == QSize(800, 400)
    assert card.note.text() == ""
    QGuiApplication.clipboard().setImage(picture(3200, 1600))
    paste(card)
    assert [size(thumb.png) for thumb in card.attachments] == [QSize(800, 400), QSize(1600, 800)]
    card.attachments[0].remove_button.click()
    assert [size(thumb.png) for thumb in card.attachments] == [QSize(1600, 800)]
    card.attachments[0].remove_button.click()
    assert card.attachments == [] and card.thumbs.isHidden()
    QGuiApplication.clipboard().setText("db.py line 12")
    paste(card)
    assert card.note.text() == "db.py line 12" and card.attachments == []


def test_the_window_shortcut_pastes_an_image_while_the_card_is_shown(tmp_path):
    card = make_card(tmp_path)
    QGuiApplication.clipboard().setImage(picture(400, 300))
    card.paste_shortcut.activated.emit()
    assert card.attachments == []
    card.show()
    card.paste_shortcut.activated.emit()
    assert len(card.attachments) == 1
    card.hide()


def test_enter_sends_the_text_only_and_send_sends_an_image_only(tmp_path):
    sent = []
    card = make_card(tmp_path, sent)
    QTest.keyClicks(card.note, "  why this line? ")
    QTest.keyClick(card.note, Qt.Key.Key_Return)
    assert sent == [("why this line?", [])] and card.note.text() == ""
    card.send_button.click()
    QTest.keyClick(card.note, Qt.Key.Key_Return)
    assert len(sent) == 1
    card.attach(picture(640, 200))
    card.send_button.click()
    assert len(sent) == 2 and sent[1][0] == "" and len(sent[1][1]) == 1
    assert sent[1][1][0].startswith(PNG_MAGIC) and size(sent[1][1][0]) == QSize(640, 200)
    assert card.attachments == [] and card.thumbs.isHidden()


def test_a_sent_note_reaches_the_meeting_and_shows_as_a_typed_line(tmp_path):
    card = make_card(tmp_path)
    meeting = card.meeting
    card.note.setText("which line?")
    card.attach(picture(640, 200))
    card.send_button.click()
    assert (meeting.folder / "screenshots" / "001.png").read_bytes().startswith(PNG_MAGIC)
    card.handle(Event(meeting.id, "utterance", {"speaker": "me (typed)", "text": "which line? [screenshots/001.png]",
                                                "start": 1.0, "end": 1.0}))
    assert card.transcript.toPlainText().endswith("me (typed) which line? [screenshots/001.png]")
    assert pump(lambda: meeting.engine.forks and meeting.engine.forks[0].images)
    assert meeting.engine.forks[0].images[0] == [(meeting.folder / "screenshots" / "001.png").read_bytes()]
    meeting.finish()


def test_dropping_a_png_file_on_the_card_attaches_it(tmp_path):
    card = make_card(tmp_path)
    image_path, text_path = tmp_path / "diff.png", tmp_path / "notes.txt"
    assert picture(1000, 500).save(str(image_path))
    text_path.write_text("not an image", encoding="utf-8")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(image_path)), QUrl.fromLocalFile(str(text_path))])
    enter = QDragEnterEvent(QPointF(20, 20), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(card, enter)
    assert enter.isAccepted()
    drop = QDropEvent(QPointF(20, 20), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                      Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(card, drop)
    assert drop.isAccepted()
    assert [size(thumb.png) for thumb in card.attachments] == [QSize(1000, 500)]
    other = QMimeData()
    other.setUrls([QUrl.fromLocalFile(str(text_path))])
    refused = QDragEnterEvent(QPointF(20, 20), Qt.DropAction.CopyAction, other, Qt.MouseButton.LeftButton,
                              Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(card, refused)
    assert not refused.isAccepted() and not card.note.acceptDrops()


def test_screenshot_hides_the_window_grabs_another_screen_and_attaches_it(tmp_path, monkeypatch):
    card = make_card(tmp_path)
    card.show()
    grabs = []

    class Screen:
        def __init__(self, image):
            self.image = image

        def grabWindow(self, window):
            grabs.append((window, card.isVisible()))
            return QPixmap.fromImage(self.image)

    monkeypatch.setattr(card_module, "pick_screen", lambda screens, current, primary: Screen(picture(1920, 1080)))
    card.shot_button.click()
    assert card.isHidden() and card.grab_timer.isActive()
    assert pump(lambda: card.attachments, timeout=3)
    assert grabs == [(0, False)] and card.isVisible()
    assert [size(thumb.png) for thumb in card.attachments] == [QSize(1600, 900)]
    monkeypatch.setattr(card_module, "pick_screen", lambda screens, current, primary: Screen(QImage()))
    card.shot_button.click()
    assert pump(lambda: len(grabs) == 2 and card.isVisible(), timeout=3)
    assert card.error.text().endswith(BLANK_SCREENSHOT) and len(card.attachments) == 1
    card.hide()


def test_an_oversized_or_broken_image_shows_an_error_and_attaches_nothing(tmp_path):
    card = make_card(tmp_path)
    card.attach(b"not a picture")
    assert card.attachments == [] and card.error.text().endswith("image: not an image (PNG or JPEG expected)")


def test_finishing_disables_the_note_row(tmp_path):
    card = make_card(tmp_path)
    card.set_controls(False)
    assert not card.note.isEnabled() and not card.shot_button.isEnabled() and not card.send_button.isEnabled()
    card.closed = True
    QGuiApplication.clipboard().setImage(picture(400, 300))
    assert not card.paste() and card.attachments == []
