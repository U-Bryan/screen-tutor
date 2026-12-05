"""Multi-monitor freeze-frame region selector, clipboard capture, and smart encoding."""

from __future__ import annotations

import base64
from dataclasses import dataclass

from PyQt6.QtCore import QBuffer, QByteArray, QObject, QPoint, QRect, Qt, QTimer, pyqtSignal
from PyQt6.QtGui import (
    QColor,
    QFont,
    QGuiApplication,
    QImage,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QScreen,
)
from PyQt6.QtWidgets import QWidget

from llm import MODE_ORDER, MODES

PNG_SIZE_THRESHOLD = 250_000  # Keep lossless PNG for sharp text up to 250 KB


@dataclass
class CapturePayload:
    data_uri: str
    mime: str
    width: int
    height: int
    byte_size: int
    thumbnail: QPixmap
    anchor_rect: QRect
    mode: str


def encode_qimage(
    image: QImage,
    max_dim: int = 1600,
    anchor_rect: QRect | None = None,
    mode: str = "solve",
) -> CapturePayload:
    """Downscale oversized images and choose lossless PNG or compact JPEG."""
    if image.isNull():
        raise ValueError("Captured image is empty.")

    if max(image.width(), image.height()) > max_dim:
        image = image.scaled(
            max_dim,
            max_dim,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )

    # Try lossless PNG first (best clarity for equations, code, and small UI text)
    png_bytes = _save_qimage_bytes(image, b"PNG", -1)
    if len(png_bytes) <= PNG_SIZE_THRESHOLD:
        raw, mime = png_bytes, "image/png"
    else:
        jpg_bytes = _save_qimage_bytes(image, b"JPEG", 88)
        if jpg_bytes and len(jpg_bytes) < len(png_bytes):
            raw, mime = jpg_bytes, "image/jpeg"
        else:
            raw, mime = png_bytes, "image/png"

    b64 = base64.b64encode(raw).decode("ascii")
    thumb = QPixmap.fromImage(image).scaled(
        72,
        44,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )
    return CapturePayload(
        data_uri=f"data:{mime};base64,{b64}",
        mime=mime,
        width=image.width(),
        height=image.height(),
        byte_size=len(raw),
        thumbnail=thumb,
        anchor_rect=anchor_rect or QRect(),
        mode=mode,
    )


def _save_qimage_bytes(image: QImage, fmt: bytes, quality: int) -> bytes:
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    image.save(buf, fmt.decode("ascii"), quality)
    buf.close()
    return bytes(ba.data())


def capture_clipboard_image(max_dim: int = 1600, mode: str = "solve") -> CapturePayload | None:
    """Grab an image directly from the Windows clipboard if present."""
    cb = QGuiApplication.clipboard()
    if cb is None:
        return None
    img = cb.image()
    if img.isNull():
        return None
    return encode_qimage(img, max_dim=max_dim, anchor_rect=QRect(), mode=mode)


def _grab_screen_pixmap(screen: QScreen) -> QPixmap:
    """Native Qt freeze-frame capture per monitor (handles mixed DPI cleanly)."""
    pm = screen.grabWindow(0)
    if not pm.isNull():
        return pm

    # Fallback to mss if a driver rejects Qt's grabWindow
    import mss

    geom = screen.geometry()
    dpr = screen.devicePixelRatio()
    mon = {
        "left": int(geom.x() * dpr),
        "top": int(geom.y() * dpr),
        "width": int(geom.width() * dpr),
        "height": int(geom.height() * dpr),
    }
    with mss.mss() as sct:
        shot = sct.grab(mon)
    img = QImage(
        shot.bgra,
        shot.width,
        shot.height,
        shot.width * 4,
        QImage.Format.Format_RGB32,
    ).copy()
    return QPixmap.fromImage(img)


class _ScreenOverlay(QWidget):
    """Single-monitor freeze-frame selector with loupe, crosshair, and mode HUD."""

    completed = pyqtSignal(QImage, QRect, str)
    cancelled = pyqtSignal()
    modeChanged = pyqtSignal(str)

    def __init__(self, screen: QScreen, frozen: QPixmap, mode: str) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool,
        )
        self._screen = screen
        self._frozen = frozen
        self._mode = mode
        self._origin: QPoint | None = None
        self._current: QRect | None = None
        self._cursor_pos: QPoint | None = None

        self.setGeometry(screen.geometry())
        self.setCursor(Qt.CursorShape.CrossCursor)
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def set_mode(self, mode: str) -> None:
        self._mode = mode
        self.update()

    # ── Input events ──────────────────────────────────────────────────────────

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.RightButton:
            self.cancelled.emit()
            return
        if event.button() == Qt.MouseButton.LeftButton:
            pos = event.position().toPoint()
            self._origin = pos
            self._current = QRect(pos, pos)
            self._cursor_pos = pos
            self.update()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        pos = event.position().toPoint()
        self._cursor_pos = pos
        if self._origin is not None:
            self._current = QRect(self._origin, pos).normalized()
        self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() != Qt.MouseButton.LeftButton or self._origin is None:
            return
        rect = QRect(self._origin, event.position().toPoint()).normalized()
        self._origin = None
        if rect.width() < 6 or rect.height() < 6:
            self._current = None
            self.update()
            return
        cropped = self._crop_physical(rect)
        global_rect = QRect(self.mapToGlobal(rect.topLeft()), rect.size())
        self.completed.emit(cropped, global_rect, self._mode)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        key = event.key()
        if key == Qt.Key.Key_Escape:
            self.cancelled.emit()
            return
        if key in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            # Capture the entire active monitor
            full = QRect(0, 0, self.width(), self.height())
            cropped = self._crop_physical(full)
            self.completed.emit(cropped, self.geometry(), self._mode)
            return
        # 1..6 quick mode switch directly inside the overlay
        if Qt.Key.Key_1 <= key <= Qt.Key.Key_6:
            idx = key - Qt.Key.Key_1
            if idx < len(MODE_ORDER):
                self.modeChanged.emit(MODE_ORDER[idx])

    def _crop_physical(self, logical_rect: QRect) -> QImage:
        sx = self._frozen.width() / max(1, self.width())
        sy = self._frozen.height() / max(1, self.height())
        phys = QRect(
            max(0, round(logical_rect.x() * sx)),
            max(0, round(logical_rect.y() * sy)),
            max(1, round(logical_rect.width() * sx)),
            max(1, round(logical_rect.height() * sy)),
        ).intersected(self._frozen.rect())
        return self._frozen.copy(phys).toImage()

    # ── Painting (zero CompositionMode_Clear) ─────────────────────────────────

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.drawPixmap(self.rect(), self._frozen)

        dim = QColor(0, 0, 0, 125)
        w, h = self.width(), self.height()

        if self._current and self._current.width() > 1 and self._current.height() > 1:
            r = self._current.intersected(self.rect())
            # Four dimming rectangles around the active selection
            p.fillRect(0, 0, w, r.top(), dim)
            p.fillRect(0, r.bottom() + 1, w, h - r.bottom() - 1, dim)
            p.fillRect(0, r.top(), r.left(), r.height(), dim)
            p.fillRect(r.right() + 1, r.top(), w - r.right() - 1, r.height(), dim)

            # Crisp selection border
            p.setPen(QPen(QColor(56, 189, 248), 2))
            p.drawRect(r)

            # Dimension pill
            sx = self._frozen.width() / max(1, w)
            sy = self._frozen.height() / max(1, h)
            pw, ph = round(r.width() * sx), round(r.height() * sy)
            self._draw_pill(
                p,
                f"{pw} × {ph} px",
                r.left(),
                r.top() - 30 if r.top() > 36 else r.bottom() + 8,
            )
        else:
            p.fillRect(self.rect(), dim)
            # Alignment crosshairs before drag begins
            if self._cursor_pos is not None:
                p.setPen(QPen(QColor(255, 255, 255, 70), 1, Qt.PenStyle.DashLine))
                p.drawLine(0, self._cursor_pos.y(), w, self._cursor_pos.y())
                p.drawLine(self._cursor_pos.x(), 0, self._cursor_pos.x(), h)

        # Magnifier loupe while positioning or dragging
        if self._cursor_pos is not None:
            self._draw_loupe(p, self._cursor_pos)

        # Top HUD pill with mode shortcuts
        mode_labels = "  ".join(
            f"[{i + 1}] {MODES[m]['short']}" if m == self._mode else f"{i + 1}:{MODES[m]['short']}"
            for i, m in enumerate(MODE_ORDER)
        )
        hud = f"Drag to capture  •  Enter: Full screen  •  Esc / Right-click: Cancel   |   {mode_labels}"
        self._draw_top_hud(p, hud)
        p.end()

    def _draw_top_hud(self, p: QPainter, text: str) -> None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont("Segoe UI", 9)
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(text) + 28
        th = 30
        x = max(12, (self.width() - tw) // 2)
        y = 14
        path = QPainterPath()
        path.addRoundedRect(float(x), float(y), float(tw), float(th), 8.0, 8.0)
        p.fillPath(path, QColor(18, 18, 22, 225))
        p.setPen(QPen(QColor(56, 189, 248, 140), 1))
        p.drawPath(path)
        p.setPen(QColor(240, 240, 245))
        p.drawText(QRect(x, y, tw, th), Qt.AlignmentFlag.AlignCenter, text)

    def _draw_pill(self, p: QPainter, text: str, x: int, y: int) -> None:
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = QFont("Segoe UI", 9)
        font.setWeight(QFont.Weight.DemiBold)
        p.setFont(font)
        fm = p.fontMetrics()
        tw = fm.horizontalAdvance(text) + 16
        th = 24
        x = max(8, min(x, self.width() - tw - 8))
        y = max(52, min(y, self.height() - th - 8))
        path = QPainterPath()
        path.addRoundedRect(float(x), float(y), float(tw), float(th), 6.0, 6.0)
        p.fillPath(path, QColor(18, 18, 22, 230))
        p.setPen(QColor(240, 240, 245))
        p.drawText(QRect(x, y, tw, th), Qt.AlignmentFlag.AlignCenter, text)

    def _draw_loupe(self, p: QPainter, pos: QPoint) -> None:
        size = 112
        zoom = 2.5
        offset = 22
        lx = pos.x() + offset
        ly = pos.y() + offset
        if lx + size > self.width() - 10:
            lx = pos.x() - size - offset
        if ly + size > self.height() - 10:
            ly = pos.y() - size - offset
        if ly < 52:
            ly = 52

        sx = self._frozen.width() / max(1, self.width())
        sy = self._frozen.height() / max(1, self.height())
        sample_w = max(8, round((size / zoom) * sx))
        sample_h = max(8, round((size / zoom) * sy))
        cx = round(pos.x() * sx)
        cy = round(pos.y() * sy)
        src_rect = QRect(cx - sample_w // 2, cy - sample_h // 2, sample_w, sample_h)
        patch = self._frozen.copy(src_rect.intersected(self._frozen.rect()))

        target = QRect(lx, ly, size, size)
        p.save()
        p.setRenderHint(QPainter.RenderHint.Antialiasing)
        clip = QPainterPath()
        clip.addRoundedRect(float(lx), float(ly), float(size), float(size), 10.0, 10.0)
        p.setClipPath(clip)
        p.fillRect(target, QColor(20, 20, 24))
        if not patch.isNull():
            p.drawPixmap(target, patch)
        # Center crosshair inside loupe
        mid_x, mid_y = lx + size // 2, ly + size // 2
        p.setPen(QPen(QColor(56, 189, 248, 210), 1))
        p.drawLine(lx, mid_y, lx + size, mid_y)
        p.drawLine(mid_x, ly, mid_x, ly + size)
        p.setClipping(False)
        p.setPen(QPen(QColor(220, 225, 235, 190), 1.5))
        p.drawPath(clip)
        p.restore()


class MultiScreenSelector(QObject):
    """Spawns a synced freeze-frame overlay on every connected monitor."""

    captured = pyqtSignal(QImage, QRect, str)
    closed = pyqtSignal()

    def __init__(self, initial_mode: str = "solve") -> None:
        super().__init__()
        self._overlays: list[_ScreenOverlay] = []
        self._mode = initial_mode
        self._done = False

    def start(self) -> None:
        screens = QGuiApplication.screens()
        if not screens:
            self.closed.emit()
            return

        # Freeze every monitor BEFORE showing any overlay window
        snapshots = [(s, _grab_screen_pixmap(s)) for s in screens]

        cursor_pos = QGuiApplication.primaryScreen().availableGeometry().center()
        from PyQt6.QtGui import QCursor
        cursor_pos = QCursor.pos()

        active_overlay: _ScreenOverlay | None = None
        for screen, pm in snapshots:
            ov = _ScreenOverlay(screen, pm, self._mode)
            ov.completed.connect(self._on_completed)
            ov.cancelled.connect(self._on_cancelled)
            ov.modeChanged.connect(self._on_mode_changed)
            self._overlays.append(ov)
            ov.show()
            if screen.geometry().contains(cursor_pos):
                active_overlay = ov

        target = active_overlay or self._overlays[0]
        target.activateWindow()
        target.raise_()
        target.setFocus()

    def _on_mode_changed(self, mode: str) -> None:
        self._mode = mode
        for ov in self._overlays:
            ov.set_mode(mode)

    def _teardown(self) -> None:
        for ov in self._overlays:
            ov.hide()
            ov.close()
            ov.deleteLater()
        self._overlays.clear()

    def _on_cancelled(self) -> None:
        if self._done:
            return
        self._done = True
        self._teardown()
        QTimer.singleShot(0, self.closed.emit)

    def _on_completed(self, image: QImage, global_rect: QRect, mode: str) -> None:
        if self._done:
            return
        self._done = True
        self._teardown()
        # Deferred emission so capture/network never run re-entrantly inside mouseRelease
        QTimer.singleShot(0, lambda: self._emit_done(image, global_rect, mode))

    def _emit_done(self, image: QImage, global_rect: QRect, mode: str) -> None:
        self.captured.emit(image, global_rect, mode)
        self.closed.emit()
