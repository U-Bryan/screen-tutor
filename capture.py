"""Full-screen region-selection overlay and screen capture."""

import base64

import mss
from PyQt6.QtCore import QRect, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QColor, QMouseEvent, QPainter, QPen
from PyQt6.QtWidgets import QApplication, QWidget

PROMPT_TEXT = "Drag to select a region  -  Release to capture  -  Esc to cancel"


class RegionSelector(QWidget):
    """Full-screen translucent overlay. Emits regionSelected(QRect) on mouse release."""

    regionSelected = pyqtSignal(QRect)

    def __init__(self):
        super().__init__()
        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setCursor(Qt.CursorShape.CrossCursor)

        screen = QApplication.primaryScreen().geometry()
        self.setGeometry(screen)

        self._origin = None
        self._current = QRect()

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.pos()
            self._current = QRect(self._origin, self._origin)
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent):
        if self._origin is not None:
            self._current = QRect(self._origin, event.pos()).normalized()
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton and self._origin is not None:
            rect = QRect(self._origin, event.pos()).normalized()
            self._origin = None
            self.close()
            if rect.width() >= 5 and rect.height() >= 5:
                # Defer the emit so capture/ask run after this event handler
                # returns and the overlay is fully closed (no reentrancy).
                QTimer.singleShot(0, lambda: self.regionSelected.emit(rect))

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape:
            self.close()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # Dim the screen by drawing four rects around the selection.
        # (Avoids CompositionMode_Clear, which can crash natively on
        # Windows translucent widgets.)
        dim = QColor(0, 0, 0, 120)
        r = self._current if not self._current.isNull() else QRect()
        painter.fillRect(QRect(0, 0, self.width(), r.top()), dim)                       # top
        painter.fillRect(QRect(0, r.bottom() + 1, self.width(), self.height() - r.bottom() - 1), dim)  # bottom
        painter.fillRect(QRect(0, r.top(), r.left(), r.height()), dim)                     # left
        painter.fillRect(QRect(r.right() + 1, r.top(), self.width() - r.right() - 1, r.height()), dim)  # right

        if not r.isNull():
            pen = QPen(QColor(80, 180, 255), 2)
            painter.setPen(pen)
            painter.drawRect(r)

        painter.setPen(QColor(255, 255, 255))
        painter.drawText(20, 40, PROMPT_TEXT)
        painter.end()


def capture_region_base64_png(rect: QRect) -> str:
    """Capture a screen region with mss and return it as a base64 PNG string."""
    monitor = {
        "left": rect.x(),
        "top": rect.y(),
        "width": rect.width(),
        "height": rect.height(),
    }
    with mss.mss() as sct:
        shot = sct.grab(monitor)
        png_bytes = mss.tools.to_png(shot.rgb, shot.size)
    return base64.b64encode(png_bytes).decode("ascii")
