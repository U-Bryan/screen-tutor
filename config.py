"""Per-user saved settings (API keys, provider) stored in the Windows profile,
NOT next to the executable, so the app folder stays portable and shareable."""

import json
import os

CONFIG_DIR = os.path.join(os.getenv("APPDATA", os.path.expanduser("~")), "ScreenTutor")
CONFIG_PATH = os.path.join(CONFIG_DIR, "config.json")

DEFAULT_CONFIG = {"provider": "mistral", "keys": {}}


def load_config() -> dict:
    try:
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            cfg = json.load(f)
        cfg.setdefault("provider", "mistral")
        cfg.setdefault("keys", {})
        return cfg
    except (OSError, json.JSONDecodeError):
        return dict(DEFAULT_CONFIG)


def save_config(cfg: dict):
    os.makedirs(CONFIG_DIR, exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2)
    # Best effort: make the file readable by the owner only.
    try:
        os.chmod(CONFIG_PATH, 0o600)
    except OSError:
        pass


def get_saved_key(provider: str):
    return load_config()["keys"].get(provider)


def get_saved_provider() -> str:
    return load_config().get("provider", "mistral")
