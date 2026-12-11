from dataclasses import dataclass

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QWidget

from contexthelper.ui import theme
from contexthelper.ui.widgets import button, icon_button, label, row


@dataclass
class Hint:
    id: int | None = None
    say: str = ""
    why: str = ""
    source: str = ""
    reason: str = ""
    translation: str = ""
    language: str = ""
    pending: bool = False


class HintNavigation(QWidget):
    moved = Signal(int)
    latest_clicked = Signal()

    def __init__(self, compact: bool = False):
        super().__init__()
        height = 24 if compact else theme.SMALL_HEIGHT
        if compact:
            self.previous = icon_button("arrow-left", "Previous hint", height, "muted")
            self.next = icon_button("chevron-right", "Next hint", height, "muted")
        else:
            self.previous = button("Previous", "ghost", "arrow-left", "Previous hint", height, "muted")
            self.next = button("Next", "ghost", "chevron-right", "Next hint", height, "muted")
        self.position = label("", "caption", "muted")
        self.latest = button("Latest", "ghost", tooltip="Return to the latest hint", height=height, tone="muted")
        self.previous.clicked.connect(lambda: self.moved.emit(-1))
        self.next.clicked.connect(lambda: self.moved.emit(1))
        self.latest.clicked.connect(self.latest_clicked.emit)
        if compact:
            for control in (self.previous, self.next, self.latest):
                control.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.setLayout(row(self.previous, self.position, self.next, self.latest, spacing=4))
        self.hide()

    def show_position(self, count: int, position: int, newest: int, browsing: bool, enabled: bool) -> None:
        self.position.setText("Live" if position == count else f"{position + 1} / {count}")
        self.previous.setEnabled(enabled and position > 0)
        self.next.setEnabled(enabled and position < newest)
        self.latest.setEnabled(enabled)
        self.latest.setVisible(browsing)
        self.setVisible(count > 1 or (count == 1 and (newest == count or browsing)))
