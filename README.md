# Screen Tutor

A Windows desktop app: press **Ctrl+Shift+Space**, drag to select a screen region,
and a vision model answers the question in that image. The answer appears in a
draggable, always-on-top window with Markdown rendering.

## Setup

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

No `.env` file is needed: on first launch the app shows a dialog asking for your
provider (Mistral, OpenAI, or Google Gemini) and API key. Keys are saved **in your
Windows profile** (`%APPDATA%\ScreenTutor\config.json`), never next to the app, so the
app folder stays portable — copy `ScreenTutor.exe` anywhere (e.g. Desktop) and it will
not ask again.

To add or change keys later (e.g. add a Gemini key), right-click the tray icon →
**API keys / provider...** and set the default provider. The result window's dropdown
also re-asks the current image with a different provider.

A `.env` file (see `.env.example`) still works as an optional fallback; keys are never
hardcoded and `.env` is git-ignored.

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
| Google Gemini | `https://generativelanguage.googleapis.com/v1beta/openai/` | `gemini-2.0-flash` | `GEMINI_API_KEY` (or `GOOGLE_API_KEY`) |

## Build (one-file exe)

```bat
.venv\Scripts\activate
pip install pyinstaller
build.bat
```

Output: `dist\ScreenTutor.exe` (windowed, no console). Double-click it: a tray icon
appears, and on first run a dialog asks for your API key (saved in your profile, so it
is not asked again). Press **Ctrl+Shift+Space** to capture.

## Files

- `main.py` — entry point, global hotkey (Win32 RegisterHotKey + Qt native event filter), orchestration
- `capture.py` — full-screen translucent selection overlay + mss capture + base64 PNG
- `llm.py` — provider config, OpenAI SDK calls, `VisionWorker` QThread
- `ui.py` — frameless draggable result window (Markdown, Copy/Close, provider dropdown)
- `build.bat` — PyInstaller one-file windowed build
