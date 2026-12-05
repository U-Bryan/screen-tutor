"""Per-user portable configuration with Windows DPAPI encryption."""

from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes as wintypes
import json
import os
import sys
from pathlib import Path
from typing import Any

APP_NAME = "ScreenTutor"
CONFIG_DIR = Path(os.environ.get("APPDATA") or Path.home()) / APP_NAME
CONFIG_PATH = CONFIG_DIR / "config.json"

DPAPI_PREFIX = "dpapi:"
CRYPTPROTECT_UI_FORBIDDEN = 0x01

DEFAULT_HOTKEYS = {
    "capture": "Ctrl+Shift+Space",
    "clipboard": "Ctrl+Shift+V",
    "toggle": "Ctrl+Shift+H",
}

DEFAULT_CONFIG: dict[str, Any] = {
    "provider": "gemini",
    "mode": "solve",
    "keys": {},
    "models": {},
    "custom_base_url": "http://localhost:11434/v1",
    "hotkeys": dict(DEFAULT_HOTKEYS),
    "window_size": [520, 460],
    "pinned": True,
    "max_image_dim": 1600,
    "target_language": "English",
}


# ── Windows DPAPI encryption (zero external dependencies) ─────────────────────

class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


if sys.platform == "win32":
    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p

    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptProtectData.restype = wintypes.BOOL

    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL


def _protect_secret(plaintext: str) -> str:
    if not plaintext:
        return ""
    if sys.platform != "win32":
        return plaintext
    raw = plaintext.encode("utf-8")
    buf = ctypes.create_string_buffer(raw, len(raw))
    blob_in = _DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DATA_BLOB()
    ok = _crypt32.CryptProtectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok:
        return plaintext
    try:
        encrypted = ctypes.string_at(blob_out.pbData, blob_out.cbData)
        return DPAPI_PREFIX + base64.b64encode(encrypted).decode("ascii")
    finally:
        _kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


def _unprotect_secret(stored: str) -> str:
    if not stored:
        return ""
    if not stored.startswith(DPAPI_PREFIX):
        return stored  # Legacy plaintext — re-encrypted on next save
    if sys.platform != "win32":
        return ""
    try:
        raw = base64.b64decode(stored[len(DPAPI_PREFIX):])
    except Exception:
        return ""
    buf = ctypes.create_string_buffer(raw, len(raw))
    blob_in = _DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char)))
    blob_out = _DATA_BLOB()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(blob_in),
        None,
        None,
        None,
        None,
        CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(blob_out),
    )
    if not ok:
        return ""
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData).decode("utf-8")
    finally:
        _kernel32.LocalFree(ctypes.cast(blob_out.pbData, ctypes.c_void_p))


# ── Config I/O ────────────────────────────────────────────────────────────────

def load_config() -> dict[str, Any]:
    cfg: dict[str, Any] = {
        **DEFAULT_CONFIG,
        "keys": {},
        "models": {},
        "hotkeys": dict(DEFAULT_HOTKEYS),
    }
    if not CONFIG_PATH.exists():
        return cfg

    try:
        raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        if not isinstance(raw, dict):
            return cfg
    except Exception:
        return cfg

    needs_migration = False
    for k, v in raw.items():
        if k == "keys" and isinstance(v, dict):
            decrypted: dict[str, str] = {}
            for prov, secret in v.items():
                if isinstance(secret, str) and secret.strip():
                    if sys.platform == "win32" and not secret.startswith(DPAPI_PREFIX):
                        needs_migration = True
                    val = _unprotect_secret(secret.strip())
                    if val:
                        decrypted[prov] = val
            cfg["keys"] = decrypted
        elif k == "hotkeys" and isinstance(v, dict):
            cfg["hotkeys"] = {**DEFAULT_HOTKEYS, **v}
        elif k == "models" and isinstance(v, dict):
            cfg["models"] = dict(v)
        else:
            cfg[k] = v

    if needs_migration:
        save_config(cfg)

    return cfg


def save_config(cfg: dict[str, Any]) -> None:
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    disk_cfg = dict(cfg)
    raw_keys = cfg.get("keys") or {}
    disk_cfg["keys"] = {
        prov: _protect_secret(secret.strip())
        for prov, secret in raw_keys.items()
        if isinstance(secret, str) and secret.strip()
    }
    tmp_path = CONFIG_PATH.with_suffix(".tmp")
    tmp_path.write_text(json.dumps(disk_cfg, indent=2), encoding="utf-8")
    os.replace(tmp_path, CONFIG_PATH)
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except OSError:
        pass


def get_saved_key(provider: str) -> str:
    return (load_config().get("keys") or {}).get(provider, "")


def get_saved_provider() -> str:
    return load_config().get("provider", "")


# ── Start with Windows (HKCU Run registry key) ───────────────────────────────

def _run_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    main_py = Path(__file__).resolve().parent / "main.py"
    return f'"{sys.executable}" "{main_py}"'


def is_autostart_enabled() -> bool:
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_READ,
        ) as key:
            val, _ = winreg.QueryValueEx(key, APP_NAME)
            return bool(val)
    except OSError:
        return False


def set_autostart(enabled: bool) -> bool:
    if sys.platform != "win32":
        return False
    import winreg
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0,
            winreg.KEY_SET_VALUE,
        ) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, _run_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False
