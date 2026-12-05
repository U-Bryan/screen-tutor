"""Vision LLM providers, engineered task modes, and cancellable streaming worker."""

from __future__ import annotations

import os
import threading
import time
from typing import Any

from dotenv import load_dotenv
from openai import APIConnectionError, APITimeoutError, OpenAI, RateLimitError
from PyQt6.QtCore import QThread, pyqtSignal

from config import load_config

load_dotenv(override=True)

SYSTEM_PROMPT = (
    "You are Screen Tutor, a fast, ultra-clear visual assistant. "
    "Use clean Markdown with fenced code blocks when showing code, and be direct with zero filler."
)

MODES: dict[str, dict[str, str]] = {
    "solve": {
        "name": "Solve / Answer",
        "short": "Solve",
        "prompt": (
            "Answer the question or problem shown in this image. "
            "Lead with the final answer in bold first, then give a concise step-by-step explanation."
        ),
    },
    "explain": {
        "name": "Explain Simply",
        "short": "Explain",
        "prompt": (
            "Explain what is shown in this image clearly and intuitively. "
            "Break down diagrams, charts, or dense concepts into plain language with key takeaways."
        ),
    },
    "ocr": {
        "name": "Extract Text / OCR",
        "short": "OCR",
        "prompt": (
            "Transcribe all visible text, equations, code, or tables from this image accurately. "
            "Preserve structure using Markdown (code blocks for code, Markdown tables for tables). "
            "Output only the extracted content."
        ),
    },
    "debug": {
        "name": "Debug / Fix Code",
        "short": "Code",
        "prompt": (
            "Analyze the code or error message in this image. "
            "State the exact root cause first, then provide the minimal corrected code snippet."
        ),
    },
    "translate": {
        "name": "Translate",
        "short": "Translate",
        "prompt": (
            "Translate all visible text in this image naturally into {language}. "
            "Preserve formatting and briefly note any idioms or domain terms if helpful."
        ),
    },
    "summarize": {
        "name": "Summarize",
        "short": "Summary",
        "prompt": (
            "Summarize the content of this image into a tight 1-sentence takeaway followed by "
            "3 to 5 concrete bullet points."
        ),
    },
}

MODE_ORDER = ["solve", "explain", "ocr", "debug", "translate", "summarize"]

PROVIDERS: dict[str, dict[str, Any]] = {
    "gemini": {
        "label": "Google Gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "model": "gemini-2.5-flash",
        "env_vars": ["GEMINI_API_KEY", "GOOGLE_API_KEY"],
        "requires_key": True,
    },
    "openai": {
        "label": "OpenAI",
        "base_url": None,
        "model": "gpt-4o-mini",
        "env_vars": ["OPENAI_API_KEY"],
        "requires_key": True,
    },
    "mistral": {
        "label": "Mistral Pixtral",
        "base_url": "https://api.mistral.ai/v1",
        # pixtral-large-latest was retired by Mistral (400 Invalid model); use pixtral-12b-latest
        "model": "pixtral-12b-latest",
        "env_vars": ["MISTRAL_API_KEY"],
        "requires_key": True,
    },
    "ollama": {
        "label": "Ollama (Local)",
        "base_url": "http://localhost:11434/v1",
        "model": "qwen2.5vl",
        "env_vars": [],
        "requires_key": False,
    },
    "custom": {
        "label": "Custom OpenAI-Compatible",
        "base_url": "",
        "model": "gpt-4o-mini",
        "env_vars": ["CUSTOM_API_KEY"],
        "requires_key": False,
    },
}

PROVIDER_ORDER = ["gemini", "openai", "mistral", "ollama", "custom"]


def get_default_provider(cfg: dict[str, Any] | None = None) -> str:
    cfg = cfg or load_config()
    saved = cfg.get("provider", "")
    if saved in PROVIDERS:
        return saved
    env_p = os.environ.get("DEFAULT_PROVIDER", "").strip().lower()
    if env_p in PROVIDERS:
        return env_p
    return "gemini"


def get_model_name(provider: str, cfg: dict[str, Any] | None = None) -> str:
    cfg = cfg or load_config()
    override = (cfg.get("models") or {}).get(provider, "").strip()
    return override or PROVIDERS[provider]["model"]


def get_base_url(provider: str, cfg: dict[str, Any] | None = None) -> str | None:
    cfg = cfg or load_config()
    if provider == "custom":
        url = (cfg.get("custom_base_url") or "").strip()
        return url or None
    if provider == "ollama":
        url = (cfg.get("ollama_base_url") or PROVIDERS["ollama"]["base_url"]).strip()
        return url
    return PROVIDERS[provider]["base_url"]


def get_api_key(provider: str, cfg: dict[str, Any] | None = None) -> str:
    cfg = cfg or load_config()
    spec = PROVIDERS[provider]
    saved = (cfg.get("keys") or {}).get(provider, "").strip()
    if saved:
        return saved
    for env_name in spec["env_vars"]:
        val = os.environ.get(env_name, "").strip()
        if val:
            return val
    if not spec["requires_key"]:
        return "local-no-key"
    env_hint = " / ".join(spec["env_vars"])
    raise RuntimeError(
        f"Missing API key for {spec['label']}. "
        f"Set it via Tray → Settings (or {env_hint})."
    )


def build_initial_messages(
    image_data_uri: str,
    mode: str,
    target_language: str = "English",
    custom_prompt: str = "",
) -> list[dict[str, Any]]:
    mode_spec = MODES.get(mode, MODES["solve"])
    prompt_text = custom_prompt.strip() or mode_spec["prompt"].format(language=target_language)
    return [
        {"role": "system", "content": SYSTEM_PROMPT},
        {
            "role": "user",
            "content": [
                {"type": "text", "text": prompt_text},
                {"type": "image_url", "image_url": {"url": image_data_uri}},
            ],
        },
    ]


class VisionWorker(QThread):
    """Streams multimodal chat completions off the GUI thread with instant cancel."""

    chunk = pyqtSignal(int, str)          # request_id, text_delta
    finished_ok = pyqtSignal(int, str, float, str)  # request_id, full_text, elapsed_s, model
    failed = pyqtSignal(int, str)         # request_id, error_message

    def __init__(
        self,
        request_id: int,
        provider: str,
        messages: list[dict[str, Any]],
        cfg: dict[str, Any],
    ) -> None:
        super().__init__()
        self.request_id = request_id
        self.provider = provider
        self.messages = messages
        self.cfg = cfg
        self._cancel_event = threading.Event()

    def cancel(self) -> None:
        self._cancel_event.set()

    def run(self) -> None:
        t0 = time.perf_counter()
        try:
            api_key = get_api_key(self.provider, self.cfg)
            base_url = get_base_url(self.provider, self.cfg)
            model = get_model_name(self.provider, self.cfg)
            if self.provider == "custom" and not base_url:
                raise RuntimeError(
                    "Custom provider needs a Base URL (e.g., https://openrouter.ai/api/v1). "
                    "Set it in Settings."
                )

            client = OpenAI(api_key=api_key, base_url=base_url, timeout=45.0, max_retries=0)
            full_text = self._stream_with_retry(client, model)
            if self._cancel_event.is_set():
                return
            elapsed = time.perf_counter() - t0
            self.finished_ok.emit(self.request_id, full_text, elapsed, model)
        except Exception as exc:
            if not self._cancel_event.is_set():
                self.failed.emit(self.request_id, str(exc))

    def _stream_with_retry(self, client: OpenAI, model: str) -> str:
        last_exc: Exception | None = None
        for attempt in range(2):
            if self._cancel_event.is_set():
                return ""
            chunks: list[str] = []
            try:
                stream = client.chat.completions.create(
                    model=model,
                    messages=self.messages,
                    stream=True,
                )
                try:
                    for event in stream:
                        if self._cancel_event.is_set():
                            return ""
                        if not event.choices:
                            continue
                        delta = event.choices[0].delta
                        text = getattr(delta, "content", None)
                        if text:
                            chunks.append(text)
                            self.chunk.emit(self.request_id, text)
                finally:
                    stream.close()
                return "".join(chunks)
            except (APITimeoutError, APIConnectionError, RateLimitError) as exc:
                last_exc = exc
                if attempt == 0 and not chunks and not self._cancel_event.is_set():
                    time.sleep(0.8)
                    continue
                raise
        if last_exc:
            raise last_exc
        return ""
