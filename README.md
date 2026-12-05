# Screen Tutor

A Windows desktop app: press **Ctrl+Shift+Space**, drag to select a screen region,
and a vision model answers the question in that image. The answer appears in a
draggable, always-on-top window with Markdown rendering.

## Setup

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env   & REM then edit .env and add your keys
```

`.env` must contain:

```
MISTRAL_API_KEY=...
OPENAI_API_KEY=...
DEFAULT_PROVIDER=mistral    # or: openai
```

Keys are read from `.env` via python-dotenv — never hardcoded. `.env` is git-ignored.

## Run

```bat
.venv\Scripts\activate
python main.py
```

Press **Ctrl+Shift+Space** (or right-click the system-tray icon → **Capture region**),
drag a rectangle over the question, release. The tray icon also has a **Quit** menu item.
The result window shows the answer (answer first, then explanation), with:

- **Copy** — copies the raw Markdown answer to the clipboard
- **Close** — closes the window
- **Provider dropdown** — switch between Mistral (`pixtral-large-latest`) and
  OpenAI (`gpt-4o-mini`); changing it re-asks the current image with the new model

The window is frameless and draggable — grab its background/title area to move it.

## Providers

| Provider | base_url | model | key env var |
|---|---|---|---|
| Mistral (default) | `https://api.mistral.ai/v1` | `pixtral-large-latest` | `MISTRAL_API_KEY` |
| OpenAI | SDK default | `gpt-4o-mini` | `OPENAI_API_KEY` |

## Build (one-file exe)

```bat
.venv\Scripts\activate
pip install pyinstaller
build.bat
```

Output: `dist\ScreenTutor.exe` (windowed, no console).

## Files

- `main.py` — entry point, global hotkey (Win32 RegisterHotKey + Qt native event filter), orchestration
- `capture.py` — full-screen translucent selection overlay + mss capture + base64 PNG
- `llm.py` — provider config, OpenAI SDK calls, `VisionWorker` QThread
- `ui.py` — frameless draggable result window (Markdown, Copy/Close, provider dropdown)
- `build.bat` — PyInstaller one-file windowed build
