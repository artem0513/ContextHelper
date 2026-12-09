import os

os.environ["QT_QPA_PLATFORM"] = "offscreen"

import sys
import time

from PySide6.QtCore import QCoreApplication, QMimeData, QPointF, QSize, Qt, QUrl
from PySide6.QtGui import QColor, QDragEnterEvent, QDropEvent, QGuiApplication, QImage, QPainter, QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from contexthelper.events import Event, EventBus
from contexthelper.meeting import Meeting
from contexthelper.ui import composer as composer_module
from contexthelper.ui.composer import BLANK_SCREENSHOT, note_placeholder
from contexthelper.ui.live import LiveView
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


def make_live(tmp_path, record: list | None = None) -> LiveView:
    meeting = Meeting(settings(tmp_path, hotkeys={}, sound=False), EventBus(), FakeEngine(), ScriptedRecognizer(),
                      NullSource(), session_info(tmp_path / "work"), "Sprint review", "review", "en")
    if record is not None:
        meeting.send_note = lambda text, images=(): record.append((text, list(images))) or True
    return LiveView(meeting)


def paste(live: LiveView) -> None:
    QTest.keyClick(live.composer.note, Qt.Key.Key_V, Qt.KeyboardModifier.ControlModifier)


def test_pasting_a_clipboard_image_adds_a_thumbnail_and_remove_drops_it(tmp_path):
    live = make_live(tmp_path)
    composer = live.composer
    keys = "⌘V" if sys.platform == "darwin" else "Ctrl+V"
    assert composer.note.placeholderText() == note_placeholder() == f"Add a note or paste a screenshot ({keys})…"
    assert composer.thumbs.isHidden()
    assert not composer.send_button.isEnabled()
    QGuiApplication.clipboard().setImage(picture(800, 400))
    paste(live)
    assert len(composer.attachments) == 1 and not composer.thumbs.isHidden() and composer.send_button.isEnabled()
    assert composer.attachments[0].png.startswith(PNG_MAGIC) and size(composer.attachments[0].png) == QSize(800, 400)
    assert composer.note.text() == ""
    QGuiApplication.clipboard().setImage(picture(3200, 1600))
    paste(live)
    assert [size(thumb.png) for thumb in composer.attachments] == [QSize(800, 400), QSize(1600, 800)]
    composer.attachments[0].remove_button.click()
    assert [size(thumb.png) for thumb in composer.attachments] == [QSize(1600, 800)]
    composer.attachments[0].remove_button.click()
    assert composer.attachments == [] and composer.thumbs.isHidden()
    QGuiApplication.clipboard().setText("db.py line 12")
    paste(live)
    assert composer.note.text() == "db.py line 12" and composer.attachments == []


def test_the_window_shortcut_pastes_an_image_while_the_live_screen_is_shown(tmp_path):
    live = make_live(tmp_path)
    QGuiApplication.clipboard().setImage(picture(400, 300))
    live.paste_shortcut.activated.emit()
    assert live.composer.attachments == []
    live.show()
    live.paste_shortcut.activated.emit()
    assert len(live.composer.attachments) == 1
    live.hide()


def test_enter_sends_shift_enter_breaks_the_line_and_send_sends_an_image_only(tmp_path):
    sent = []
    live = make_live(tmp_path, sent)
    note = live.composer.note
    QTest.keyClicks(note, "  why this line?")
    QTest.keyClick(note, Qt.Key.Key_Return, Qt.KeyboardModifier.ShiftModifier)
    QTest.keyClicks(note, "second ")
    assert note.text() == "  why this line?\nsecond " and sent == []
    QTest.keyClick(note, Qt.Key.Key_Return)
    assert sent == [("why this line?\nsecond", [])] and note.text() == ""
    live.composer.send_button.click()
    QTest.keyClick(note, Qt.Key.Key_Enter)
    assert len(sent) == 1
    live.composer.attach(picture(640, 200))
    live.composer.send_button.click()
    assert len(sent) == 2 and sent[1][0] == "" and len(sent[1][1]) == 1
    assert sent[1][1][0].startswith(PNG_MAGIC) and size(sent[1][1][0]) == QSize(640, 200)
    assert live.composer.attachments == [] and live.composer.thumbs.isHidden()


def test_the_note_field_grows_up_to_four_lines(tmp_path):
    live = make_live(tmp_path)
    live.resize(700, 600)
    live.show()
    note = live.composer.note
    one = note.height()
    note.setText("a\nb")
    two = note.height()
    note.setText("a\nb\nc\nd\ne\nf\ng")
    assert one < two < note.height() and note.height() == one + 3 * note.fontMetrics().lineSpacing()
    live.hide()


def test_a_sent_note_reaches_the_meeting_and_shows_as_a_typed_line(tmp_path):
    live = make_live(tmp_path)
    meeting = live.meeting
    live.composer.note.setText("which line?")
    live.composer.attach(picture(640, 200))
    live.composer.send_button.click()
    assert (meeting.folder / "screenshots" / "001.png").read_bytes().startswith(PNG_MAGIC)
    live.handle(Event(meeting.id, "utterance", {"index": 0, "speaker": "me (typed)",
                                                "text": "which line? [screenshots/001.png]", "start": 1.0,
                                                "end": 1.0}))
    line = live.transcript.lines[-1]
    assert (line.who.text(), line.text.text()) == ("Me (typed)", "which line? [screenshots/001.png]")
    assert pump(lambda: meeting.engine.forks and meeting.engine.forks[0].images)
    assert meeting.engine.forks[0].images[0] == [(meeting.folder / "screenshots" / "001.png").read_bytes()]
    meeting.finish()


def test_dropping_a_png_file_on_the_live_screen_attaches_it(tmp_path):
    live = make_live(tmp_path)
    image_path, text_path = tmp_path / "diff.png", tmp_path / "notes.txt"
    assert picture(1000, 500).save(str(image_path))
    text_path.write_text("not an image", encoding="utf-8")
    mime = QMimeData()
    mime.setUrls([QUrl.fromLocalFile(str(image_path)), QUrl.fromLocalFile(str(text_path))])
    enter = QDragEnterEvent(QPointF(20, 20), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                            Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(live, enter)
    assert enter.isAccepted()
    drop = QDropEvent(QPointF(20, 20), Qt.DropAction.CopyAction, mime, Qt.MouseButton.LeftButton,
                      Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(live, drop)
    assert drop.isAccepted()
    assert [size(thumb.png) for thumb in live.composer.attachments] == [QSize(1000, 500)]
    other = QMimeData()
    other.setUrls([QUrl.fromLocalFile(str(text_path))])
    refused = QDragEnterEvent(QPointF(20, 20), Qt.DropAction.CopyAction, other, Qt.MouseButton.LeftButton,
                              Qt.KeyboardModifier.NoModifier)
    QApplication.sendEvent(live, refused)
    assert not refused.isAccepted() and not live.composer.note.acceptDrops()


def test_attach_picks_image_files(tmp_path, monkeypatch):
    live = make_live(tmp_path)
    good, bad = tmp_path / "shot.png", tmp_path / "gone.png"
    assert picture(300, 200).save(str(good))
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *args: ([str(good), str(bad)], ""))
    live.composer.attach_button.click()
    assert [size(thumb.png) for thumb in live.composer.attachments] == [QSize(300, 200)]
    assert live.notice.text.text().startswith("Image: ") and "gone.png" in live.notice.text.text()


def test_screenshot_hides_the_window_grabs_another_screen_and_attaches_it(tmp_path, monkeypatch):
    live = make_live(tmp_path)
    live.show()
    grabs = []

    class Screen:
        def __init__(self, image):
            self.image = image

        def grabWindow(self, window):
            grabs.append((window, live.isVisible()))
            return QPixmap.fromImage(self.image)

    monkeypatch.setattr(composer_module, "pick_screen", lambda screens, current, primary: Screen(picture(1920, 1080)))
    live.composer.shot_button.click()
    assert live.isHidden() and live.composer.grab_timer.isActive()
    assert pump(lambda: live.composer.attachments, timeout=3)
    assert grabs == [(0, False)] and live.isVisible()
    assert [size(thumb.png) for thumb in live.composer.attachments] == [QSize(1600, 900)]
    monkeypatch.setattr(composer_module, "pick_screen", lambda screens, current, primary: Screen(QImage()))
    live.composer.shot_button.click()
    assert pump(lambda: len(grabs) == 2 and live.isVisible(), timeout=3)
    assert live.notice.text.text() == BLANK_SCREENSHOT[:1].upper() + BLANK_SCREENSHOT[1:]
    assert len(live.composer.attachments) == 1
    live.hide()


def test_an_oversized_or_broken_image_shows_an_error_and_attaches_nothing(tmp_path):
    live = make_live(tmp_path)
    live.composer.attach(b"not a picture")
    assert live.composer.attachments == [] and live.notice.text.text() == "Image: not an image (PNG or JPEG expected)"


def test_finishing_disables_the_composer(tmp_path):
    live = make_live(tmp_path)
    live.set_controls(False)
    composer = live.composer
    assert not composer.note.isEnabled() and not composer.shot_button.isEnabled()
    assert not composer.send_button.isEnabled() and not composer.attach_button.isEnabled()
    QGuiApplication.clipboard().setImage(picture(400, 300))
    assert not composer.paste() and composer.attachments == []
