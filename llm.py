"""Vision LLM access with a provider switch, run off the UI thread."""

import os

from dotenv import load_dotenv
from openai import OpenAI
from PyQt6.QtCore import QThread, pyqtSignal

from config import get_saved_key, get_saved_provider

# Optional fallback only; the saved per-user config takes precedence.
load_dotenv(override=True)

PROMPT = "Answer the question in this image. Give the answer first, then a concise explanation."

PROVIDERS = {
    "mistral": {
        "label": "Mistral (pixtral-large-latest)",
        "base_url": "https://api.mistral.ai/v1",
        "model": "pixtral-large-latest",
        "key_env": "MISTRAL_API_KEY",
    },
    "openai": {
        "label": "OpenAI (gpt-4o-mini)",
        "model": "gpt-4o-mini",
        "key_env": "OPENAI_API_KEY",
        # None -> use the SDK default base_url.
        "base_url": None,
    },
    "gemini": {
        "label": "Google Gemini (gemini-2.0-flash)",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "model": "gemini-2.0-flash",
        "key_env": "GEMINI_API_KEY",
    },
}

DEFAULT_PROVIDER = get_saved_provider()
if os.getenv("DEFAULT_PROVIDER"):
    DEFAULT_PROVIDER = os.getenv("DEFAULT_PROVIDER").strip().lower()
if DEFAULT_PROVIDER not in PROVIDERS:
    DEFAULT_PROVIDER = "mistral"


def get_api_key(provider: str) -> str:
    # 1) per-user saved config, 2) environment / .env fallback
    key = get_saved_key(provider) or os.getenv(PROVIDERS[provider]["key_env"])
    if provider == "gemini" and not key:
        key = os.getenv("GOOGLE_API_KEY")
    if not key:
        raise RuntimeError(
            f"Missing API key for '{provider}'. Enter it in the app's startup dialog "
            f"(or set {PROVIDERS[provider]['key_env']} in a .env file)."
        )
    return key


def ask_vision(provider: str, image_b64_png: str) -> str:
    """Send a base64 PNG screenshot to the provider's vision model. Blocks; call from a worker thread."""
    if provider not in PROVIDERS:
        raise RuntimeError(f"Unknown provider '{provider}'. Choose one of: {', '.join(PROVIDERS)}")

    cfg = PROVIDERS[provider]
    client = OpenAI(api_key=get_api_key(provider), base_url=cfg["base_url"])

    response = client.chat.completions.create(
        model=cfg["model"],
        messages=[
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": PROMPT},
                    {
                        "type": "image_url",
                        "image_url": {"url": f"data:image/png;base64,{image_b64_png}"},
                    },
                ],
            }
        ],
    )
    return response.choices[0].message.content or "(empty response)"


class VisionWorker(QThread):
    """Runs ask_vision on a background thread so the UI stays responsive."""

    finished = pyqtSignal(str)
    error = pyqtSignal(str)

    def __init__(self, provider: str, image_b64_png: str, parent=None):
        super().__init__(parent)
        self._provider = provider
        self._image = image_b64_png

    def run(self):
        try:
            self.finished.emit(ask_vision(self._provider, self._image))
        except Exception as exc:  # surfaced to the user in the result window
            self.error.emit(f"{type(exc).__name__}: {exc}")
