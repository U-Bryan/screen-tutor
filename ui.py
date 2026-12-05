"""Frameless streaming ResultWindow, startup ApiKeyDialog, and tabbed SettingsDialog."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import markdown
from PyQt6.QtCore import QPoint, QRect, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import QGuiApplication, QKeySequence, QMouseEvent, QPixmap, QShortcut
from PyQt6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSizeGrip,
    QTabWidget,
    QTextBrowser,
    QVBoxLayout,
    QWidget,
)

from config import DEFAULT_HOTKEYS, is_autostart_enabled, set_autostart
from llm import MODE_ORDER, MODES, PROVIDER_ORDER, PROVIDERS

BODY_CSS = """
body {
    color: #e4e4e7;
    font-family: "Segoe UI", system-ui, sans-serif;
    font-size: 10.5pt;
    line-height: 1.5;
}
h1, h2, h3 { color: #f4f4f5; margin: 10px 0 4px 0; }
p { margin: 6px 0; }
a { color: #60a5fa; }
code {
    background-color: #27272a;
    color: #93c5fd;
    padding: 1px 4px;
    border-radius: 3px;
    font-family: "Cascadia Code", "Consolas", monospace;
    font-size: 9.5pt;
}
pre {
    background-color: #111114;
    border: 1px solid #2e2e36;
    padding: 8px 10px;
    border-radius: 6px;
    font-family: "Cascadia Code", "Consolas", monospace;
    font-size: 9.3pt;
    white-space: pre-wrap;
}
pre code { background: transparent; color: #e4e4e7; padding: 0; }
blockquote {
    border-left: 3px solid #38bdf8;
    margin: 6px 0;
    padding-left: 10px;
    color: #a1a1aa;
}
table { border-collapse: collapse; margin: 8px 0; width: 100%; }
th, td { border: 1px solid #3f3f46; padding: 4px 8px; text-align: left; }
th { background-color: #27272a; color: #fafafa; }
hr { border: none; border-top: 1px solid #2e2e36; margin: 10px 0; }
.user-q {
    background-color: #1f2937;
    border-left: 3px solid #38bdf8;
    padding: 6px 10px;
    margin: 10px 0 6px 0;
    color: #dbeafe;
}
.err { color: #f87171; }
.muted { color: #9ca3af; }
"""

WINDOW_QSS = """
QWidget#Root {
    background-color: #18181b;
    border: 1px solid #32323a;
    border-radius: 10px;
    color: #e4e4e7;
}
QWidget#Header {
    background-color: #202026;
    border-top-left-radius: 10px;
    border-top-right-radius: 10px;
    border-bottom: 1px solid #2e2e36;
}
QComboBox {
    background-color: #27272a;
    color: #f4f4f5;
    border: 1px solid #3f3f46;
    border-radius: 5px;
    padding: 3px 8px;
    font-size: 9pt;
}
QComboBox::drop-down { border: none; width: 18px; }
QComboBox QAbstractItemView {
    background-color: #27272a;
    color: #f4f4f5;
    selection-background-color: #2563eb;
    border: 1px solid #3f3f46;
}
QPushButton {
    background-color: #27272a;
    color: #e4e4e7;
    border: 1px solid #3f3f46;
    border-radius: 5px;
    padding: 3px 9px;
    font-size: 9pt;
}
QPushButton:hover { background-color: #32323a; border-color: #52525b; }
QPushButton:checked { background-color: #1d4ed8; border-color: #3b82f6; color: #ffffff; }
QPushButton#CloseBtn:hover { background-color: #dc2626; border-color: #ef4444; color: #ffffff; }
QPushButton#AccentBtn {
    background-color: #2563eb;
    border-color: #3b82f6;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#AccentBtn:hover { background-color: #1d4ed8; }
QPushButton#StopBtn {
    background-color: #991b1b;
    border-color: #dc2626;
    color: #ffffff;
    font-weight: 600;
}
QTextBrowser {
    background-color: #18181b;
    color: #f4f4f5;
    border: none;
    padding: 6px 10px;
    selection-background-color: #2563eb;
    selection-color: #ffffff;
}
QLineEdit#FollowUpInput {
    background-color: #202026;
    color: #f4f4f5;
    border: 1px solid #3f3f46;
    border-radius: 6px;
    padding: 6px 10px;
    font-size: 9.5pt;
}
QLineEdit#FollowUpInput:focus { border-color: #38bdf8; }
QLabel#MetaBar {
    color: #a1a1aa;
    font-size: 8.5pt;
}
"""


@dataclass
class HistoryEntry:
    data_uri: str
    thumbnail: QPixmap
    width: int
    height: int
    byte_size: int
    anchor_rect: QRect
    provider: str
    mode: str
    messages: list[dict[str, Any]] = field(default_factory=list)
    turns: list[tuple[str, str]] = field(default_factory=list)  # [(user_label, assistant_md)]
    last_meta: str = ""
    last_error: str = ""


def _render_md(text: str) -> str:
    return markdown.markdown(text, extensions=["fenced_code", "tables", "sane_lists"])


def _escape_html(text: str) -> str:
    return (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )


# ── Startup API Key Dialog ────────────────────────────────────────────────────

class ApiKeyDialog(QDialog):
    def __init__(self, cfg: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Screen Tutor — Quick Setup")
        self.setMinimumWidth(440)
        self._cfg = cfg

        layout = QVBoxLayout(self)
        info = QLabel(
            "Choose a vision provider and enter its API key (or pick Ollama for free local AI).\n"
            "Keys are encrypted with Windows DPAPI in %APPDATA%\\ScreenTutor\\config.json."
        )
        info.setWordWrap(True)
        layout.addWidget(info)

        form = QFormLayout()
        self.provider_combo = QComboBox()
        for pid in PROVIDER_ORDER:
            self.provider_combo.addItem(PROVIDERS[pid]["label"], pid)
        cur = cfg.get("provider", "gemini")
        idx = self.provider_combo.findData(cur)
        if idx >= 0:
            self.provider_combo.setCurrentIndex(idx)

        self.key_input = QLineEdit()
        self.key_input.setEchoMode(QLineEdit.EchoMode.Password)
        self.key_input.setPlaceholderText("Paste API key…")

        form.addRow("Provider:", self.provider_combo)
        form.addRow("API Key:", self.key_input)
        layout.addLayout(form)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        self.provider_combo.currentIndexChanged.connect(self._sync_key_field)
        self._sync_key_field()

    def _sync_key_field(self) -> None:
        pid = self.provider_combo.currentData()
        needs = PROVIDERS[pid]["requires_key"]
        saved = (self._cfg.get("keys") or {}).get(pid, "")
        self.key_input.setText(saved)
        self.key_input.setEnabled(True)
        self.key_input.setPlaceholderText(
            "Paste API key…" if needs else "Optional (not required for local Ollama)"
        )

    def values(self) -> tuple[str, str]:
        return self.provider_combo.currentData(), self.key_input.text().strip()


# ── Full Settings Dialog ──────────────────────────────────────────────────────

class SettingsDialog(QDialog):
    def __init__(self, cfg: dict[str, Any], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Screen Tutor — Settings")
        self.setMinimumWidth(520)
        self._cfg = cfg

        root = QVBoxLayout(self)
        tabs = QTabWidget()
        root.addWidget(tabs)

        # Tab 1: Providers & Keys
        tab_keys = QWidget()
        kf = QFormLayout(tab_keys)

        self.default_provider = QComboBox()
        for pid in PROVIDER_ORDER:
            self.default_provider.addItem(PROVIDERS[pid]["label"], pid)
        pidx = self.default_provider.findData(cfg.get("provider", "gemini"))
        if pidx >= 0:
            self.default_provider.setCurrentIndex(pidx)
        kf.addRow("Default Provider:", self.default_provider)

        self.key_fields: dict[str, QLineEdit] = {}
        self.model_fields: dict[str, QLineEdit] = {}
        for pid in PROVIDER_ORDER:
            spec = PROVIDERS[pid]
            kedit = QLineEdit((cfg.get("keys") or {}).get(pid, ""))
            kedit.setEchoMode(QLineEdit.EchoMode.Password)
            kedit.setPlaceholderText(
                "Leave blank to clear key" if spec["requires_key"] else "Optional"
            )
            self.key_fields[pid] = kedit

            medit = QLineEdit((cfg.get("models") or {}).get(pid, ""))
            medit.setPlaceholderText(spec["model"])
            self.model_fields[pid] = medit

            row = QHBoxLayout()
            row.addWidget(kedit, 3)
            row.addWidget(medit, 2)
            kf.addRow(f"{spec['label']}:", row)

        self.custom_url = QLineEdit(cfg.get("custom_base_url", ""))
        self.custom_url.setPlaceholderText("e.g. https://openrouter.ai/api/v1")
        kf.addRow("Custom Base URL:", self.custom_url)

        key_note = QLabel(
            "Left box = API Key (DPAPI-encrypted). Right box = Model override (leave blank for default)."
        )
        key_note.setStyleSheet("color: #71717a; font-size: 8.5pt;")
        key_note.setWordWrap(True)
        kf.addRow(key_note)
        tabs.addTab(tab_keys, "Providers & Models")

        # Tab 2: Hotkeys & Behavior
        tab_beh = QWidget()
        bf = QFormLayout(tab_beh)
        hk = cfg.get("hotkeys") or DEFAULT_HOTKEYS
        self.hk_capture = QLineEdit(hk.get("capture", DEFAULT_HOTKEYS["capture"]))
        self.hk_clipboard = QLineEdit(hk.get("clipboard", DEFAULT_HOTKEYS["clipboard"]))
        self.hk_toggle = QLineEdit(hk.get("toggle", DEFAULT_HOTKEYS["toggle"]))
        bf.addRow("Capture Region:", self.hk_capture)
        bf.addRow("Ask from Clipboard:", self.hk_clipboard)
        bf.addRow("Toggle Last Window:", self.hk_toggle)

        self.default_mode = QComboBox()
        for mid in MODE_ORDER:
            self.default_mode.addItem(MODES[mid]["name"], mid)
        midx = self.default_mode.findData(cfg.get("mode", "solve"))
        if midx >= 0:
            self.default_mode.setCurrentIndex(midx)
        bf.addRow("Default Mode:", self.default_mode)

        self.lang_input = QLineEdit(cfg.get("target_language", "English"))
        bf.addRow("Translate Target:", self.lang_input)

        self.autostart_cb = QCheckBox("Start Screen Tutor automatically when Windows starts")
        self.autostart_cb.setChecked(is_autostart_enabled())
        bf.addRow("", self.autostart_cb)
        tabs.addTab(tab_beh, "Hotkeys & Behavior")

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel
        )
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    def apply_to(self, cfg: dict[str, Any]) -> None:
        cfg["provider"] = self.default_provider.currentData()
        cfg["mode"] = self.default_mode.currentData()
        cfg["target_language"] = self.lang_input.text().strip() or "English"
        cfg["custom_base_url"] = self.custom_url.text().strip()

        keys = {}
        models = {}
        for pid in PROVIDER_ORDER:
            k = self.key_fields[pid].text().strip()
            if k:
                keys[pid] = k
            m = self.model_fields[pid].text().strip()
            if m:
                models[pid] = m
        cfg["keys"] = keys
        cfg["models"] = models
        cfg["hotkeys"] = {
            "capture": self.hk_capture.text().strip() or DEFAULT_HOTKEYS["capture"],
            "clipboard": self.hk_clipboard.text().strip() or DEFAULT_HOTKEYS["clipboard"],
            "toggle": self.hk_toggle.text().strip() or DEFAULT_HOTKEYS["toggle"],
        }
        set_autostart(self.autostart_cb.isChecked())


# ── Draggable, Resizable, Streaming Result Window ─────────────────────────────

class ResultWindow(QWidget):
    reaskRequested = pyqtSignal(str, str)     # provider, mode
    followUpRequested = pyqtSignal(str)       # user follow-up text
    stopRequested = pyqtSignal()
    historyStepRequested = pyqtSignal(int)    # -1 or +1
    settingsRequested = pyqtSignal()
    sizeChanged = pyqtSignal(int, int)

    def __init__(self, width: int = 520, height: int = 460, pinned: bool = True) -> None:
        flags = Qt.WindowType.FramelessWindowHint | Qt.WindowType.Tool
        if pinned:
            flags |= Qt.WindowType.WindowStaysOnTopHint
        super().__init__(None, flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.resize(max(420, width), max(300, height))

        self._pinned = pinned
        self._dim_opacity = False
        self._drag_offset: QPoint | None = None
        self._streaming = False
        self._stream_buffer = ""
        self._entry: HistoryEntry | None = None
        self._syncing_combos = False

        # Batch Markdown renders during token streaming (max 20 fps)
        self._render_timer = QTimer(self)
        self._render_timer.setInterval(50)
        self._render_timer.timeout.connect(self._flush_stream_render)

        self._build_ui()
        self._bind_shortcuts()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)

        self._root = QWidget()
        self._root.setObjectName("Root")
        self._root.setStyleSheet(WINDOW_QSS)
        outer.addWidget(self._root)

        main = QVBoxLayout(self._root)
        main.setContentsMargins(0, 0, 0, 6)
        main.setSpacing(0)

        # ── Header bar (draggable) ────────────────────────────────────────────
        self._header = QWidget()
        self._header.setObjectName("Header")
        hl = QHBoxLayout(self._header)
        hl.setContentsMargins(10, 7, 8, 7)
        hl.setSpacing(6)

        self.prev_btn = QPushButton("◀")
        self.prev_btn.setFixedWidth(26)
        self.prev_btn.setToolTip("Previous capture")
        self.prev_btn.clicked.connect(lambda: self.historyStepRequested.emit(-1))

        self.hist_label = QLabel("1/1")
        self.hist_label.setStyleSheet("color: #a1a1aa; font-size: 8.5pt;")

        self.next_btn = QPushButton("▶")
        self.next_btn.setFixedWidth(26)
        self.next_btn.setToolTip("Next capture")
        self.next_btn.clicked.connect(lambda: self.historyStepRequested.emit(1))

        self.mode_combo = QComboBox()
        for mid in MODE_ORDER:
            self.mode_combo.addItem(MODES[mid]["short"], mid)
        self.mode_combo.currentIndexChanged.connect(self._on_selector_changed)

        self.provider_combo = QComboBox()
        for pid in PROVIDER_ORDER:
            self.provider_combo.addItem(PROVIDERS[pid]["label"], pid)
        self.provider_combo.currentIndexChanged.connect(self._on_selector_changed)

        self.pin_btn = QPushButton("Pin")
        self.pin_btn.setCheckable(True)
        self.pin_btn.setChecked(self._pinned)
        self.pin_btn.setToolTip("Keep always on top")
        self.pin_btn.clicked.connect(self._toggle_pin)

        self.opacity_btn = QPushButton("85%")
        self.opacity_btn.setCheckable(True)
        self.opacity_btn.setToolTip("Toggle translucent peek")
        self.opacity_btn.clicked.connect(self._toggle_opacity)

        self.copy_btn = QPushButton("Copy")
        self.copy_btn.setToolTip("Copy Markdown (Ctrl+C)")
        self.copy_btn.clicked.connect(self._copy_markdown)

        self.close_btn = QPushButton("×")
        self.close_btn.setObjectName("CloseBtn")
        self.close_btn.setFixedWidth(28)
        self.close_btn.setToolTip("Close (Esc)")
        self.close_btn.clicked.connect(self.hide)

        for w in (
            self.prev_btn,
            self.hist_label,
            self.next_btn,
            self.mode_combo,
            self.provider_combo,
        ):
            hl.addWidget(w)
        hl.addStretch(1)
        for w in (self.pin_btn, self.opacity_btn, self.copy_btn, self.close_btn):
            hl.addWidget(w)

        main.addWidget(self._header)

        # ── Capture preview strip ─────────────────────────────────────────────
        strip = QHBoxLayout()
        strip.setContentsMargins(10, 6, 10, 4)
        strip.setSpacing(8)
        self.thumb_label = QLabel()
        self.thumb_label.setFixedSize(72, 44)
        self.thumb_label.setStyleSheet(
            "background: #111114; border: 1px solid #2e2e36; border-radius: 4px;"
        )
        self.thumb_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self.meta_label = QLabel("")
        self.meta_label.setObjectName("MetaBar")
        self.meta_label.setWordWrap(True)

        self.action_btn = QPushButton("Retry")
        self.action_btn.hide()
        self.action_btn.clicked.connect(self._on_action_btn)

        strip.addWidget(self.thumb_label)
        strip.addWidget(self.meta_label, 1)
        strip.addWidget(self.action_btn)
        main.addLayout(strip)

        # ── Markdown body ─────────────────────────────────────────────────────
        self.body = QTextBrowser()
        self.body.setOpenExternalLinks(True)
        self.body.document().setDefaultStyleSheet(BODY_CSS)
        main.addWidget(self.body, 1)

        # ── Follow-up input + resize grip ─────────────────────────────────────
        foot = QHBoxLayout()
        foot.setContentsMargins(10, 6, 6, 2)
        foot.setSpacing(6)

        self.followup_input = QLineEdit()
        self.followup_input.setObjectName("FollowUpInput")
        self.followup_input.setPlaceholderText("Ask a follow-up about this capture… (Enter)")
        self.followup_input.returnPressed.connect(self._submit_followup)

        self.send_btn = QPushButton("Ask")
        self.send_btn.setObjectName("AccentBtn")
        self.send_btn.clicked.connect(self._on_send_or_stop)

        grip = QSizeGrip(self)
        grip.setFixedSize(16, 16)

        foot.addWidget(self.followup_input, 1)
        foot.addWidget(self.send_btn)
        foot.addWidget(grip, 0, Qt.AlignmentFlag.AlignBottom)
        main.addLayout(foot)

    def _bind_shortcuts(self) -> None:
        QShortcut(QKeySequence("Esc"), self, activated=self.hide)
        QShortcut(QKeySequence("Ctrl+R"), self, activated=self._retry_current)

    # ── Smart positioning near captured region ────────────────────────────────

    def position_near(self, anchor: QRect) -> None:
        screen = (
            QGuiApplication.screenAt(anchor.center())
            if not anchor.isEmpty()
            else QGuiApplication.primaryScreen()
        ) or QGuiApplication.primaryScreen()
        avail = screen.availableGeometry()
        w, h = self.width(), self.height()

        if anchor.isEmpty():
            x = avail.center().x() - w // 2
            y = avail.center().y() - h // 2
        else:
            # Prefer right of capture, else left, else below, else centered
            if anchor.right() + 16 + w <= avail.right():
                x, y = anchor.right() + 16, anchor.top()
            elif anchor.left() - 16 - w >= avail.left():
                x, y = anchor.left() - 16 - w, anchor.top()
            elif anchor.bottom() + 16 + h <= avail.bottom():
                x, y = anchor.left(), anchor.bottom() + 16
            else:
                x = avail.center().x() - w // 2
                y = avail.center().y() - h // 2

        x = max(avail.left() + 8, min(x, avail.right() - w - 8))
        y = max(avail.top() + 8, min(y, avail.bottom() - h - 8))
        self.move(x, y)

    # ── State rendering ───────────────────────────────────────────────────────

    def load_entry(self, entry: HistoryEntry, index: int, total: int) -> None:
        self._entry = entry
        self._syncing_combos = True
        try:
            mi = self.mode_combo.findData(entry.mode)
            if mi >= 0:
                self.mode_combo.setCurrentIndex(mi)
            pi = self.provider_combo.findData(entry.provider)
            if pi >= 0:
                self.provider_combo.setCurrentIndex(pi)
        finally:
            self._syncing_combos = False

        self.hist_label.setText(f"{index + 1}/{total}")
        self.prev_btn.setEnabled(index > 0)
        self.next_btn.setEnabled(index < total - 1)
        self.thumb_label.setPixmap(entry.thumbnail)
        self._update_meta(entry.last_meta)
        self.action_btn.hide()

        if entry.last_error:
            self.show_error(entry.last_error)
        elif entry.turns:
            self._render_conversation(entry.turns)
        else:
            self.body.setHtml("<p class='muted'>Ready.</p>")

    def begin_stream(self, status: str) -> None:
        self._streaming = True
        self._stream_buffer = ""
        self.action_btn.hide()
        self.send_btn.setText("Stop")
        self.send_btn.setObjectName("StopBtn")
        self.send_btn.style().unpolish(self.send_btn)
        self.send_btn.style().polish(self.send_btn)
        self.followup_input.setEnabled(False)
        self._update_meta(status)
        self._render_timer.start()
        self._flush_stream_render()

    def append_chunk(self, delta: str) -> None:
        self._stream_buffer += delta

    def finish_stream(self, full_text: str, meta_suffix: str) -> None:
        self._streaming = False
        self._render_timer.stop()
        self._stream_buffer = ""
        self._reset_send_btn()
        self._update_meta(meta_suffix)
        if self._entry is not None:
            self._render_conversation(self._entry.turns)

    def show_error(self, message: str) -> None:
        self._streaming = False
        self._render_timer.stop()
        self._reset_send_btn()
        escaped = _escape_html(message)
        self.body.setHtml(f"<p class='err'><b>Error:</b> {escaped}</p>")
        if "key" in message.lower() or "401" in message or "base url" in message.lower():
            self.action_btn.setText("Open Settings")
        else:
            self.action_btn.setText("Retry")
        self.action_btn.show()

    def _reset_send_btn(self) -> None:
        self.send_btn.setText("Ask")
        self.send_btn.setObjectName("AccentBtn")
        self.send_btn.style().unpolish(self.send_btn)
        self.send_btn.style().polish(self.send_btn)
        self.followup_input.setEnabled(True)

    def _update_meta(self, extra: str = "") -> None:
        if self._entry is None:
            self.meta_label.setText(extra)
            return
        kb = max(1, round(self._entry.byte_size / 1024))
        base = f"{self._entry.width}×{self._entry.height} px  •  {kb} KB"
        self.meta_label.setText(f"{base}  •  {extra}" if extra else base)

    def _flush_stream_render(self) -> None:
        if not self._streaming:
            return
        prior = self._entry.turns if self._entry else []
        live_text = self._stream_buffer or "_Thinking…_"
        self._render_conversation(prior, streaming_tail=live_text)

    def _render_conversation(
        self,
        turns: list[tuple[str, str]],
        streaming_tail: str | None = None,
    ) -> None:
        sb = self.body.verticalScrollBar()
        at_bottom = sb.value() >= sb.maximum() - 28
        prev_val = sb.value()

        parts: list[str] = []
        for idx, (user_q, answer_md) in enumerate(turns):
            if idx > 0 and user_q:
                parts.append(f"<div class='user-q'><b>You:</b> {_escape_html(user_q)}</div>")
            parts.append(_render_md(answer_md))

        if streaming_tail is not None:
            parts.append(_render_md(streaming_tail))

        self.body.setHtml("".join(parts))
        sb.setValue(sb.maximum() if at_bottom else prev_val)

    # ── Interaction handlers ──────────────────────────────────────────────────

    def _on_selector_changed(self) -> None:
        if self._syncing_combos or self._entry is None:
            return
        self.reaskRequested.emit(
            self.provider_combo.currentData(),
            self.mode_combo.currentData(),
        )

    def _retry_current(self) -> None:
        if self._entry is not None:
            self.reaskRequested.emit(
                self.provider_combo.currentData(),
                self.mode_combo.currentData(),
            )

    def _on_action_btn(self) -> None:
        if self.action_btn.text() == "Open Settings":
            self.settingsRequested.emit()
        else:
            self._retry_current()

    def _on_send_or_stop(self) -> None:
        if self._streaming:
            self.stopRequested.emit()
        else:
            self._submit_followup()

    def _submit_followup(self) -> None:
        text = self.followup_input.text().strip()
        if not text or self._streaming:
            return
        self.followup_input.clear()
        self.followUpRequested.emit(text)

    def _copy_markdown(self) -> None:
        if self._entry is None or not self._entry.turns:
            return
        md = "\n\n---\n\n".join(ans for _, ans in self._entry.turns if ans)
        cb = QGuiApplication.clipboard()
        if cb:
            cb.setText(md)
        self.copy_btn.setText("Copied!")
        QTimer.singleShot(1200, lambda: self.copy_btn.setText("Copy"))

    def _toggle_pin(self) -> None:
        self._pinned = self.pin_btn.isChecked()
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, self._pinned)
        if was_visible:
            self.show()

    def _toggle_opacity(self) -> None:
        self._dim_opacity = self.opacity_btn.isChecked()
        self.setWindowOpacity(0.84 if self._dim_opacity else 1.0)

    # ── Window dragging & size persistence ────────────────────────────────────

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            if self._header.geometry().contains(event.position().toPoint()):
                self._drag_offset = (
                    event.globalPosition().toPoint() - self.frameGeometry().topLeft()
                )

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._drag_offset is not None and event.buttons() & Qt.MouseButton.LeftButton:
            self.move(event.globalPosition().toPoint() - self._drag_offset)

    def mouseReleaseEvent(self, _event: QMouseEvent) -> None:
        self._drag_offset = None

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self.sizeChanged.emit(self.width(), self.height())
