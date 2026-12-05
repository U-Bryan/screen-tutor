"""Screen Tutor - global hotkey screen capture + vision model Q&A.

Hotkey: Ctrl+Shift+Space  ->  drag a region  ->  answer appears in a draggable window.
The hotkey uses the Win32 RegisterHotKey API (no third-party hook thread).
"""

import ctypes
import sys
import traceback
from ctypes import wintypes

from PyQt6.QtCore import QAbstractNativeEventFilter, QRect
from PyQt6.QtGui import QAction
from PyQt6.QtWidgets import QApplication, QMenu, QStyle, QSystemTrayIcon

from capture import RegionSelector, capture_region_base64_png
from config import load_config, save_config
from llm import DEFAULT_PROVIDER, PROVIDERS, VisionWorker, get_api_key
from ui import ApiKeyDialog, ResultWindow, SettingsDialog

HOTKEY_TEXT = "Ctrl+Shift+Space"
MUTEX_NAME = "Local\\ScreenTutor_SingleInstance"
ERROR_ALREADY_EXISTS = 183
WM_HOTKEY = 0x0312
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
VK_SPACE = 0x20
HOTKEY_ID = 1


class WinHotkeyFilter(QAbstractNativeEventFilter):
    """Catches WM_HOTKEY posted to the GUI thread by RegisterHotKey."""

    def __init__(self, on_hotkey):
        super().__init__()
        self._on_hotkey = on_hotkey

    def nativeEventFilter(self, eventType, message):
        if eventType == b"windows_generic_MSG":
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_ID:
                self._on_hotkey()
                return True, 0
        return False, 0


class ScreenTutor:
    def __init__(self, app: QApplication):
        self.app = app
        self.provider = DEFAULT_PROVIDER
        self.selector: RegionSelector | None = None
        self.worker: VisionWorker | None = None
        self.result_window: ResultWindow | None = None
        self.filter = WinHotkeyFilter(self.on_hotkey)

    def start(self):
        self._setup_tray()
        user32 = ctypes.windll.user32
        ok = user32.RegisterHotKey(None, HOTKEY_ID, MOD_CONTROL | MOD_SHIFT | MOD_NOREPEAT, VK_SPACE)
        if not ok:
            err = ctypes.GetLastError()
            msg = f"Could not register {HOTKEY_TEXT} (error {err}) - another instance may be running."
            print(msg, flush=True)
            self.tray.showMessage("Screen Tutor", msg, QSystemTrayIcon.MessageIcon.Warning, 8000)
        self.app.installNativeEventFilter(self.filter)
        print(f"Screen Tutor running. Press {HOTKEY_TEXT} to capture a region.", flush=True)
        self.tray.showMessage(
            "Screen Tutor",
            f"Running in the tray. Press {HOTKEY_TEXT} to capture a region.",
            QSystemTrayIcon.MessageIcon.Information,
            5000,
        )

    def _setup_tray(self):
        self.tray = QSystemTrayIcon(
            QApplication.style().standardIcon(QStyle.StandardPixmap.SP_ComputerIcon), self.app
        )
        menu = QMenu()
        capture_action = QAction(f"Capture region ({HOTKEY_TEXT})", menu)
        capture_action.triggered.connect(self.begin_capture)
        settings_action = QAction("API keys / provider...", menu)
        settings_action.triggered.connect(self.open_settings)
        quit_action = QAction("Quit", menu)
        quit_action.triggered.connect(self._quit)
        menu.addAction(capture_action)
        menu.addAction(settings_action)
        menu.addAction(quit_action)
        self.tray.setContextMenu(menu)
        self.tray.setToolTip("Screen Tutor")
        self.tray.show()

    def _quit(self):
        ctypes.windll.user32.UnregisterHotKey(None, HOTKEY_ID)
        self.app.quit()

    def open_settings(self):
        cfg = load_config()
        dlg = SettingsDialog(cfg)
        if dlg.exec() == SettingsDialog.DialogCode.Accepted:
            save_config(dlg.apply_to(cfg))
            self.provider = cfg.get("provider", self.provider)
            self.tray.showMessage(
                "Screen Tutor", "Settings saved.", QSystemTrayIcon.MessageIcon.Information, 3000
            )

    def on_hotkey(self):
        # Runs on the GUI thread via the native event filter.
        try:
            print("hotkey fired", flush=True)
            self.begin_capture()
        except Exception:
            traceback.print_exc()

    def begin_capture(self):
        # Ignore if a live selection overlay is already up.
        if self.selector is not None and self.selector.isVisible():
            return
        self.selector = RegionSelector()
        self.selector.regionSelected.connect(self.on_region_selected)
        self.selector.destroyed.connect(self._on_selector_destroyed)
        self.selector.show()
        self.selector.activateWindow()
        self.selector.raise_()
        print("overlay shown", flush=True)

    def _on_selector_destroyed(self):
        self.selector = None

    def on_region_selected(self, rect: QRect):
        self.selector = None
        try:
            image_b64 = capture_region_base64_png(rect)
        except Exception as exc:
            traceback.print_exc()
            self.show_error(f"Capture failed - {type(exc).__name__}: {exc}")
            return
        self.ask(image_b64, self.provider)

    def ask(self, image_b64: str, provider: str):
        self.provider = provider
        if self.worker is not None and self.worker.isRunning():
            self.worker.quit()
            self.worker.wait(3000)
        self.show_result_window(image_b64, provider)
        self.result_window.show_loading()

        self.worker = VisionWorker(provider, image_b64)
        self.worker.finished.connect(self.on_answer)
        self.worker.error.connect(self.on_error)
        self.worker.start()

    def show_result_window(self, image_b64: str, provider: str):
        if self.result_window is not None:
            self.result_window.close()
        self.result_window = ResultWindow(image_b64, provider)
        self.result_window.reaskRequested.connect(
            lambda p: self.ask(self.result_window._image, p)
        )
        self.result_window.show()

    def on_answer(self, text: str):
        if self.result_window is not None:
            self.result_window.show_result(text)

    def on_error(self, message: str):
        print(f"API error: {message}", flush=True)
        self.show_error(message)

    def show_error(self, message: str):
        if self.result_window is None:
            self.result_window = ResultWindow("", self.provider)
            self.result_window.show()
        self.result_window.show_error(message)


def acquire_single_instance():
    """Return the mutex handle, or None if another instance already holds it."""
    kernel32 = ctypes.windll.kernel32
    handle = kernel32.CreateMutexW(None, True, MUTEX_NAME)
    if kernel32.GetLastError() == ERROR_ALREADY_EXISTS:
        return None
    return handle


def main():
    app = QApplication(sys.argv)
    # Keep running even when the overlay closes with no other window visible.
    app.setQuitOnLastWindowClosed(False)

    mutex = acquire_single_instance()
    if mutex is None:
        from PyQt6.QtWidgets import QMessageBox
        QMessageBox.warning(
            None,
            "Screen Tutor",
            "Screen Tutor is already running.\n"
            "Use the system-tray icon (or press Ctrl+Shift+Space) instead of launching it again.",
        )
        sys.exit(0)

    tutor = ScreenTutor(app)

    # Ask for the API key only if we don't already have one saved for the provider.
    cfg = load_config()
    provider = cfg.get("provider", DEFAULT_PROVIDER)
    if provider not in PROVIDERS:
        provider = "mistral"
    try:
        get_api_key(provider)
    except RuntimeError:
        dlg = ApiKeyDialog(provider, cfg.get("keys", {}))
        if dlg.exec() == ApiKeyDialog.DialogCode.Accepted:
            new_provider, key = dlg.values()
            if key:
                cfg["provider"] = new_provider
                cfg.setdefault("keys", {})[new_provider] = key
                save_config(cfg)
                tutor.provider = new_provider
        else:
            print("No API key provided; running anyway - you will be asked again next start.", flush=True)

    tutor.start()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
