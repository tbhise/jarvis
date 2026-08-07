# Installing Friday

How to get Friday running on a Windows machine from scratch — either as the
packaged desktop app, or from source for development. See
[USER_MANUAL.md](USER_MANUAL.md) for how to use it once it's running.

## Table of contents

- [System requirements](#system-requirements)
- [Required software](#required-software)
- [Option A: install the packaged app](#option-a-install-the-packaged-app)
- [Option B: run from source](#option-b-run-from-source)
  - [1. Python version](#1-python-version)
  - [2. Clone the repository](#2-clone-the-repository)
  - [3. Install Python dependencies](#3-install-python-dependencies)
  - [4. Ollama (optional, local AI planner)](#4-ollama-optional-local-ai-planner)
  - [5. Whisper requirements (optional — offline speech + Google fallback)](#5-whisper-requirements-optional--offline-speech--google-fallback)
  - [6. Piper requirements (optional, offline voice)](#6-piper-requirements-optional-offline-voice)
  - [7. openWakeWord requirements (optional, offline wake word)](#7-openwakeword-requirements-optional-offline-wake-word)
  - [8. Build the dashboard](#8-build-the-dashboard)
  - [9. Initialize the database](#9-initialize-the-database)
  - [10. Configuration](#10-configuration)
  - [11. Run it](#11-run-it)
- [Development workflow](#development-workflow)
- [Building Friday.exe](#building-fridayexe)
- [Building the installer](#building-the-installer)
- [Updating](#updating)
- [Backup and restore](#backup-and-restore)
- [Troubleshooting](#troubleshooting)

---

## System requirements

- Windows 10 or 11, 64-bit.
- A microphone, for voice mode (`--console` works with no audio hardware).
- ~2 GB free disk for a from-source install with the offline voice stack;
  the packaged app is a self-contained ~150 MB folder.
- No GPU required. Whisper's default model runs on CPU.

## Required software

| Software     | Needed for                                                 | Where                                            |
| ------------ | ---------------------------------------------------------- | ------------------------------------------------ |
| Python 3.12+ | Running from source only                                   | [python.org](https://www.python.org/downloads/)   |
| Node.js 18+  | Building the dashboard (source installs / your own builds) | [nodejs.org](https://nodejs.org/)                 |
| Ollama       | The optional AI planner fallback                           | [ollama.com](https://ollama.com)                  |
| Inno Setup 6 | Building`FridaySetup.exe` yourself                       | [jrsoftware.org](https://jrsoftware.org/isdl.php) |

If you just want to **use** Friday and someone already built
`FridaySetup.exe` for you, skip straight to
[Option A](#option-a-install-the-packaged-app) — none of the above is
needed.

---

## Option A: install the packaged app

1. Run `FridaySetup.exe`.
2. Choose Program Files (or a per-user location if you are not an
   administrator) and, optionally, a desktop shortcut and "start at sign-in".
3. Finish the installer; Friday starts automatically and appears in the
   system tray.
4. Right-click the tray icon → **Open Dashboard**.

That's it — the installed build bundles Python, the dashboard, and
`config/`. Nothing else to install. Continue with
[USER_MANUAL.md](USER_MANUAL.md).

Installed data (the database, logs) lives in `%LOCALAPPDATA%\Friday`, not
inside the Program Files install directory — see
[Backup and restore](#backup-and-restore).

---

## Option B: run from source

### 1. Python version

Python **3.12 or newer**. Confirm with:

```powershell
python --version
```

### 2. Clone the repository

```powershell
git clone <repository-url> Friday
cd Friday
```

### 3. Install Python dependencies

```powershell
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

This installs everything Friday needs to *run*: `speech_recognition`/Google
for speech (the default), pyttsx3 for voice, text-matching for the wake word,
plus `faster-whisper` and `openwakeword` for the offline alternatives. Piper
needs one more manual step — see
[step 6](#6-piper-requirements-optional-offline-voice).

For running the test suite / contributing, also install:

```powershell
pip install -r requirements-dev.txt
```

### 4. Ollama (optional, local AI planner)

Only needed if you want the AI planner fallback for phrasing the rule
planner does not recognise — every built-in command works with no AI at all.

1. Install from [ollama.com](https://ollama.com).
2. Pull the default model (or point `settings.yaml`'s `ollama.model` at
   whichever you prefer):
   ```powershell
   ollama pull qwen3:4b
   ```
3. Leave `ollama serve` running (the installer usually sets this up as a
   background service already).

Friday only ever talks to `http://localhost:11434`. If Ollama is not
running, the fallback silently stays unavailable and nothing about the
rule-based commands changes — `requests>=2.31.0` (already in
`requirements.txt`) is all the Python side needs.

### 5. Whisper requirements (optional — offline speech + Google fallback)

Already installed by `requirements.txt` (`faster-whisper`, `numpy`). No
manual model download is required — the first time Whisper actually runs it
downloads and caches its model (`base.en` by default) automatically.

To change the model size/device, edit `speech.whisper` in Settings (or
`settings.yaml` before first run):

```yaml
speech:
  engine: whisper
  whisper:
    model_size: base.en   # tiny.en | base.en | small.en | medium.en | ...
    device: cpu           # cpu | cuda | auto
    compute_type: int8    # int8 | float16 | float32 | ... | auto
```

A larger model is more accurate and slower; `base.en` on CPU with `int8` is
a reasonable default on a normal laptop.

**Do you need this?** Not to get started — Google is the default recogniser
and needs no setup. Install Whisper if you want either a fully offline
pipeline (`speech.engine: whisper`) or a local safety net: when Google is
unreachable, Friday re-transcribes the already-captured audio with Whisper
rather than losing the command. Without it, a network failure is simply
reported and you say the command again.

### 6. Piper requirements (optional, offline voice)

Piper is a standalone binary, not a pip package:

1. Download a release for Windows from
   [github.com/rhasspy/piper/releases](https://github.com/rhasspy/piper/releases).
2. Download a `.onnx` voice model (and its matching `.onnx.json`) from the
   same project's voices repository.
3. Point Settings (or `settings.yaml`) at both:
   ```yaml
   tts:
     engine: piper
     piper:
       executable: C:\path\to\piper.exe   # or just "piper.exe" if it's on PATH
       model: C:\path\to\voice.onnx
   ```

**If you skip this**: `tts.engine: piper` is still the shipped default, but
Friday detects the binary/model are not both present and falls back to
`pyttsx3` (built-in Windows SAPI5 voices) automatically. `Jarvis diagnostics`
always names which one is actually speaking.

### 7. openWakeWord requirements (optional, offline wake word)

Already installed by `requirements.txt` (`openwakeword`). Download its
pretrained models once:

```powershell
python -c "import openwakeword.utils; openwakeword.utils.download_models()"
```

`wake_word.words` names which model(s) to load — the bundled "hey_jarvis" by
default, or a path to your own `.onnx`/`.tflite` model.

**If you skip this**: Friday falls back to matching the wake word against
the transcribed text instead of gating the microphone on raw audio — a
little less CPU-efficient (nothing is filtered before transcription starts),
but functionally complete.

### 8. Build the dashboard

```powershell
cd dashboard
npm install
npm run build
cd ..
```

This produces `dashboard/dist`, which the local API serves at `/`. Skip this
and Friday still runs fine — the API serves a placeholder page linking to
`/api/docs` instead of the dashboard.

### 9. Initialize the database

Nothing to do explicitly — the first time Friday starts, it creates
`data/friday.db` and imports `config/settings.yaml` /
`config/commands.yaml` into it automatically. From then on, SQLite is the
source of truth; edit through the dashboard or the CLI, not the YAML files
(see [Configuration](#10-configuration)).

To confirm this succeeds without actually starting the voice loop:

```powershell
python main.py --check
```

### 10. Configuration

`config/settings.yaml` and `config/commands.yaml` are templates, read only
once (the first time the database is created). After that:

- Edit through the **dashboard** (Settings page for policy, the catalogue
  pages for applications/projects/folders/websites/commands) — the normal
  way.
- Or use `ConfigService.export_to_yaml()` / `import_from_yaml()` from a
  Python shell for scripted backup/restore.

Key sections in `settings.yaml` (all with sensible defaults — none are
required to get started):

| Section       | Controls                                                                                                     |
| ------------- | ------------------------------------------------------------------------------------------------------------ |
| `speech`    | Speech-to-text engine (`speech_recognition`/Google by default, `whisper` for offline), microphone tuning |
| `tts`       | Voice engine (`piper` by default), rate, volume                                                            |
| `wake_word` | Wake word engine (`openwakeword` by default), fuzzy matching                                               |
| `sounds`    | Startup/success/error/**wake** audio cues, each independently toggleable                               |
| `security`  | Command allow-list, URL schemes, path roots, confirmation policy                                             |
| `reminders` | Enabled, retry interval, max active                                                                          |
| `ollama`    | Host, model, timeout for the AI planner fallback                                                             |
| `learning`  | Enabled, extra folders searched when teaching an unknown target                                              |
| `feedback`  | Every spoken phrase template, by intent                                                                      |
| `assistant` | Display name (also the wake word), greetings, exit phrases                                                   |

A configuration error is fatal **at startup**, with the offending key named
directly (e.g. `commands.yaml:projects.backend: 'path' is required`) — fix
it, or run `python main.py --check` for the full validation report.

### 11. Run it

```powershell
python main.py                          # voice mode
python main.py --console                # type commands instead of speaking
python main.py --command "open backend" # run one command and exit
python friday_app.py --debug            # tray + dashboard, console visible
```

`friday_app.py` (not `main.py`) is the tray + dashboard entry point; it is
what `Friday.exe` is built from. `python friday_app.py` alone (no `--debug`)
hides the console and starts hidden in the tray, matching the packaged app.

---

## Development workflow

Backend and frontend are built completely separately, and only one of them
ever needs a build step during day-to-day development:

- **Python/backend changes** — none. Restart `python main.py` or
  `python friday_app.py --debug`; the change is live. The dashboard is
  served straight from `dashboard/dist` regardless of what changed on the
  Python side.
- **React/dashboard changes** — `npm run build` (or `npm run dev` for hot
  reload against `http://localhost:5173`, proxying `/api` to the FastAPI
  server) regenerates `dashboard/dist`, which the API then serves at `/`.
  This is the *only* thing that needs it.
- **Producing a distributable exe** — `python build.py` only. It builds the
  dashboard for you, regenerates the app icon and Windows version resource
  from `core/branding.py`, then runs PyInstaller.

In short: `npm run build` for UI changes, `python build.py` for a release
build, nothing at all for ordinary backend work.

---

## Building `Friday.exe`

```powershell
pip install pyinstaller
python build.py
```

Produces `dist/Friday/Friday.exe` — a **folder** build (`dist/Friday/`), not
a single file: one-file mode re-extracts everything to a temp directory on
every launch, the wrong trade-off for something that starts with Windows.
`build.py` fails loudly (not at your next launch) if the dashboard was never
built or a required file is missing from the output.

`--skip-dashboard` reuses `dashboard/dist` as it stands (useful when you
just rebuilt it yourself); `--clean` discards PyInstaller's build cache.

> **Run `dist\Friday\Friday.exe`, not `build\Friday\Friday.exe`.**
> PyInstaller leaves an intermediate exe in `build\` as working scratch; it
> has no `_internal\` folder beside it, so launching it fails with
> *"Failed to load Python DLL ... python313.dll"*. Only `dist\Friday\` is a
> complete, runnable application — that whole folder is what the installer
> packages and what you would copy to another machine.

## Building the installer

```powershell
iscc installer.iss
```

Needs [Inno Setup 6](https://jrsoftware.org/isdl.php) (`iscc` is in its
install directory). Produces `dist/FridaySetup.exe`, which:

- Installs to Program Files (or per-user without admin rights).
- Always creates a Start Menu shortcut; a desktop shortcut and "start at
  sign-in" shortcut are opt-in tasks during setup.
- Refuses to install over a running copy (checks the same single-instance
  guard `friday_app.py` itself uses).
- Registers a normal Windows uninstaller, which removes the program but
  **leaves your data alone** — see [Backup and restore](#backup-and-restore).

## Updating

**Packaged app**: run a newer `FridaySetup.exe` — same `AppId`, so it
upgrades in place rather than installing side by side. Your data in
`%LOCALAPPDATA%\Friday` is untouched.

**From source**: `git pull`, then re-run whichever of steps 3/8 changed
(check `requirements.txt` / `dashboard/package.json` for new dependencies).
The database migrates itself automatically on next launch — including a
one-time move onto the v1.0 offline-first engine defaults, applied only to
settings you never touched yourself (see `db/migration.py` if you're
curious about the exact rule).

## Backup and restore

Everything Friday knows — the catalogue, settings, history, memory, learned
commands — lives in one SQLite file:

- Source checkout: `data/friday.db`
- Installed app: `%LOCALAPPDATA%\Friday\data\friday.db`

**Back up**: copy that file while Friday is not running (or use the
dashboard's Settings → Export, which writes a YAML snapshot of the
catalogue/settings alongside it — a second, human-readable backup, not a
replacement for the database copy since it does not include history/memory).

**Restore**: replace `friday.db` with the backup copy, or use Settings →
Import to restore the catalogue/settings half from a YAML export.

## Troubleshooting

| Symptom                                                                            | Fix                                                                                                                                                                                                                    |
| ---------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `pip install pyaudio` fails to build                                             | `pip install pipwin && pipwin install pyaudio`, or install the matching prebuilt wheel for your Python version.                                                                                                      |
| `python main.py --check` reports a configuration error                           | The message names the exact file and key — fix it there. Nothing else needs touching.                                                                                                                                 |
| Dashboard shows a placeholder page, not the real UI                                | `dashboard/dist` was never built — see [step 8](#8-build-the-dashboard) / `npm run build`.                                                                                                                         |
| `iscc` is not recognised                                                         | Inno Setup is not on PATH — call it by full path (`"C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer.iss`) or add its install directory to PATH.                                                             |
| `python build.py` fails at the PyInstaller step                                  | Confirm`pip install pyinstaller` succeeded and you're running it from an activated venv with `requirements.txt` installed.                                                                                         |
| `python build.py` fails with `PermissionError ... _internal\...pyd`            | A previous`Friday.exe` is still running and holding the file. Exit it from the tray (or `taskkill /IM Friday.exe /F`) and rebuild.                                                                                 |
| **"Failed to load Python DLL `...\build\Friday\_internal\python313.dll`"** | You launched the wrong exe.`build\` is PyInstaller's scratch directory and its `Friday.exe` has no `_internal\` beside it. Run **`dist\Friday\Friday.exe`** instead — that is the complete application. |
| Installer says Friday is already running                                           | Right-click the tray icon → Exit, then re-run the installer — it will not overwrite a locked exe.                                                                                                                    |
| Offline engines silently aren't being used                                         | Expected if their optional dependency/binary is missing -`Jarvis diagnostics` names exactly which engine is active and why; see [steps 5–7](#5-whisper-requirements-optional-offline-speech) to enable them.         |
| First launch is slow                                                               | Whisper downloads and caches its model on first use; subsequent launches are fast.                                                                                                                                     |

For everything about actually *using* Friday once it runs, see
[USER_MANUAL.md](USER_MANUAL.md).
