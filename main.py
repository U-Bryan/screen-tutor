"""Screen Tutor v2 — entry point, Win32 global hotkeys, tray, and orchestration."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wintypes
import sys
from collections.abc import Callable
from typing import Any

from PyQt6.QtCore import QAbstractNativeEventFilter, QRect
from PyQt6.QtGui import QAction, QImage
from PyQt6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox, QStyle, QSystemTrayIcon

from capture import CapturePayload, MultiScreenSelector, capture_clipboard_image, encode_qimage
from config import DEFAULT_HOTKEYS, load_config, save_config
from llm import (
    MODE_ORDER,
    MODES,
    PROVIDER_ORDER,
    PROVIDERS,
    VisionWorker,
    build_initial_messages,
    get_api_key,
    get_default_provider,
)
from ui import ApiKeyDialog, HistoryEntry, ResultWindow, SettingsDialog

MUTEX_NAME = r"Local\ScreenTutor_SingleInstance"
ERROR_ALREADY_EXISTS = 183
WM_HOTKEY = 0x0312
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

HOTKEY_IDS = {"capture": 1, "clipboard": 2, "toggle": 3}
MAX_HISTORY = 20

_SPECIAL_VKS: dict[str, int] = {
    "SPACE": 0x20,
    "TAB": 0x09,
    "ENTER": 0x0D,
    "RETURN": 0x0D,
    "PRINTSCREEN": 0x2C,
    "INSERT": 0x2D,
    "DELETE": 0x2E,
    **{f"F{i}": 0x6F + i for i in range(1, 13)},
}

if sys.platform == "win32":
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.RegisterHotKey.restype = wintypes.BOOL
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.UnregisterHotKey.restype = wintypes.BOOL
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE


def parse_hotkey(spec: str) -> tuple[int, int] | None:
    """Convert 'Ctrl+Shift+Space' to Win32 (modifiers, vk)."""
    mods = MOD_NOREPEAT
    vk: int | None = None
    for raw in spec.split("+"):
        tok = raw.strip().upper()
        if not tok:
            continue
        if tok in ("CTRL", "CONTROL"):
            mods |= MOD_CONTROL
        elif tok == "SHIFT":
            mods |= MOD_SHIFT
        elif tok == "ALT":
            mods |= MOD_ALT
        elif tok in ("WIN", "SUPER", "META"):
            mods |= MOD_WIN
        elif tok in _SPECIAL_VKS:
            vk = _SPECIAL_VKS[tok]
        elif len(tok) == 1 and ("A" <= tok <= "Z" or "0" <= tok <= "9"):
            vk = ord(tok)
        else:
            return None
    if vk is None:
        return None
    return mods, vk


class WinHotkeyFilter(QAbstractNativeEventFilter):
    """Handles WM_HOTKEY directly on the Qt GUI thread — zero hook threads."""

    def __init__(self, handlers: dict[int, Callable[[], None]]) -> None:
        super().__init__()
        self._handlers = handlers

    def nativeEventFilter(self, eventType, message):
        if eventType == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY:
                cb = self._handlers.get(int(msg.wParam))
                if cb is not None:
                    cb()
                    return True, 0
        return False, 0


class ScreenTutor:
    def __init__(self, app: QApplication) -> None:
        self.app = app
        self.cfg = load_config()
        self.provider = get_default_provider(self.cfg)
        self.mode = self.cfg.get("mode", "solve")

        self.selector: MultiScreenSelector | None = None
        self.worker: VisionWorker | None = None
        self._stale_workers: set[VisionWorker] = set()
        self._request_id = 0

        self.history: list[HistoryEntry] = []
        self.history_idx = -1
        self._pending_followup_q: str | None = None

        w, h = self.cfg.get("window_size", [520, 460])
        self.result_window = ResultWindow(
            width=int(w),
            height=int(h),
            pinned=bool(self.cfg.get("pinned", True)),
        )
        self.result_window.reaskRequested.connect(self.on_reask)
        self.result_window.followUpRequested.connect(self.on_followup)
        self.result_window.stopRequested.connect(self.stop_active_worker)
        self.result_window.historyStepRequested.connect(self.step_history)
        self.result_window.settingsRequested.connect(self.open_settings)
        self.result_window.sizeChanged.connect(self._on_window_resized)

        self.hotkey_filter = WinHotkeyFilter(
            {
                HOTKEY_IDS["capture"]: self.begin_capture,
                HOTKEY_IDS["clipboard"]: self.capture_from_clipboard,
                HOTKEY_IDS["toggle"]: self.toggle_last_window,
            }
        )
        self.tray: QSystemTrayIcon | None = None
        self._registered_ids: list[int] = []

    def start(self) -> None:
        self._setup_tray()
        self.app.installNativeEventFilter(self.hotkey_filter)
        failed = self._register_hotkeys()
        hk = self.cfg.get("hotkeys") or DEFAULT_HOTKEYS
        if failed:
            self._notify(
                "Screen Tutor — Hotkey Conflict",
                f"Could not register: {', '.join(failed)}. Change them in Settings.",
                warning=True,
            )
        else:
            self._notify(
                "Screen Tutor Ready",
                f"Capture: {hk['capture']}  •  Clipboard: {hk['clipboard']}  •  Toggle: {hk['toggle']}",
            )

    # ── System tray ───────────────────────────────────────────────────────────

    def _setup_tray(self) -> None:
        icon = self.app.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon)
        self.tray = QSystemTrayIcon(icon, self.app)
        self.tray.setToolTip("Screen Tutor")
        self.tray.activated.connect(self._on_tray_activated)
        self._rebuild_tray_menu()
        self.tray.show()

    def _rebuild_tray_menu(self) -> None:
        if self.tray is None:
            return
        hk = self.cfg.get("hotkeys") or DEFAULT_HOTKEYS
        menu = QMenu()

        act_cap = QAction(f"Capture Region ({hk['capture']})", menu)
        act_cap.triggered.connect(self.begin_capture)
        menu.addAction(act_cap)

        act_cb = QAction(f"Ask from Clipboard ({hk['clipboard']})", menu)
        act_cb.triggered.connect(self.capture_from_clipboard)
        menu.addAction(act_cb)

        act_last = QAction(f"Show Last Result ({hk['toggle']})", menu)
        act_last.triggered.connect(self.toggle_last_window)
        menu.addAction(act_last)

        menu.addSeparator()

        # Quick mode submenu
        mode_menu = menu.addMenu("Default Mode")
        for mid in MODE_ORDER:
            act = QAction(MODES[mid]["name"], mode_menu)
            act.setCheckable(True)
            act.setChecked(mid == self.mode)
            act.triggered.connect(lambda _=False, m=mid: self._set_mode(m))
            mode_menu.addAction(act)

        # Quick provider submenu
        prov_menu = menu.addMenu("Default Provider")
        for pid in PROVIDER_ORDER:
            act = QAction(PROVIDERS[pid]["label"], prov_menu)
            act.setCheckable(True)
            act.setChecked(pid == self.provider)
            act.triggered.connect(lambda _=False, p=pid: self._set_provider(p))
            prov_menu.addAction(act)

        menu.addSeparator()

        act_set = QAction("Settings…", menu)
        act_set.triggered.connect(self.open_settings)
        menu.addAction(act_set)

        act_quit = QAction("Quit", menu)
        act_quit.triggered.connect(self.quit)
        menu.addAction(act_quit)

        self.tray.setContextMenu(menu)

    def _on_tray_activated(self, reason: QSystemTrayIcon.ActivationReason) -> None:
        if reason == QSystemTrayIcon.ActivationReason.DoubleClick:
            self.begin_capture()

    def _set_mode(self, mode: str) -> None:
        self.mode = mode
        self.cfg["mode"] = mode
        save_config(self.cfg)
        self._rebuild_tray_menu()

    def _set_provider(self, provider: str) -> None:
        self.provider = provider
        self.cfg["provider"] = provider
        save_config(self.cfg)
        self._rebuild_tray_menu()

    def _notify(self, title: str, text: str, warning: bool = False) -> None:
        if self.tray is None:
            return
        icon = (
            QSystemTrayIcon.MessageIcon.Warning
            if warning
            else QSystemTrayIcon.MessageIcon.Information
        )
        self.tray.showMessage(title, text, icon, 3500)

    # ── Hotkey registration ───────────────────────────────────────────────────

    def _register_hotkeys(self) -> list[str]:
        self._unregister_hotkeys()
        if sys.platform != "win32":
            return []
        failed: list[str] = []
        hk = self.cfg.get("hotkeys") or DEFAULT_HOTKEYS
        for name, hid in HOTKEY_IDS.items():
            spec = hk.get(name, DEFAULT_HOTKEYS[name])
            parsed = parse_hotkey(spec)
            if parsed is None:
                failed.append(f"{name} ({spec})")
                continue
            mods, vk = parsed
            if user32.RegisterHotKey(None, hid, mods, vk):
                self._registered_ids.append(hid)
            else:
                failed.append(f"{name} ({spec})")
        return failed

    def _unregister_hotkeys(self) -> None:
        if sys.platform != "win32":
            return
        for hid in self._registered_ids:
            user32.UnregisterHotKey(None, hid)
        self._registered_ids.clear()

    # ── Capture workflows ─────────────────────────────────────────────────────

    def begin_capture(self) -> None:
        if self.selector is not None:
            return
        # Hide existing result window so it never obscures what you are capturing
        if self.result_window.isVisible():
            self.result_window.hide()

        self.selector = MultiScreenSelector(initial_mode=self.mode)
        self.selector.captured.connect(self._on_region_captured)
        self.selector.closed.connect(self._on_selector_closed)
        self.selector.start()

    def _on_selector_closed(self) -> None:
        self.selector = None

    def _on_region_captured(self, image: QImage, global_rect: QRect, mode: str) -> None:
        try:
            payload = encode_qimage(
                image,
                max_dim=int(self.cfg.get("max_image_dim", 1600)),
                anchor_rect=global_rect,
                mode=mode,
            )
        except Exception as exc:
            self._show_standalone_error(f"Capture failed: {exc}")
            return
        self._start_new_entry(payload)

    def capture_from_clipboard(self) -> None:
        try:
            payload = capture_clipboard_image(
                max_dim=int(self.cfg.get("max_image_dim", 1600)),
                mode=self.mode,
            )
        except Exception as exc:
            self._show_standalone_error(f"Clipboard error: {exc}")
            return
        if payload is None:
            self._notify("Clipboard Empty", "No image found in your clipboard.", warning=True)
            return
        self._start_new_entry(payload)

    def toggle_last_window(self) -> None:
        if self.result_window.isVisible():
            self.result_window.hide()
            return
        if not self.history:
            self.begin_capture()
            return
        self.result_window.show()
        self.result_window.activateWindow()
        self.result_window.raise_()

    # ── History & LLM execution ───────────────────────────────────────────────

    def _start_new_entry(self, payload: CapturePayload) -> None:
        entry = HistoryEntry(
            data_uri=payload.data_uri,
            thumbnail=payload.thumbnail,
            width=payload.width,
            height=payload.height,
            byte_size=payload.byte_size,
            anchor_rect=payload.anchor_rect,
            provider=self.provider,
            mode=payload.mode,
        )
        self.history.append(entry)
        if len(self.history) > MAX_HISTORY:
            self.history.pop(0)
        self.history_idx = len(self.history) - 1

        self.result_window.load_entry(entry, self.history_idx, len(self.history))
        self.result_window.position_near(payload.anchor_rect)
        self.result_window.show()
        self.result_window.activateWindow()
        self.result_window.raise_()

        self._run_fresh_query(entry)

    def _run_fresh_query(self, entry: HistoryEntry) -> None:
        entry.messages = build_initial_messages(
            image_data_uri=entry.data_uri,
            mode=entry.mode,
            target_language=self.cfg.get("target_language", "English"),
        )
        entry.turns = []
        entry.last_error = ""
        self._pending_followup_q = None
        self._dispatch_worker(entry)

    def on_reask(self, provider: str, mode: str) -> None:
        if self.history_idx < 0:
            return
        entry = self.history[self.history_idx]
        entry.provider = provider
        entry.mode = mode
        # Persist as the new default so the next capture uses it too
        self.provider = provider
        self.mode = mode
        self.cfg["provider"] = provider
        self.cfg["mode"] = mode
        save_config(self.cfg)
        self._run_fresh_query(entry)

    def on_followup(self, text: str) -> None:
        if self.history_idx < 0:
            return
        entry = self.history[self.history_idx]
        entry.messages.append({"role": "user", "content": text})
        entry.last_error = ""
        self._pending_followup_q = text
        self._dispatch_worker(entry)

    def step_history(self, delta: int) -> None:
        new_idx = self.history_idx + delta
        if 0 <= new_idx < len(self.history):
            self.stop_active_worker()
            self.history_idx = new_idx
            self.result_window.load_entry(
                self.history[self.history_idx],
                self.history_idx,
                len(self.history),
            )

    def _retire_worker(self) -> None:
        if self.worker is None:
            return
        old = self.worker
        self.worker = None
        old.cancel()
        try:
            old.chunk.disconnect()
            old.finished_ok.disconnect()
            old.failed.disconnect()
        except TypeError:
            pass
        if old.isRunning():
            # Keep reference alive until OS thread exits cleanly (prevents QThread crash)
            self._stale_workers.add(old)
            old.finished.connect(lambda w=old: self._stale_workers.discard(w))

    def stop_active_worker(self) -> None:
        if self.worker is None:
            return
        self._request_id += 1
        self._retire_worker()
        self.result_window.finish_stream("", "Stopped")

    def _dispatch_worker(self, entry: HistoryEntry) -> None:
        self._retire_worker()
        self._request_id += 1
        req_id = self._request_id

        self.result_window.begin_stream(
            f"Streaming via {PROVIDERS[entry.provider]['label']}…"
        )
        worker = VisionWorker(req_id, entry.provider, list(entry.messages), dict(self.cfg))
        worker.chunk.connect(self._on_chunk)
        worker.finished_ok.connect(self._on_finished)
        worker.failed.connect(self._on_failed)
        self.worker = worker
        worker.start()

    def _on_chunk(self, req_id: int, delta: str) -> None:
        if req_id != self._request_id:
            return
        self.result_window.append_chunk(delta)

    def _on_finished(self, req_id: int, full_text: str, elapsed: float, model: str) -> None:
        if req_id != self._request_id or self.history_idx < 0:
            return
        entry = self.history[self.history_idx]
        entry.messages.append({"role": "assistant", "content": full_text})
        entry.turns.append((self._pending_followup_q or "", full_text))
        self._pending_followup_q = None
        entry.last_meta = f"{model}  •  {elapsed:.1f}s"
        self.result_window.finish_stream(full_text, entry.last_meta)

    def _on_failed(self, req_id: int, error_msg: str) -> None:
        if req_id != self._request_id or self.history_idx < 0:
            return
        entry = self.history[self.history_idx]
        # Roll back failed follow-up user turn so Retry stays clean
        if self._pending_followup_q and entry.messages and entry.messages[-1]["role"] == "user":
            entry.messages.pop()
            self._pending_followup_q = None
        entry.last_error = error_msg
        self.result_window.show_error(error_msg)

    def _show_standalone_error(self, msg: str) -> None:
        self.result_window.show_error(msg)
        self.result_window.show()
        self.result_window.activateWindow()

    def _on_window_resized(self, w: int, h: int) -> None:
        self.cfg["window_size"] = [w, h]

    # ── Settings & shutdown ───────────────────────────────────────────────────

    def open_settings(self) -> None:
        dlg = SettingsDialog(self.cfg)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            dlg.apply_to(self.cfg)
            save_config(self.cfg)
            self.provider = get_default_provider(self.cfg)
            self.mode = self.cfg.get("mode", "solve")
            failed = self._register_hotkeys()
            self._rebuild_tray_menu()
            if failed:
                self._notify(
                    "Hotkey Conflict",
                    f"Could not register: {', '.join(failed)}",
                    warning=True,
                )

    def quit(self) -> None:
        self._retire_worker()
        self._unregister_hotkeys()
        save_config(self.cfg)
        if self.tray:
            self.tray.hide()
        self.app.quit()


# ── Single-instance guard & bootstrap ─────────────────────────────────────────

def acquire_single_instance():
    if sys.platform != "win32":
        return True
    handle = kernel32.CreateMutexW(None, True, MUTEX_NAME)
    if not handle or ctypes.GetLastError() == ERROR_ALREADY_EXISTS:
        return None
    return handle


def _has_usable_provider(cfg: dict[str, Any]) -> bool:
    prov = get_default_provider(cfg)
    try:
        get_api_key(prov, cfg)
        return True
    except RuntimeError:
        return False


def main() -> None:
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Screen Tutor")

    mutex = acquire_single_instance()
    if not mutex:
        QMessageBox.warning(
            None,
            "Screen Tutor",
            "Screen Tutor is already running in your system tray.",
        )
        sys.exit(0)

    cfg = load_config()
    if not _has_usable_provider(cfg):
        dlg = ApiKeyDialog(cfg)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            sys.exit(0)
        prov, key = dlg.values()
        cfg["provider"] = prov
        if key:
            cfg.setdefault("keys", {})[prov] = key
        save_config(cfg)

    tutor = ScreenTutor(app)
    tutor.start()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
