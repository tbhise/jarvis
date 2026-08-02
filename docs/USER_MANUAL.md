# Friday User Manual

Version 1.0 — a local, voice-controlled assistant for Windows development
workflows. This manual assumes you have never used Friday before. For
installing it on a machine for the first time, see
[INSTALLATION.md](INSTALLATION.md).

## Table of contents

- [Overview](#overview)
- [Key features](#key-features)
- [Architecture, in plain terms](#architecture-in-plain-terms)
- [Getting started](#getting-started)
- [The wake word](#the-wake-word)
- [Voice commands](#voice-commands)
- [The dashboard](#the-dashboard)
  - [Home](#home)
  - [Assistant](#assistant)
  - [Projects, Applications, Folders, Websites, Workspaces](#projects-applications-folders-websites-workspaces)
  - [Commands](#commands)
  - [Reminders](#reminders)
  - [History](#history)
  - [Memory](#memory)
  - [Learning](#learning)
  - [Diagnostics](#diagnostics)
  - [Settings](#settings)
- [The AI planner](#the-ai-planner)
- [Configuration](#configuration)
- [Keyboard shortcuts](#keyboard-shortcuts)
- [Common workflows](#common-workflows)
- [Troubleshooting](#troubleshooting)
- [FAQ](#faq)
- [Limitations](#limitations)

---

## Overview

Friday listens for a wake word, turns what you say into a typed intent, plans
what to do about it, and does it — opening applications, projects, folders
and websites; running git commands and test suites; setting reminders;
remembering notes and facts; and, when it does not recognise something,
learning it instead of just failing.

Almost everything runs on your machine: text-to-speech, wake-word detection
and the LLM planner (Ollama, on `localhost`) are all local, and there is no
cloud account and no telemetry.

The one exception is **speech-to-text**, which defaults to Google via
`SpeechRecognition` — accurate, and needs no extra install, but it does send
the recorded audio to Google. For a fully offline pipeline set
`speech.engine: whisper` in Settings. Whisper is also the automatic fallback:
if Google cannot be reached, the audio already captured is re-transcribed
locally instead of asking you to repeat yourself. See
[Configuration](#configuration).

You interact with Friday in two ways, both driven by the same pipeline:

- **Voice** — say the wake word, then a command.
- **Dashboard** — a local web app (`http://127.0.0.1:8756` when running as
  the desktop app) for everything that is easier to click than to say:
  managing projects, reviewing history, editing settings, reading memory.

## Key features

| Area | What it does |
| --- | --- |
| Voice pipeline | Wake word → speech-to-text → intent parsing → planning → execution → spoken feedback |
| Rule planner | Deterministic, pattern-based understanding for every command you configure |
| AI planner (Ollama) | A local LLM handles phrasing the rules do not recognise, never overrides them |
| Catalogue | Applications, projects, folders, websites, drives, workspaces — all voice-addressable |
| Memory | Conversation history, free-text notes, structured facts, preferences |
| Learning | Unknown target or phrase → search → ask → remember → resolved instantly next time |
| Reminders | Recurring, spoken, with acknowledgement and retry |
| Dashboard | A full local web UI for every catalogue kind, memory, learning, diagnostics and settings |
| Diagnostics | One command (or one dashboard page) reports the health of every subsystem |
| Desktop app | Tray icon, minimise-to-tray, single-instance guard, remembered window size |

## Architecture, in plain terms

```
you speak
   │
   ▼
Wake word detection  →  Speech-to-text  →  Intent parser
   │                                             │
   │                                             ▼
   │                                     Rule planner (fast, deterministic)
   │                                             │  (only if the rules found nothing)
   │                                             ▼
   │                                     Ollama planner (local LLM, optional)
   │                                             │
   ▼                                             ▼
Execution engine  ◄─────────────────────  Plan (a list of actions)
   │
   ▼
Spoken feedback  +  a beep for success/failure  +  written to History/Memory
```

Known commands never reach the AI planner — the rule planner handles them
deterministically, in milliseconds, with no model involved. The AI planner
only ever sees a phrase the rules did not recognise, and everything it
proposes is validated against a fixed whitelist of actions before it can run
(see [The AI planner](#the-ai-planner)).

If a command names something Friday does not know — an application, a
project, a website — it does not just fail. It searches for it, asks you a
short question, remembers the answer, and the exact same command works
without asking a second time. See [Learning](#learning).

## Getting started

Two ways to run Friday, both installed by [INSTALLATION.md](INSTALLATION.md):

- **`Friday.exe` / the installed app** — a tray icon, a background voice
  loop, and the dashboard in a window. This is what most people want.
- **`python main.py`** — the same pipeline from the command line, useful for
  development. `--console` types commands instead of speaking them;
  `--command "open backend"` runs one command and exits.

On first launch you will hear (or read, in `--console` mode) a greeting.
Friday is now listening for its wake word.

## The wake word

The wake word is the assistant's name, by default **"Friday"** (renaming the
assistant in **Assistant → Identity** on the dashboard changes the wake word
too — there is nothing else to configure). A short list of polite prefixes
("hey", "hello", "hi", "ok", "okay") is accepted in front of it, so "hey
Friday" and "Friday" both work.

Detection is **openWakeWord** by default — a small always-listening model
that gates the microphone on audio before any transcription runs, so nothing
is transcribed (and no CPU spent on Whisper) until the wake word actually
fires. The moment it does, Friday plays a short confirmation beep, then
starts capturing your command. Both the beep and the wake-word engine are
configurable — see [Settings](#settings) and
[Configuration](#configuration).

If openWakeWord's dependency is not installed, Friday automatically falls
back to matching the wake word against the transcribed text instead — a
little less CPU-efficient, but nothing breaks. `Jarvis diagnostics` always
tells you which is actually running.

## Voice commands

Every command below is spoken after the wake word — "Friday, open backend",
not just "open backend". This is the full built-in set; anything you add
under `intents:` (via the **Commands** dashboard page, or `commands.yaml`
before first run) works the same way.

| Say | What happens |
| --- | --- |
| "open VS Code" | Launches the application |
| "open downloads" | Opens the folder in Explorer |
| "open backend" | Opens the project in the configured editor |
| "open youtube" | Opens the configured URL |
| "go to github" | Same, a verb synonym for "open" |
| "open E drive" | Opens the configured drive root in Explorer |
| "open sys in cmd" | Opens a project *in* a specific application |
| "open sys in vscode and cmd" | Opens it in *both* |
| "play believer on youtube" | Opens the search URL |
| "search youtube for laravel" | Same idea, explicit phrasing |
| "start backend workspace" | Full multi-step bring-up: editor, folder, terminal, dev server, port wait, browser |
| "start work" | Runs a named workspace routine (grouped projects/applications) |
| "git status" | Branch name and uncommitted change count |
| "git pull" | Fast-forward pull (asks for confirmation first) |
| "run tests" | Runs the project's configured test command, speaks the verdict |
| "open terminal" | Opens Windows Terminal or PowerShell |
| "close chrome" | Terminates it (asks for confirmation first) |
| "system status" | CPU, memory, disk usage |
| "diagnostics" | Full health report, spoken as a summary |
| "repeat last command" | Re-runs the previous command |
| "what did I just run?" | Reads back the last command from history |
| "what have I run?" | The last three commands |
| "remind me to drink water every hour" | Creates a recurring reminder |
| "cancel my water reminder" | Cancels it |
| "what are my reminders?" | Reads back every active reminder |
| "yes" | Acknowledges a reminder that is currently nagging |
| "remember my VPS IP is 1.2.3.4" | Saves a free-text note |
| "forget my VPS IP" | Deletes the matching note |
| "what do you remember?" | Reads back every saved note |
| "what did I do today?" / "...yesterday?" | Summarises the conversation log for that day |
| "what project did I open yesterday?" | Reads back recent project/application activity |
| "goodbye" / "exit" / "stop listening" | Shuts down cleanly |

When several patterns could match, the most specific one wins — "open
terminal" beats the general "open X" pattern. Fixed phrases also match
fuzzily, so a slightly mis-heard "get status" still reaches `git status`.

### What happens when Friday doesn't know something

Say "open notion" and Friday has never heard of it:

```
you    "Friday, open notion"
Friday "I don't know what notion is. Is it an application, a project,
        a folder, a website? Say never mind to skip."
you    "an application"
Friday "What is the file path to notion, or say 'skip' if it is
        already on my PATH?"
you    "skip"
Friday "Got it. I'll remember notion as an application."
Friday "Notion has been opened."
```

Say it again later — even after restarting — and it just opens, no
questions asked. See [Learning](#learning) for the full picture, including
what Friday tries to find automatically before asking anything at all.

## The dashboard

Open it from the tray icon ("Open Dashboard"), or point a browser at
`http://127.0.0.1:8756` while Friday is running. Every page talks to the
local API only — never to the database directly — so the dashboard and the
voice assistant are always looking at the same state.

### Home

The landing page. An animated orb shows what Friday is doing right now —
**idle**, **listening**, **thinking** (planning), **executing** (running the
plan) or **speaking** — updated in real time from the actual assistant loop,
not a guess.

While **listening**, a waveform ring around the orb moves with your actual
voice: the dashboard reads the live microphone level, so the bars rise as
you speak and fall flat the moment recording stops. This is the only place a
microphone waveform appears — **speaking** has its own distinct animation
(expanding rings and a pulsing core), so it is always obvious whether Friday
is hearing you or talking to you. If the dashboard is not allowed to use the
microphone, the ring falls back to a generic pulse and everything else works
unchanged.

Below the orb: engine cards, live CPU/memory gauges, a timeline of recent
commands, upcoming reminders with a countdown, and a subsystem status panel
mirroring Diagnostics. Animation pauses automatically while the window is
minimised to the tray.

### Assistant

The assistant's identity (display name — also the wake word), greeting and
farewell phrases, which speech/voice engines are selected, and whether it
starts with Windows.

### Projects, Applications, Folders, Websites, Workspaces

One page per catalogue kind. Add, edit, delete, enable/disable, and search.
Each entry can carry aliases — alternate ways of saying its name — so "back
end" and "backend" both resolve to the same project.

Projects discovered automatically by scanning a configured root (rather than
declared explicitly) are listed but read-only here: there is no row to edit
until you give one a display name or aliases explicitly, at which point it
becomes a normal, editable entry.

### Commands

Custom voice patterns — the same `intents:` mechanism `commands.yaml` used
before the database took over. This is also where a phrase Friday **learned**
on its own shows up, named `learned_<slug>`.

### Reminders

Create (hourly/daily/custom interval), acknowledge, and delete recurring
reminders. An unacknowledged reminder keeps nagging every
`retry_after_seconds` until you say "yes".

### History

Every executed command, searchable, with success/failure and timing. This is
what "repeat last command" and "what have I run?" read from.

### Memory

Everything Friday remembers beyond the catalogue and the command log:

- **Notes** — free-text, created with "remember ...", searchable, editable.
- **Conversations** — the transcript-and-response log ("what did I say and
  what did it say back"), read-only, searchable.
- **Preferences** — freeform key/value dashboard state.
- **Facts** — structured `key → value` memory, with a category.

### Learning

A review surface for everything Friday has taught itself — filterable by
kind (application, project, folder, website, command) — with a "forget"
action per item to undo a mistake. Teaching itself is something Friday does
by voice (or `--console`), not something you do from this page; see
[Learning](#learning) below for the full flow.

### Diagnostics

A live health report: microphone, speaker, speech engine, wake word engine,
Ollama reachability, database, memory, learning, and configuration validity —
each with a plain-language detail, re-runnable with one click. The same
report is what "Jarvis diagnostics" speaks a summary of.

### Settings

Every `settings.yaml` section, edited directly as structured data — no
manual file editing, no restart required for most changes (catalogue and
settings changes reload the running configuration immediately; the *voice
loop itself* — parser and planner — needs a restart or the tray's "Reload
configuration" action to fully pick up wake-word/speech-engine changes).
Export/import to YAML for backup.

## Learning

Applications, projects, folders and websites are things "open X" already
resolves against the catalogue. When X is not in the catalogue, Friday does
not just say "I don't know" — it goes through a fixed sequence:

```
Unknown → Search → Ask → Remember → Rule Planner next time
```

1. **Search** — looks for X itself: `PATH` and the Start Menu for an
   application; your home folder, Desktop, Documents and Downloads (plus any
   configured `learning.search_roots`) for a project or folder. Nothing is
   guessed for a website — there is no network call anywhere in Learning.
2. **Ask** — if search found something, confirms it ("I found an application
   at ... — remember it?"); if not, asks what kind of thing it is and where
   to find it.
3. **Remember** — written to the same catalogue the Rule Planner already
   reads, and logged to Memory for the **Learning** dashboard page and the
   Diagnostics "Learning" check.
4. **Rule Planner next time** — the very next time you say it, it is a
   normal catalogue match — no asking, whether that is later in the same
   session or after a restart.

A completely unrecognised phrase (not shaped like "open X" at all — "make me
a sandwich") can also be taught as a new **command**: Friday asks what it
should do (an application, project, folder or website) and which one, then
remembers that exact phrase as a new command mapped to it.

Running an arbitrary shell command is deliberately **not** one of the
choices — command strings may only ever come from configuration, never from
something you said, and Learning does not get an exception to that rule.

Turn the whole flow off with `learning.enabled: false` in Settings, or
`--dry-run` on the command line; an unresolved target then just gets the
plain "I don't know" reply, exactly as if Learning did not exist.

## The AI planner

Ollama backs an optional fallback planner. The **rule planner always goes
first** — every command in the table above, and everything you add under
`intents:`, is handled deterministically with no model involved. Ollama only
ever sees a phrase the rules could not match, and it can only ever propose
actions from a fixed whitelist (the *Capability Registry*,
`core/capabilities.py`) — never an arbitrary command, never something to run
outside that list. Every proposal is validated before it can execute.

It talks to `http://localhost:11434` only — never anything remote. If Ollama
is not installed or not running, the fallback simply stays silent and
nothing about the rule-based commands changes.

## Configuration

Two layers, in order of who actually reads them:

- **SQLite (`data/friday.db`)** is the runtime datastore. Every read and
  write at runtime goes through it — the dashboard, the voice loop, `main.py`
  all agree on the same state.
- **`config/settings.yaml` / `config/commands.yaml`** are used once, to
  populate the database the first time it is created. After that they are
  only read again for an explicit export or re-import — editing them by hand
  post-setup has no effect until you re-import.

Edit configuration through the dashboard's **Settings** page (for policy —
engines, security, feedback wording) and the catalogue pages (for
applications/projects/folders/websites/commands), or the equivalent local
API if you are scripting something. See
[INSTALLATION.md](INSTALLATION.md#configuration) for the full settings
reference and file layout.

## Keyboard shortcuts

Friday is a voice-first assistant; there is no dedicated hotkey layer. The
console mode (`python main.py --console`) is a plain terminal, so normal
terminal shortcuts apply (Ctrl+C to stop). The dashboard is a standard web
page with no custom key bindings beyond what your browser/webview already
provides (tab navigation, browser zoom, etc.).

## Common workflows

**Start a full dev environment with one sentence**

```
"Friday, start backend workspace"
```

Opens the editor on the project, opens a terminal, starts the dev server,
polls the configured port until it actually answers, opens the browser —
and tells you once, when it's actually ready.

**Teach Friday a new tool, once**

```
"Friday, open notion"          → answer two short questions
"Friday, open notion"          → just opens, from then on
```

**Keep a fact you'll want later**

```
"Friday, remember my VPS IP is 1.2.3.4"
...weeks later...
"Friday, what do you remember?"
```

**Set a recurring nudge**

```
"Friday, remind me to drink water every hour"
...
"Friday, yes"                  → acknowledges it when it fires
```

**Check what changed while you were away**

```
"Friday, what did I do yesterday?"
"Friday, what project did I open yesterday?"
```

**Review or undo something Friday taught itself**

Open the dashboard's **Learning** page, filter by kind, "forget" anything
that was a mistake.

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| Friday never responds to the wake word | Run `Jarvis diagnostics` — check "Microphone" and "Wake word". A wrong `device_index` or a permission prompt Windows is waiting on are the usual causes. |
| I have to repeat the wake word or command | Set `logging.level: DEBUG` and look for the `turn[...]` line per attempt (see [Reading the voice trace](#reading-the-voice-trace)). It reports the wake confidence against your threshold, how long the microphone was idle after the wake word, and how much audio was actually captured — enough to tell sensitivity apart from a capture problem without guessing. |
| It hears you but does the wrong thing | Say `Jarvis diagnostics` or check the dashboard's Diagnostics page — "Speech engine" shows what is actually transcribing; a misconfigured recogniser sounds like "it doesn't understand me". |
| No voice output at all | Check "Speaker" in Diagnostics. `tts.enabled: false` or a missing Piper model/binary (falls back to pyttsx3 automatically — check which is *actually* running) are the common causes. |
| "I don't know what X is" every time, never learns | `learning.enabled` may be `false`, or you are running with `--dry-run` (both intentionally disable the whole flow). |
| Dashboard won't load | Confirm the tray icon shows Friday is running; the API listens on `127.0.0.1:8756` by default (`--port` to change it). A stale `dashboard/dist` (never built) serves a placeholder page linking to `/api/docs` instead — see [INSTALLATION.md](INSTALLATION.md). |
| Settings change did not take effect | Catalogue/settings data changes take effect immediately; the wake-word/speech engine the *voice loop* uses needs the tray's "Reload configuration", or a restart, to fully re-initialise. |
| Ollama-only phrasing stopped working | Ollama is optional and silent when unreachable by design — check Diagnostics' "Ollama" row; known commands are entirely unaffected either way. |
| "faster-whisper is not installed" / similar in the logs | Expected on a machine without the optional extras — Friday already fell back automatically (Piper→pyttsx3, openWakeWord→text-match). Speech uses Google by default and needs none of them. Install the extra if you want the offline engine; see [INSTALLATION.md](INSTALLATION.md). |

For anything not listed here, `Jarvis diagnostics` (voice, or the dashboard
page) is the first thing to check — it names the failing subsystem and why.

### Reading the voice trace

Set `logging.level: DEBUG` in Settings. Every wake-to-command turn then logs
a single line to `logs/assistant.log`:

```
turn[ok] wake_detected=0ms beep_start=1ms beep_end=3ms capture_started=4ms
         capture_ended=1720ms transcribed=2140ms  wake->capture=4ms
         wake_confidence=0.812 wake_threshold=0.5 preroll_frames=8
         audio_s=1.84 heard_speech=True text='open backend'
```

What each part tells you:

| Field | What it means | What a bad value looks like |
| --- | --- | --- |
| `wake_confidence` vs `wake_threshold` | How clearly openWakeWord heard the wake word | Repeatedly just under the threshold → a **sensitivity** problem. Raise `wake_word.threshold` only if false triggers are the issue; lower it only if real attempts are consistently scoring near it. |
| `wake->capture` | Milliseconds the microphone was **not** recording after the wake word fired | Anything above ~250 ms means the start of your command was lost. A warning is logged automatically at that point. |
| `preroll_frames` | Frames kept from *before* detection, so a run-together "Friday open backend" survives | `0` means the pre-roll buffer was empty |
| `audio_s` / `heard_speech` | How much audio was captured, and whether any of it was above the energy threshold | `heard_speech=False` → capture ran but heard only silence: check `speech.energy_threshold` and the input device |
| `transcribed` − `capture_ended` | Whisper's own time | Seconds here → a **transcription** cost, not a capture problem; try a smaller `speech.whisper.model_size` |
| `turn[empty]` | Audio was captured but Whisper returned nothing | Usually too little audio, or the command was cut off |

Conversation mode entry and exit are logged separately as
`Conversation mode open for Ns` / `Conversation mode closed`.

## FAQ

**Does anything I say leave my machine?**
By default, yes — the speech *recognition* step. Friday ships with
`speech.engine: speech_recognition` / `recognizer: google`, which uploads the
recorded phrase to Google's endpoint. Everything else (wake word, voice,
planner, memory, learning) is local.

Set `speech.engine: whisper` in Settings for a fully offline pipeline;
nothing then leaves the machine at all.

**Can I rename the assistant?**
Yes — the **Assistant** dashboard page. The wake word follows the name
automatically; nothing else needs to change.

**What if I don't have a GPU?**
You do not need one. Google (the default recogniser) does the work remotely,
and if you switch to Whisper its `base.en` model on CPU (`int8` compute) runs
comfortably on a normal laptop. See
[INSTALLATION.md](INSTALLATION.md#whisper-requirements) for tuning it.

**Does Friday need Ollama to work at all?**
No. The rule planner handles every built-in command and anything you add to
`commands.yaml`/the Commands page with zero AI involved. Ollama only helps
with phrasing the rules do not cover.

**What's the difference between a "note" and a "fact"?**
A note is free text ("remember my VPS IP is 1.2.3.4"), found later by
substring search. A fact is a structured `key → value` pair, used
internally (and available in the dashboard) for anything that wants an exact
lookup rather than a text search.

**Can I have more than one Friday running?**
No, deliberately — the packaged desktop app refuses a second instance (they
would fight over the same database, port and microphone). `python main.py`
from source has no such guard; do not run two against the same database.

## Limitations

- **Windows only.** File Explorer integration, the Startup folder, SAPI5
  voices and the packaging pipeline all assume Windows.
- **One microphone, one conversation at a time.** There is no multi-user
  voice separation.
- **Learning does not run shell commands.** By design — see
  [Learning](#learning).
- **The rule planner must have a pattern.** Free-form conversation without
  any matching phrasing either falls to Ollama (if enabled) or is offered to
  Learning as a new command; it is not a general chatbot.
- **Ollama's answers are only as good as the local model.** It can only
  propose actions from the fixed capability whitelist, so a bad suggestion
  fails safely — but it can still fail to understand you.
- **The dashboard state is polled, not pushed.** It updates several times a
  second while visible, not on literally every audio frame — fast enough to
  read as real-time, not a live audio waveform of your actual voice.
