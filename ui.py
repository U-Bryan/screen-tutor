"""Frameless, always-on-top, draggable result window with Markdown rendering."""

import markdown
from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtGui import QGuiApplication, QMouseEvent
from PyQt6.QtWidgets import (
    QComboBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from llm import PROVIDERS

CSS = """
body { font-family: 'Segoe UI', sans-serif; font-size: 14px; color: #eee; }
h1, h2, h3 { color: #8ecbff; }
code { background: #333; padding: 1px 4px; border-radius: 3px; }
pre { background: #2a2a2a; padding: 8px; border-radius: 4px; }
a { color: #8ecbff; }
strong { color: #fff; }
"""


class ResultWindow(QWidget):
    """Shows the model answer. Emits reaskRequested(provider) when the dropdown changes."""

    reaskRequested = pyqtSignal(str)

    def __init__(self, image_b64_png: str, provider: str, parent=None):
        super().__init__(parent)
        self._image = image_b64_png
        self._provider = provider
        self._drag_pos = None
        self._last_text = ""

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_StyledBackground, True)
        self.setStyleSheet(
            "ResultWindow { background: #1e1e1e; border: 1px solid #444; border-radius: 6px; }"
        )
        self.resize(560, 420)

        title = QLabel("Screen Tutor")
        title.setStyleSheet("color: #8ecbff; font-weight: bold; padding: 4px;")

        self.provider_combo = QComboBox()
        for key, cfg in PROVIDERS.items():
            self.provider_combo.addItem(cfg["label"], key)
        self.provider_combo.setCurrentIndex(self.provider_combo.findData(provider))
        self.provider_combo.currentIndexChanged.connect(self._on_provider_changed)

        copy_btn = QPushButton("Copy")
        copy_btn.clicked.connect(self._copy)
        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.close)

        header = QHBoxLayout()
        header.addWidget(title)
        header.addStretch(1)
        header.addWidget(QLabel("Provider:"))
        header.addWidget(self.provider_combo)
        header.addWidget(copy_btn)
        header.addWidget(close_btn)

        self.view = QTextBrowser()
        self.view.setOpenExternalLinks(True)
        self.view.setStyleSheet("QTextBrowser { background: #1e1e1e; border: none; }")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addLayout(header)
        layout.addWidget(self.view)

    # --- content ---

    def show_loading(self):
        self._set_html("<p><i>Asking the model...</i></p>")

    def show_result(self, text: str):
        self._last_text = text
        html = markdown.markdown(text, extensions=["fenced_code", "tables"])
        self._set_html(html)

    def show_error(self, message: str):
        self._last_text = message
        self._set_html(
            f"<p style='color:#ff8080;'><strong>Error:</strong> {message}</p>"
        )

    def _set_html(self, body_html: str):
        self.view.setHtml(f"<html><head><style>{CSS}</style></head><body>{body_html}</body></html>")

    def _copy(self):
        QGuiApplication.clipboard().setText(self._last_text)

    def _on_provider_changed(self, _index: int):
        provider = self.provider_combo.currentData()
        if provider and provider != self._provider:
            self._provider = provider
            self.reaskRequested.emit(provider)

    # --- dragging (frameless window) ---

    def mousePressEvent(self, event: QMouseEvent):
        if event.button() == Qt.MouseButton.LeftButton:
            self._drag_pos = event.globalPosition().toPoint() - self.frameGeometry().topLeft()
            event.accept()

    def mouseMoveEvent(self, event: QMouseEvent):
        if self._drag_pos is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_pos)
            event.accept()

    def mouseReleaseEvent(self, event: QMouseEvent):
        self._drag_pos = None
