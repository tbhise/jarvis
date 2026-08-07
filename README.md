# Jarvis

A local, voice controlled assistant for Windows development workflows.

Say *"Jarvis, start backend workspace"* and it opens VS Code on the project,
opens a terminal, starts the dev server, **polls** the port until the server
actually answers, opens the browser, and tells you it is ready.

Built as a maintainable product rather than a script: typed domain models,
one responsibility per module, dependency injection at a single composition
root, rotating logs, a real test suite, and a security boundary that raw speech
can never cross.

**New here?** [docs/INSTALLATION.md](docs/INSTALLATION.md) gets Friday
running from scratch; [docs/USER_MANUAL.md](docs/USER_MANUAL.md) covers
everything about using it once it is. This README is the architecture and
developer reference.

---

## Table of contents

- [Quick start](#quick-start)
- [Continuous voice mode](#continuous-voice-mode)
- [Understanding commands](#understanding-commands)
- [The catalogue](#the-catalogue)
- [Assistant identity](#assistant-identity)
- [Spoken feedback](#spoken-feedback)
- [Desktop polish](#desktop-polish)
- [Reminders](#reminders)
- [Desktop app, API and dashboard](#desktop-app-api-and-dashboard)
- [Configuration validation](#configuration-validation)
- [Architecture](#architecture)
- [Folder structure](#folder-structure)
- [Configuration](#configuration)
- [Command reference](#command-reference)
- [Example execution flow](#example-execution-flow)
- [Adding a command](#adding-a-command)
- [Creating a new executor](#creating-a-new-executor)
- [Offline voice pipeline](#offline-voice-pipeline-phase-3)
- [Ollama planner (Phase 4)](#ollama-planner-phase-4)
- [Memory layer (Phase 5)](#memory-layer-phase-5)
- [Learning (Phase 6)](#learning-phase-6)
- [Building a release (v1.0)](#building-a-release-v10)
- [Security model](#security-model)
- [Logging](#logging)
- [Testing and code quality](#testing-and-code-quality)
- [Troubleshooting](#troubleshooting)

---

## Quick start

Requires **Python 3.12+** on Windows 10/11.

```powershell
git clone <your-repo> Jarvis
cd Jarvis

python -m venv .venv
.venv\Scripts\activate

pip install -r requirements.txt
```

Point the assistant at your machine by editing `config/commands.yaml` — set
`projects_root` to where your code lives and every folder under it becomes a
project automatically. Then verify:

```powershell
python main.py --check          # validate configuration
python main.py --list-commands  # show every phrase it understands
```

Try it without a microphone first:

```powershell
python main.py --console                       # type commands instead of speaking
python main.py --command "system status"       # one command, then exit
python main.py --command "start backend workspace" --dry-run
```

Then run it for real:

```powershell
python main.py
```

Say **"Jarvis, open downloads"**. Say **"Jarvis, goodbye"** to stop.

### CLI flags

| Flag | Purpose |
| --- | --- |
| `--voice` | Continuous voice mode (this is the default) |
| `--console` | Type commands instead of speaking (no microphone needed) |
| `--command TEXT`, `-c` | Run one command and exit; the exit code reflects the result |
| `--dry-run` | Plan and log everything, execute nothing |
| `--quiet` | Print responses instead of speaking them |
| `--yes` | Auto-approve confirmation prompts |
| `--config-dir PATH` | YAML directory used to populate the database on first run |
| `--db-path PATH` | SQLite database location (default: `./data/friday.db`) |
| `--log-level LEVEL` | Override `logging.level` for this run |
| `--list-commands` | Print all configured phrases and targets |
| `--check` | Validate configuration and exit (0 = no errors) |
| `--install-startup` | Add Jarvis to the Windows Startup folder, then exit |
| `--uninstall-startup` | Remove it again, then exit |

---

## Continuous voice mode

```powershell
python main.py
```

`--voice` is accepted as an explicit spelling of the same thing. Jarvis opens
the microphone, measures the room's noise floor, and then listens until you
stop it:

```
🤖  Jarvis is online. Say the wake word.
   Press Ctrl+C to stop.

🎙  Listening...
💬  Recognized: Jarvis start backend workspace
   Command: start backend workspace
⚡  Executing 7 steps...
✅  Backend workspace is ready.

🎙  Listening...
```

Emoji are used only when the terminal's code page can encode them; on a legacy
`cmd.exe` console the markers degrade to `[mic]`, `[ok]` and so on rather than
crashing on `UnicodeEncodeError`.

### How the loop works

One iteration of `Assistant.run_once` ([core/assistant.py](core/assistant.py)):

1. **Capture.** `listener.listen()` blocks until somebody speaks
   (`speech.listen_timeout`) or until the phrase ends — detected by
   `speech.pause_threshold` seconds of silence, capped by
   `speech.phrase_time_limit`. Nobody spoke? That is a *silence timeout*, not
   an error: the loop simply goes round again, and the "Listening..." prompt is
   not reprinted.
2. **Transcribe.** The audio goes to the configured backend. Unintelligible
   speech and an unreachable speech service come back as `Transcript.error` —
   data, not exceptions — so the loop reports them and keeps going.
3. **Wake word.** `TextWakeWordDetector` requires the transcript to *start*
   with a wake word, fuzzily (`jarvis`, `Jarvis`, `JARVIS`, and misrecognitions
   like `jervis`). Anything else is logged and ignored. The wake word is then
   stripped, so `"Jarvis open downloads"` becomes `"open downloads"`.
4. **Act.** The stripped text goes through the unchanged pipeline — parser →
   planner → execution engine → speaker.
5. **Repeat.** The loop only ends on an exit phrase, on Ctrl+C, or after
   `MAX_CONSECUTIVE_LISTEN_FAILURES` audio failures in a row.

The listener never parses, plans or executes: it returns a `Transcript` and
nothing else. All the loop logic lives in `Assistant`, all the presentation in
a `StatusReporter`.

### What happens when things go wrong

| Situation | Behaviour |
| --- | --- |
| Nobody speaks | Silence timeout, loop continues silently |
| Speech not understood | "I did not catch that.", keeps listening |
| No internet (Google backend) | Reports the service is unavailable, keeps listening |
| Microphone glitch mid-session | Retries, re-measuring ambient noise first |
| Microphone gone for good | Gives up after 5 consecutive failures, suggests `--console` |
| Microphone missing at startup | Actionable message + exit code 3, never a traceback |
| A command raises unexpectedly | Logged with traceback, spoken as a failure, loop continues |
| Ctrl+C | Farewell, audio released, background servers stopped, exit 0 |

### Tuning

Everything lives under `speech:` in [config/settings.yaml](config/settings.yaml).
The names on the right are accepted aliases:

| Setting | Alias | Meaning |
| --- | --- | --- |
| `engine` | — | `speech_recognition`, `whisper`, `console`. Writing a backend name (`google`, `sphinx`) also works |
| `recognizer` | — | `google` (needs internet), `sphinx`, `whisper` |
| `wake_word` | `wake_word.words` | The wake word, or a list of them |
| `listen_timeout` | `timeout` | Seconds to wait for speech to *begin* |
| `phrase_time_limit` | — | Hard cap on one utterance |
| `calibration_seconds` | `ambient_duration` | Ambient noise measurement at startup |
| `pause_threshold` | — | Silence that ends a phrase. Raise it if long commands get cut in half |
| `energy_threshold` | — | Loudness that counts as speech. Raise it in a noisy room |
| `device_index` | — | `null` = default microphone |

To find a device index:

```powershell
python -c "import speech_recognition as sr; print(sr.Microphone.list_microphone_names())"
```

### The status panel

The panel is drawn **once**, at startup. After that each state change is a
single line, and the "Listening..." prompt is not reprinted while nobody is
speaking — so an hour of idling produces no output at all.

```
--------------------------------------------
🤖  Jarvis Online
   Say the wake word.  Ctrl+C to stop.

   Wake Word  : Jarvis
   Speech     : Google
   Voice      : pyttsx3
   Planner    : Rule Planner
--------------------------------------------
```

### Manual test checklist

1. `python main.py` — the microphone initialises and `🎙 Listening...` appears.
2. Say **"Jarvis open VS Code"**.
3. VS Code opens.
4. You hear the spoken confirmation.
5. `🎙 Listening...` returns; say **"Jarvis git status"** to confirm it accepts
   a second command.
6. Say something without the wake word ("open downloads") — it is ignored.
7. Press **Ctrl+C**.
8. Jarvis says goodbye, releases the microphone and exits with code 0.
9. Check `logs/assistant.log` for: microphone started, recognised speech, wake
   word detected, parsed intent, execution result.

---

## Understanding commands

Parsing happens in three deterministic stages. There is no model anywhere in
this path.

```
"Jarvis, open browser in YouTube"
        │
        ▼  1. normalise      core/normalizer.py
"open youtube"
        │
        ▼  2. match          core/parser.py
open_target{target: "youtube"}
        │
        ▼  3. classify       core/catalog.py
OPEN_WEBSITE{target: "youtube", url: "https://youtube.com"}
```

### 1. Normalisation

Many phrasings collapse to one *before* matching, so the intent catalogue stays
small. Rules live in `commands.yaml` and use the same `{slot}` syntax as intent
patterns, with `(a|b)` alternation and an empty option for optionality:

```yaml
normalization:
  fillers: [please, kindly, for me, can you, could you, i want to]
  rewrites:
    - from: "(go to|take me to|navigate to|visit|pull up|show me|launch) {rest}"
      to: "open {rest}"
    - from: "open (browser|the browser|chrome) (to|in|on|at) {rest}"
      to: "open {rest}"
    - from: "open {rest} (in|on|with|using) (the|my|) (browser|chrome)"
      to: "open {rest}"
```

Rules are whole-utterance, applied in order, and re-applied until the text
stops changing (`max_passes`), so chains resolve: *"take me to youtube in
chrome"* → *"open youtube in chrome"* → *"open youtube"*.

### 2. Matching

Patterns from `commands.yaml`, most specific first (most literal words wins),
then a fuzzy pass for fixed phrases so a mis-heard *"get status"* still reaches
`git_status`.

### 3. Classification

`open {target}` is **polymorphic** — its meaning depends on what the target
turns out to be. The parser resolves it against the catalogue and emits a
**typed** intent:

| Type | Example | Resolved from |
| --- | --- | --- |
| `OPEN_WEBSITE` | "open youtube" | `websites:` |
| `OPEN_APPLICATION` | "open chrome" | `applications:` |
| `OPEN_PROJECT` | "open backend" | `projects:` |
| `OPEN_FOLDER` | "open downloads" | `folders:` |
| `OPEN_DRIVE` | "open E drive" | `drives:` |
| `OPEN_WORKSPACE` | "open work", "start backend workspace" | `workspaces:` |
| `RUN_COMMAND` | "run tests", "open terminal" | intent name |
| `GIT_COMMAND` | "git status", "git pull" | intent name |
| `SYSTEM_COMMAND` | "system status", "diagnostics" | intent name |

**Search order is websites → applications → projects → folders → drives →
workspaces.**
Exact and alias matches are tried across *every* category before any fuzzy
matching, so a fuzzy website match can never overrule an exact application name.

When nothing matches, the intent stays `open_target` with type `UNKNOWN` and
the planner says *"I do not know what X is"* — more useful than a flat refusal.

### Websites

```yaml
websites:
  youtube:
    url: https://youtube.com
    aliases: [yt, you tube, videos]
  github:
    url: https://github.com
    aliases: [git hub, repos]
  gmail:
    url: https://mail.google.com
    aliases: [mail, email, my email]
  chatgpt:
    url: https://chat.openai.com
  stackoverflow: https://stackoverflow.com    # shorthand
```

All of these reach the same site:

```
open youtube            open browser to youtube      open youtube in browser
launch youtube          open browser in youtube      open youtube in chrome
go to youtube           open the website youtube     open youtube website
take me to youtube      please open yt for me        show me youtube
```

Unconfigured domains work too: *"open example.com"* and *"open example dot
com"* both become `https://example.com`. That rule is narrow on purpose — the
last word must be a known TLD, so *"open mail merge"* is not mistaken for a URL.

Website URLs are checked at startup against `security.allowed_url_schemes`, and
website names take part in duplicate-alias validation.

### Adding your own typed intent

Declare the type; the built-ins are known already:

```yaml
intents:
  - name: deploy
    type: run_command
    patterns: ["deploy {target}", "(ship|push) {target} to production"]
```

---

## The catalogue

Everything Jarvis can reach is data in `config/commands.yaml`. **Adding a
project, drive, website, folder, alias or workspace is a YAML edit — never a
Python change.**

| Section | Reaches | Example |
| --- | --- | --- |
| `applications` | Programs | *"open VS Code"* |
| `drives` | Disks and roots | *"open E drive"* |
| `folders` | Named folders | *"open downloads"* |
| `projects` | Code, declared or discovered | *"open sys"* |
| `websites` | URLs and searches | *"open youtube"*, *"play believer"* |
| `workspaces` | Groups of the above | *"start work"* |

### Projects: discovered, not declared

Point Jarvis at where your code lives and every folder becomes a project:

```yaml
projects_root: "E:\\"          # a single path, or a list of them
projects_default_app: vscode       # what a bare "open <project>" uses
projects_ignore: [".*", "node_modules", "venv", "dist", "build"]
```

Create `E:\repo\sys` and *"Jarvis open sys"* works immediately — no YAML.
Discovery is one level deep, skips files and anything matching `projects_ignore`,
and a missing root is silently ignored (an unplugged drive is not a config error).

Declared entries are layered **over** discovery, so an entry only adds what
discovery cannot know — and may omit `path` entirely:

```yaml
projects:
  sys:                                    # already found under projects_root
    display: Start Your Story
    aliases: ["start your story", "story", "academy"]
    default_app: vscode
    start: npm run dev
    port: 5173
    browser: http://localhost:5173
```

Now *"open sys"*, *"open start your story"*, *"open story"* and *"open academy"*
all reach `E:\repo\sys`.

Display names keep deliberate casing: a folder called `NextJS` stays `NextJS`,
while `frontend` is spoken as `Frontend`.

### Drives

```yaml
drives:
  e:
    display: E drive
    path: "E:\\"
    aliases: ["e", "e drive", "e directory", "drive e"]
  e_repo:
    display: E repo
    path: "E:\\"
    aliases: ["e repo", "repo", "my repo"]
```

*"open E drive"* → `E:\` and *"open E repo"* → `E:\repo`. One letter reaches two
places because each root is its own entry.

Fuzzy matching **requires the first letter to agree**, so *"open Z drive"* is
never quietly heard as *"E drive"*.

### Opening something in a chosen application

```
Jarvis open sys in VS Code          Jarvis open sys in PowerShell
Jarvis open sys in cmd              Jarvis open sys in Windows Terminal
Jarvis open sys in Explorer         Jarvis open sys with vscode
```

The parser extracts **two** slots — `target=sys`, `application=vscode` — rather
than treating the phrase as one string. How each application receives the folder
is configuration, not code:

```yaml
applications:
  vscode:
    exe: code.cmd
    open_with: arguments            # append the path (editors, Explorer)
  cmd:
    exe: cmd.exe
    open_with: working_directory    # launch *in* the folder (shells, terminals)
```

Naming an application Jarvis does not have is refused rather than silently
substituted — opening the wrong program is worse than saying so.

#### Several applications at once

```
Jarvis open sys in vscode and cmd
Jarvis open sys in vscode, cmd and powershell
```

The `application` slot is split on the spoken word **"and"** and one action is
planned per application, so *"open sys in vscode and cmd"* opens the same
project in both. This works generically for every `open X in Y` command —
websites, folders, drives and projects alike — with no per-feature code.

Only the word "and" is a reliable separator: normalisation strips punctuation
before parsing ever sees the text (a speech recogniser transcribes "and" as a
word, never as a literal comma, "&" or "+"), so those symbols are not
recognised in spoken commands even though `split_conjunction()` itself
understands them for non-voice callers. If any named application does not
resolve, the whole command is refused rather than opening only some of them.

### Websites, search and playback

```yaml
websites:
  youtube:
    display: YouTube
    url: https://youtube.com
    search_url: "https://www.youtube.com/results?search_query={query}"
    aliases: [yt, you tube, videos]
```

`search_url` is what enables searching; any site can have one.

| You say | Where it goes |
| --- | --- |
| `open youtube` | `https://youtube.com` |
| `play believer on youtube` | `.../results?search_query=believer` |
| `open youtube and play believer` | `.../results?search_query=believer` |
| `search youtube for laravel tutorial` | `.../results?search_query=laravel+tutorial` |
| `play shape of you` | the `defaults.website`, URL-encoded |
| `search google for python decorators` | `https://www.google.com/search?q=python+decorators` |

The query is URL-encoded into the template and the browser is pointed at the
finished URL. **No browser automation** — nothing clicks a microphone icon or
drives the page.

```yaml
defaults:
  website: youtube      # where a bare "play <something>" goes
```

### Workspaces

```yaml
workspaces:
  work:
    display: Work
    members: [sys, frontend]     # `members` and `projects` are the same key
    applications: [chrome]
    speak: "Starting your work environment."
    done_message: "Everything is up."
    aliases: [office, "work mode"]
```

### Adding things

| To add | Do this |
| --- | --- |
| A project | Create the folder under `projects_root` |
| A project alias | Add `aliases:` under that project's key |
| A drive | Add an entry to `drives:` |
| A website | Add `url:`, and `search_url:` if you want to search it |
| A folder | Add an entry to `folders:` |
| A workspace | Add an entry to `workspaces:` with `members:` |
| An application | Add `exe:` and pick an `open_with:` mode |
| A phrasing | Add a rule to `normalization.rewrites` |
| A whole new verb | Add an intent to `intents:` with a `type:` |

Run `python main.py --check` after any edit; it reports duplicates, unknown
references and unreachable paths before you ever speak to it.

---

## Assistant identity

The assistant's name, wake words and spoken lines are **entirely
configuration**. Renaming it is one block in `config/settings.yaml`:

```yaml
assistant:
  display_name: Jarvis
  wake_words:
    - jarvis
    - hey jarvis
    - hello jarvis
  greeting:
    startup: "{name} is online."
    shutdown: "Goodbye."
```

Change `display_name` to `Friday` (and the wake words to match) and it
immediately answers to Friday, displays Friday, speaks Friday, and names its
own Windows startup launcher `Friday.cmd` — **with no Python change**.

`wake_words` is optional. Omit it and the display name becomes the wake word,
so this alone is a complete rename:

```yaml
assistant:
  display_name: Athena
```

`{name}` is substituted into any spoken line, so greetings follow the rename
too. Wake words may be phrases (`hey friday`), and the longest matching phrase
is stripped whole. `hey`, `hello` and `hi` are default prefixes, so a bare
display name still answers to "hello Athena".

**Not renamed, by design:** package names, modules, folders, the `jarvis`
logger namespace and the `JarvisError` exception hierarchy. Those are code
identity, not assistant identity. A test (`tests/test_identity.py`) parses
every runtime module with `ast` and fails if any string literal outside a
docstring carries an assistant name.

| Setting | Meaning |
| --- | --- |
| `display_name` | The name shown, spoken and used for the launcher (`name:` also accepted) |
| `wake_words` | Words or phrases that summon it; defaults to the display name |
| `greeting.startup` / `greeting.shutdown` | Spoken at start and exit; a flat `greeting:` string still works |
| `acknowledgement` | Reply to a bare wake word |
| `exit_phrases` | What ends the session |

---

## Spoken feedback

Every command ends with the assistant saying what happened, and **one module
decides the words**. Action handlers never speak; they return results and
optionally tag one with something worth saying.

```
Voice → Parser → Planner → Executor → ExecutionReport
                                            │
                                    FeedbackComposer      core/feedback.py
                                            │
                                         Speaker
```

| You say | Jarvis says |
| --- | --- |
| `open youtube` | *YouTube has been opened.* |
| `open browser in youtube` | *YouTube has been opened.* |
| `open VS Code` | *VS Code has been opened.* |
| `open downloads` | *Downloads folder has been opened.* |
| `open backend` | *Backend project has been opened.* |
| `start backend workspace` | *Backend workspace is ready.* |
| `open terminal` | *Terminal is open.* |
| `run tests` | *Running tests for assistant.* → *Tests completed successfully.* |
| `system status` | *CPU at 15 percent. Memory at 78 percent…* |
| `diagnostics` | *All systems check out. I have 3 projects…* |

On failure:

> *Sorry, I couldn't open YouTube.*
> *Sorry, I couldn't start the Backend workspace.*
> *Sorry, I couldn't execute that command.*

On a command it never understood:

> *Sorry, I don't know how to open quantum computer yet.*

### How the wording is chosen

Most specific wins:

1. **A handler's `spoken` message** — it learned something real, like a git
   branch or a test tally. This is the "reuse a meaningful message" rule.
2. **The plan's message**, set by the planner, which knows the intent and its
   target (`"Backend workspace is ready."`).
3. **A template** matched by intent *name*, then by intent *type*.
4. **The generic default** (`"Done."` / `"Sorry, I couldn't execute that command."`).

A seven-step workspace plan therefore produces **one** sentence, not seven —
and one failed step produces one apology, not seven.

### Configuring the wording

Sensible defaults ship in code, so this works with no configuration. Override
or extend any of it in `settings.yaml`; placeholders are `{target}`,
`{command}`, `{intent}` and `{reason}`:

```yaml
feedback:
  enabled: true
  unknown: "Sorry, I don't know how to {command} yet."
  success:
    default: "Done."
    open_folder: "{target} folder has been opened."   # by intent type
    run_tests: "Tests completed successfully."        # by intent name (wins)
  failure:
    default: "Sorry, I couldn't execute that command."
    open_website: "Sorry, I couldn't open {target}."
```

`{target}` renders the **display name**, so a config key spells nicely:

```yaml
applications:
  vscode:
    display: VS Code      # optional; defaults to a title-cased key
websites:
  youtube:
    display: YouTube
```

### Rules the design enforces

- **Handlers never speak.** `tests/test_feedback.py` greps `actions/` and fails
  if any handler except the `speak` action calls `speaker.say`.
- **The execution engine never speaks.** It logs failures; the assistant
  reports them. Its only spoken line is the confirmation *question* before a
  destructive action.
- **Plans that only talk answer themselves.** `hello` and *"what did I just
  run?"* are all-`SPEAK` plans, so no "Done." is appended.
- **Speech still goes through the configured speaker**, so barge-in
  (`speech.interrupt_on_speech`) applies to feedback too.

Set `feedback.enabled: false` to silence it entirely.

---

## Desktop polish

### Audio cues

A beep before the greeting tells you the microphone is live without looking at
the terminal; a short blip or buzz after each command tells you how it went.
Every cue falls back to a synthesised tone, so there is nothing to download.

```yaml
sounds:
  enabled: true
  startup: true
  success: true
  error: true
  startup_file: null    # optional path to your own .wav
  success_file: null
  error_file: null
```

Cues play asynchronously and any audio failure is swallowed — a missing sound
card must never stop a command from running.

### Talking over Jarvis

Start speaking while it is talking and playback stops immediately:

```yaml
speech:
  interrupt_on_speech: true
  interrupt_sensitivity: 2.0   # multiples of the ambient noise floor
```

**Off by default, deliberately.** Without acoustic echo cancellation the
microphone hears Jarvis through the speakers, so on laptop speakers it will
interrupt *itself* and cut every reply short. On headphones it works well.
Raise `interrupt_sensitivity` if it triggers too eagerly.

Mechanically this is a `Speaker` decorator: `InterruptibleSpeaker` runs the
real speaker on a worker thread and calls its `stop()` when the monitor reports
speech. Because it only uses `say()`/`stop()`, it will work unchanged with
Piper — `PiperSpeaker.stop()` purges async playback, `Pyttsx3Speaker.stop()`
aborts the utterance.

### Command history

Every executed command is appended to `logs/history.jsonl`:

```json
{"time": "2026-07-31T16:51:46+00:00", "command": "open downloads", "success": true, "intent": "open_target", "duration": 0.05, "detail": ""}
```

One JSON object per line: append-only, crash-safe, and streamable later as AI
memory. Corrupt lines are skipped rather than raised, and a history that cannot
be written is logged and ignored.

Two commands read it, with no model involved:

| Say | Result |
| --- | --- |
| `Jarvis repeat last command` | Re-runs the previous command |
| `Jarvis what did I just run?` | *"You last ran open downloads at 16:51 successfully."* |
| `Jarvis what have I run?` | The last three commands |

Meta commands are never recorded, so "repeat" can never repeat itself.
Repeating lives in `Assistant` rather than the planner because it re-enters the
pipeline — it is control flow, not a plan.

### Project aliases

Several spoken names for one project:

```yaml
projects:
  academy:
    path: "E:\\"
    aliases: [backend, api, laravel]
```

`Jarvis open backend`, `Jarvis open api` and `Jarvis open laravel` all reach it.
Lookup is exact → space-collapsed (`"back end"` → `backend`) → fuzzy. Aliases
must be unique across projects, folders and applications; a duplicate is a
**startup error**, because otherwise one of them would silently become
unreachable.

### Workspace groups

Start several projects with one phrase:

```yaml
workspaces:
  work: [backend, frontend]        # shorthand
```

```yaml
workspaces:
  work:                            # full form
    speak: "Starting your work environment."
    applications: [chrome]
    projects: [backend, frontend]
    done_message: "Everything is up."
    aliases: ["work mode"]
```

`Jarvis start work` gives every project in the group the same seven-step
bring-up a single project gets. `start {target}` resolves to a group first,
then a project, so one phrasing covers both. (`routines:` is still accepted as
the section name. Note this is *not* `workspace:` in `settings.yaml`, which
controls the bring-up **steps** for one project.)

### Self diagnostics

`Jarvis diagnostics` speaks a short summary and logs the full table:

```
ok    Microphone: 24 device(s), using the default
ok    Speaker: piper, model en_US-amy-medium.onnx
ok    Speech engine: whisper, model=base.en, device=cpu, compute_type=int8
ok    Voice engine: piper
ok    Wake word: openWakeWord, model(s): hey_jarvis
ok    Ollama: reachable, model qwen3:4b loaded
ok    Memory: 12 conversation(s), 3 note(s), 1 fact(s), 96 KB
ok    Learning: 2 learned (1 application(s), 0 project(s), 1 folder(s), 0 website(s), 0 command(s))
ok    Configuration: valid, 3 warning(s)
ok    Projects: 3 configured
ok    Workspaces: 2 configured
ok    Applications: 6 configured
ok    Background processes: 0 running
```

(A machine without Piper/Whisper/openWakeWord installed reports the
automatic fallback instead — `speech_recognition/google`, `pyttsx3`,
`text` — never a failure; see [Offline voice pipeline](#offline-voice-pipeline-phase-3).)

> *"All systems check out. I have 3 projects, 2 workspaces, 6 applications."*

Devices are inspected, never opened, so running diagnostics cannot steal the
microphone from the listener. With the offline engines configured, "Speech
engine" and "Wake word" verify the package actually imports (`faster-whisper`,
`openwakeword`) rather than just echoing the configured name, and "Speaker"
checks that a configured Piper voice model *file* and the Piper *executable*
both actually resolve on disk — a missing model reads
`voice model not found: ...`, not a crash the next time something is spoken.
The dashboard's Diagnostics page shows the same checks live.

### Graceful shutdown

`Jarvis goodbye`, `Jarvis exit` and `Jarvis stop listening` all: say
*"Goodbye."*, finish speaking, release the microphone, stop background
processes and exit **0**. Ctrl+C does the same.

```yaml
execution:
  stop_processes_on_exit: true   # false leaves your dev servers running
```

### Start with Windows

Off by default. A `Jarvis.cmd` launcher is written to your Startup folder — a
batch file rather than a `.lnk`, so no COM dependency is needed.

```yaml
windows:
  start_with_windows: false
  start_minimized: true          # pythonw.exe, so no console window appears
```

The setting is synced at every launch, or applied once with:

```powershell
python main.py --install-startup
python main.py --uninstall-startup
```

Only the file Jarvis created is ever removed — a launcher of the same name that
Jarvis did not write is left alone.

---

## Reminders

*"Jarvis, remind me to drink water every hour."* Reminders recur on their own
schedule — they are not command history — so they fire from inside the
assistant's own loop, not from something you said just now.

```
Jarvis remind me to drink water every hour
Jarvis remind me every 30 minutes to stretch
Jarvis set a reminder to check the build every day
```

The `interval` slot is parsed by a small, deterministic table — no guessing —
and understands a bare unit (`hour`), a counted unit (`2 hours`, `ten
minutes`), and `half an hour` / `half a day`. Anything it does not recognise
is refused with *"I did not understand that interval. Try 'every hour' or
'every 30 minutes'."* rather than silently guessing.

### The lifecycle

```
create (voice)
    │
    ▼
due_at reached  ──(Assistant polls once per loop tick)──▶  spoken, awaiting "yes"
    │                                                              │
    │ acknowledged ("yes", via voice)                              │ unacknowledged
    ▼                                                              ▼
due_at = now + interval                                spoken again after retry_after_seconds
```

An unacknowledged reminder nags again every `retry_after_seconds` — 15 minutes
by default — until you answer it, at which point it reschedules itself from
the moment you said "yes", not from when it first fired.

| Say | Result |
| --- | --- |
| `Jarvis remind me to drink water every hour` | *"Okay, I will remind you to drink water every 1 hour."* |
| *(later, unprompted)* | *"Time to drink water."* |
| `Jarvis yes` | *"Got it. I'll remind you again in 1 hour."* |
| `Jarvis what are my reminders?` | *"You have 1 reminder: drink water every 1 hour, next in 45 minutes."* |
| `Jarvis cancel my water reminder` | *"Okay, I won't remind you to drink water anymore."* |

Naming which reminder ("cancel my **water** reminder", "yes **to drinking
water**") matches by substring against the reminder's message. Say nothing
specific and it falls back to the one active reminder if there is exactly one,
or acknowledges everything currently waiting on you if several are.

### Firing is not a spoken command

Every other action handler is triggered by something you said and reports its
outcome through the shared feedback funnel. A reminder firing is the one
deliberate exception: nobody spoke, so there is no `Action` to attach a
`spoken` message to. `Assistant._check_reminders` polls once per loop tick,
before the blocking listen call, and speaks directly — the only place outside
`actions/speech.py` allowed to do so.

### Configuration

```yaml
# settings.yaml
reminders:
  enabled: true
  retry_after_seconds: 900     # 15 minutes
  max_active: 50
```

Persistence follows the same pattern as command history: a
`ReminderStore` protocol with `Null` (no side effects, used by `--dry-run`),
`InMemory` (tests) and `Json` (production, `logs/reminders.json`,
crash-safe atomic writes) implementations, chosen by
`create_reminder_store()`.

---

## Desktop app, API and dashboard

Phase 2B adds a desktop counterpart to the CLI. `main.py` is untouched -
still the voice/console/one-shot entry point - and none of the pipeline
(`core/`, `actions/`, `speech/`) changed; this only adds more consumers
around it.

```powershell
python friday_app.py            # tray icon, dashboard window, API server
python friday_app.py --debug    # console stays visible, window starts shown
python friday_app.py --install-startup    # start the tray app at sign-in
```

**Tray menu**: Open Dashboard, Reload configuration, Exit. Console is hidden
in normal mode (`desktop/console.py`) and left alone under `--debug`. "Start
with Windows" reuses the same `utils/startup.py::StartupIntegration` the CLI
already had — `--install-startup` just points the launcher at
`friday_app.py` instead of `main.py`.

### The local API

`api/app.py::create_app()` serves a FastAPI backend at `http://127.0.0.1:8756`
(`--port` to change it). The dashboard talks to it exclusively — it never
touches `data/friday.db` directly. Interactive docs at `/api/docs`.

| Prefix | Covers |
| --- | --- |
| `/api/home` | Status snapshot: engines, CPU/RAM, recent commands, upcoming reminders |
| `/api/applications`, `/folders`, `/projects`, `/websites`, `/workspaces`, `/drives` | `GET`, `GET/{key}`, `PUT/{key}`, `DELETE/{key}`, `PATCH /{key}/enabled` — one generic router (`api/routers/catalog.py`) for all six |
| `/api/commands` | Custom intent definitions |
| `/api/settings/{section}` | Any `settings.yaml` section; `POST /export`, `POST /import` for YAML backup |
| `/api/assistant` | Name, wake words, greetings; `/running` reports the voice loop's state; `POST /command` runs a typed command through the same pipeline speech uses |
| `/api/reminders` | Create, list, acknowledge, delete |
| `/api/history` | `GET` recent, `GET /search?q=` |
| `/api/diagnostics` | Microphone, speaker, database, configuration, projects, applications, reminder engine |

Every mutation goes through `ConfigService`, which reloads `AppConfig`
immediately — an invalid edit (a folder with no `path`) is rejected with
`400`, same message `ConfigurationError` would give the CLI.

### The dashboard

`dashboard/` is a Vite + React + TypeScript + Tailwind app, hosted in the
tray app's pywebview window (or any browser, pointed at
`http://127.0.0.1:8756`). It talks to the local API exclusively — never to
SQLite.

```powershell
cd dashboard
npm install
npm run dev      # http://localhost:5173, proxies /api to the FastAPI server
npm run build    # -> dashboard/dist, served by the API at "/"
npm run test     # Vitest + Testing Library
npm run lint      # oxlint
```

| Section | What it does |
| --- | --- |
| Home | Animated AI orb reflecting the assistant's real state (idle/listening/thinking/executing/speaking/offline, polled from `/api/home`), a command box for typing commands instead of speaking them, engine cards, CPU/memory gauges, command timeline, reminder countdowns, subsystem status |
| Assistant | Name, wake words, greetings, speech/voice engine, start-with-Windows |
| Projects / Applications / Folders / Websites / Workspaces | Add/edit/delete/enable/search — one generic `CatalogPage` component per kind, mirroring the API's generic catalog router |
| Commands | Custom intent patterns |
| Reminders | Create (hourly/daily/weekly/custom), acknowledge, delete |
| History | Recent commands, searchable |
| Diagnostics | Live health checks, re-runnable |
| Settings | Every `settings.yaml` section, plus YAML export/import |

**Projects note**: only *declared* projects (added here or in the original
YAML) are listed and editable — projects *discovered* by scanning
`projects_root` are computed live on every reload and have no database row
to edit, same as before Phase 2A.

Routing uses `HashRouter`: the dashboard is served as static files with no
server-side routing, so a path-based history would 404 on refresh.

### Visual language (v1.0)

The dashboard is meant to read as an AI operating system, not a monitoring
console. The rules that keep it there:

- **Dark navy, not black.** `--bg-base: #070b16`; the blue underneath is what
  makes cyan and violet accents read as a HUD rather than neon on a void.
  Defined once in `index.css` and referenced everywhere, including
  pywebview's `background_color` so there is no white flash on open.
- **Thin type.** Body weight 350, headings `.display` at 300 with negative
  tracking, HUD labels `.label-hud` at 10-11 px, uppercase, widely tracked.
- **Every circle is real data.** The `Gauge` component is bound only to live
  CPU and memory, and shows `—` rather than a fake `0%` when the API is
  unreachable. There are no decorative charts and no sparklines anywhere.
- **Layered depth.** Hairline HUD grid, then a slow `.aurora` gradient wash,
  then a state-tinted bloom behind the orb — three flat layers rather than
  one busy one.
- **CSS for anything continuous, Framer Motion for anything one-shot.** The
  orb, the waveform, the aurora and the live dots are CSS keyframes on
  transform/opacity/filter, so they stay on the compositor in a process that
  runs all day. Framer Motion drives entrances, the sidebar collapse, the
  sliding nav indicator and page transitions.
- **`prefers-reduced-motion` is honoured** globally — all of it stops.

The `Orb` has six states (`idle`, `listening`, `thinking`, `executing`,
`speaking`, `offline`) - see `core.models.AssistantState`. Every one of them
is set by `Assistant` itself at the pipeline's existing stage boundaries
(before/after planning, executing, speaking - see `core/assistant.py`), read
by `/api/home` and polled by `useHomeStatus` (`dashboard/src/hooks`) every
700 ms while the window is visible. None of it is a client-side guess or a
timer cycling through states for show.

Two things worth knowing about the honesty of this:

- **`listening` covers both "waiting for the wake word" and "capturing your
  command"** as one state. `Listener.listen()` is a single blocking call for
  every speech engine, so the two are not separable without changing that
  protocol - documented in `AssistantState.LISTENING`'s own docstring rather
  than glossed over. The waveform ring around the orb (Google Voice
  Search-style) shows for the whole of it.
- **The microphone waveform belongs to `listening` alone.** It is driven by
  the real input amplitude - `useMicLevel` (`dashboard/src/hooks`) taps the
  mic through a Web Audio `AnalyserNode` and reports RMS per animation
  frame, so the bars track your actual voice and go flat the instant
  recording stops. The stream is opened only while listening and released
  immediately afterwards, so the OS recording indicator matches what Friday
  is really doing. Speaking has its own, deliberately different visual
  (expanding rings plus a fast core pulse) - reusing the bar waveform there
  made Friday look like it was still recording while it was talking. When
  the WebView denies microphone access, `supported` goes false and the bars
  fall back to the old synthetic pulse rather than disappearing.
- **Animation pauses when the window is hidden** - `useHomeStatus` also
  stops polling entirely, via the standard Page Visibility API
  (`document.hidden`/`visibilitychange`, which the Edge WebView2 backend
  pywebview uses on Windows supports same as any browser tab), not a custom
  window-state channel.

A short confirmation beep (`SoundEvent.WAKE`, `sounds.wake` /
`sounds.wake_file` in Settings) plays the instant the wake word is heard,
through the same `SoundPlayer` startup/success/error cues already use -
before the command is captured, matching "wake word → beep → start
listening."

### Building `Friday.exe`

```powershell
pip install pyinstaller
python build.py
```

Produces `dist/Friday/Friday.exe` — windowed, no console. `build.py` builds
the dashboard, regenerates the icon and version resource, then runs
PyInstaller, in that order. Without a dashboard build, the API still serves a
placeholder page at `/` linking to `/api/docs`.

See [Building a release](#building-a-release-v10) for the installer and for
where an installed build keeps its data.

---

## Configuration validation

Configuration is validated at startup and by `--check`. **Errors** mean a
command is guaranteed to misbehave, so startup stops. **Warnings** mean
something may not work *yet* — a project you have not cloned, an application
you have not installed — and are summarised in one line.

```
$ python main.py --config-dir broken/

Configuration errors (these must be fixed):
  x  commands.yaml:projects.other: the name 'api' is already used by commands.yaml:projects.academy
      -> Rename one of them, or the assistant will only ever reach the first.
  x  commands.yaml:projects.other: browser URL uses the 'file' scheme, which is not allowed
      -> Allowed schemes: http, https.
  x  commands.yaml:workspaces.work: unknown project 'ghost_project'
      -> Known projects: academy, other
  x  settings.yaml:workspace.editor: unknown application 'vscode'
      -> It must match a key under applications in commands.yaml.

Fix the errors above, or run --check for the full report.
```

Exit code 2, and never a stack trace.

| Checked | Severity |
| --- | --- |
| Malformed YAML, missing required keys, wrong types | error (at load) |
| Duplicate alias across projects/folders/applications | error |
| Workspace group naming an unknown project or application | error |
| Browser URL with a disallowed scheme, or malformed | error |
| `start`/`test_command` whose executable is not allow-listed | error |
| Port outside 1–65535 | error |
| Unknown `defaults.project` or `workspace.editor` | error |
| Project or folder path missing on disk | warning |
| Application executable not found | warning |
| Empty workspace group, duplicate intent pattern | warning |
| `allow_unlisted_commands` on, or no path roots | warning |

Run `python main.py --check` for the full report; it exits 0 when there are no
errors.

---

## Architecture

```
Microphone
    ↓
Speech Recognition        speech/listen.py      Listener protocol
    ↓
Wake Word Detection       speech/wakeword.py    WakeWordDetector protocol
    ↓
Intent Parser             core/parser.py        transcript  → Intent
    ↓
Planner                   core/planner.py       Intent      → Plan (list[Action])
    ↓
Execution Engine          core/executor.py      Plan        → ExecutionReport
    ↓ (via core/dispatcher.py)
Action Handlers           actions/*.py          the only code that touches the OS
    ↓
Text To Speech            speech/speak.py       Speaker protocol
```

Three rules hold the design together:

1. **The planner never executes anything.** It is a pure function of
   `(Intent, AppConfig)` and returns data. That is why an LLM can replace it
   without any change to the execution engine.
2. **The execution engine never sees raw speech.** Its only input is a list of
   validated `Action` objects whose `action_type` is a member of a fixed enum,
   and the dispatcher refuses anything without a registered handler.
3. **Every collaborator is a protocol.** `Listener`, `Speaker`,
   `WakeWordDetector`, `Parser`, `Planner`, `ActionHandler` and
   `ConfirmationProvider` are `typing.Protocol`s, constructed in exactly one
   place — `main.py::build_assistant`. Swapping an implementation is one line
   there, or one value in `settings.yaml`.

### Core types

| Type | Meaning |
| --- | --- |
| `IntentType` | The typed classification: `OPEN_WEBSITE`, `GIT_COMMAND`, … |
| `Intent` | name + type + captured slots + confidence |
| `Action` | action type, parameters, description, `requires_confirmation`, `critical` |
| `Plan` | an immutable, ordered tuple of actions plus its `source` (`rule_based` / `llm`) |
| `ActionResult` | `success`, `message`, `duration`, `exception`, `data`, plus optional `spoken_success`/`spoken_failure` |
| `ExecutionReport` | all results for a plan, plus `aborted` and total duration |

---

## Folder structure

```
jarvis/
├── main.py                  Composition root + CLI (the only place `new` happens)
├── docs/
│   ├── USER_MANUAL.md       Everything about using Friday, assumes no prior knowledge
│   └── INSTALLATION.md      Installing from scratch, from source or the packaged app
├── config/
│   ├── settings.yaml        Engines, logging, security, execution policy
│   └── commands.yaml        Applications, folders, projects, routines, intents
├── core/
│   ├── models.py            Domain types + exception hierarchy (imports nothing)
│   ├── normalizer.py        Many phrasings → one canonical command
│   ├── catalog.py           Spoken target → typed catalogue entry (incl. drives)
│   ├── parser.py            Transcript → typed Intent
│   ├── planner.py           Intent → Plan (rule based + fallback composition)
│   ├── capabilities.py      LLM capability registry - the prompt/validator's only source
│   ├── dispatcher.py        ActionType → handler registry, ExecutionContext
│   ├── executor.py          Runs plans, times them, confirms, never crashes
│   ├── assistant.py         The listen → understand → act loop
│   ├── feedback.py          The one place spoken outcomes are phrased
│   ├── status.py            Console panel + progress (kept out of the loop)
│   ├── history.py           Command history (SQLite-backed; JSONL kept for --dry-run)
│   ├── reminders.py         Recurring reminders: intervals, storage, lifecycle
│   ├── memory.py            MemoryService + ContextService - notes, facts, conversations, recency
│   ├── learning.py          LearningService - unknown → search → ask → remember
│   ├── branding.py          Version, publisher, generated app icon, About text
│   ├── engines.py           Resolves configured speech/tts/wake-word engines to what can run
│   ├── config_service.py    SQLite-backed configuration: migrate, read, mutate, export
│   ├── validation.py        Startup config checks with friendly errors
│   └── logger.py            Rotating file + console handlers
├── db/
│   ├── schema.py            Table definitions (DDL only)
│   ├── connection.py        SQLite connection + schema bootstrap
│   ├── repositories.py      Parameterized CRUD, no business logic
│   └── migration.py         One-time YAML → SQLite import
├── api/                     Local FastAPI backend (2B) - see below
│   ├── app.py               create_app(state) -> FastAPI, mounts every router
│   ├── state.py             AppState: config_service, history, reminders
│   ├── schemas.py           Pydantic request/response models
│   └── routers/             One router per resource; catalog.py is generic
├── desktop/                 Tray + dashboard window runtime (2B) - see below
│   ├── app.py                run_desktop(): the Friday.exe composition root
│   ├── tray.py                pystray icon, menu, notifications
│   ├── window.py               pywebview window + remembered geometry
│   ├── single_instance.py      Named-mutex guard: one Friday at a time
│   └── console.py              Hide/show the console window
├── friday_app.py            Desktop entry point (built into Friday.exe)
├── Friday.spec              PyInstaller build spec
├── build.py                 Release build: dashboard → icon → version → exe
├── installer.iss            Inno Setup script → dist/FridaySetup.exe
├── assets/                  friday.ico, generated from core/branding.py
├── dashboard/                React + TypeScript + Tailwind dashboard (2C)
│   ├── src/pages/             One page per dashboard section
│   ├── src/components/         Layout, Orb, Card, Gauge, generic CatalogPage
│   ├── src/hooks/               useHomeStatus (visibility-gated polling), useMicLevel (live mic amplitude)
│   └── src/api/                 Typed fetch client (client.ts, types.ts)
├── speech/
│   ├── listen.py            SpeechRecognition / faster-whisper / openWakeWord gate / console
│   ├── speak.py             pyttsx3 / Piper / console / interruptible wrapper
│   ├── sounds.py            Startup / success / error / wake cues
│   ├── barge_in.py          Microphone energy monitor for interruption
│   └── wakeword.py          Fuzzy text detection / always-on / openWakeWord pass-through
├── actions/
│   ├── apps.py              Launch & close applications, system status
│   ├── folders.py           Explorer / editor, path authorisation
│   ├── terminal.py          Terminals, commands, tests + CommandValidator
│   ├── workspace.py         Port readiness polling
│   ├── git.py               git status / pull
│   ├── browser.py           URL validation and launching
│   ├── diagnostics.py       Self test of devices, engines and configuration
│   ├── reminders.py         Create / cancel / list / acknowledge reminders
│   ├── memory.py            Remember / forget / list notes
│   └── speech.py            The `speak` action
├── llm/
│   ├── planner.py           LLMPlanner + registry-driven prompt + strict JSON→Action validation
│   └── ollama.py            Ollama HTTP client: session reuse, retry, availability probe
├── utils/
│   ├── config.py            YAML → frozen dataclasses, strict validation
│   ├── startup.py           Optional Windows Startup launcher
│   └── helpers.py           Text, paths, port polling, timing, process registry
├── data/                    friday.db - the runtime datastore (SQLite)
├── logs/                    assistant.log, error.log
├── tests/                   1037 unit and end-to-end tests (Python; dashboard/src has its own 37, via Vitest)
├── requirements.txt
├── requirements-dev.txt
├── pyproject.toml           black / ruff / mypy / pytest configuration
└── README.md
```

> **Files beyond the original specification**, each with one reason to exist:
> `core/parser.py` (the pipeline has an Intent Parser stage, and the spec asks
> for parser tests), `actions/speech.py` and `actions/diagnostics.py` (actions
> need handlers, and handlers belong in `actions/`), `core/status.py`
> (presentation does not belong in the orchestrator), `core/history.py`,
> `core/validation.py`, `speech/sounds.py`, `speech/barge_in.py` and
> `utils/startup.py`.

---

## Configuration

Nothing is hardcoded. Paths, executables, phrases, engines and policy all live
in configuration. Relative paths resolve against the project root; `%ENV%`,
`$ENV` and `~` are expanded.

### SQLite is the runtime datastore

**Since Phase 2A, `data/friday.db` — not `config/*.yaml` — is what the
assistant actually reads and writes at runtime.** The YAML files below are
still the format everything is *described* in, and still the format used
for first-time setup, backup and import/export, but nothing reads them
directly once the database exists:

```powershell
python main.py --check                          # first run: migrates config/ into data/friday.db
python main.py --db-path D:\jarvis.db --check    # use a different database
```

`core/config_service.py::ConfigService` owns the database: it migrates YAML
into SQLite once (idempotent — a database that already has data is never
re-migrated), rebuilds the same `AppConfig` every other module already
depends on, and exposes `upsert_catalog_entry` / `delete_catalog_entry` /
`upsert_command` / `set_settings_section` / `export_to_yaml` /
`import_from_yaml` as the one place anything (CLI, dashboard) mutates
configuration. Every mutation reloads `AppConfig` immediately — nothing
else in the codebase changed: the planner, parser and executor still just
see an `AppConfig`, unaware of where it came from.

`config/settings.yaml` and `config/commands.yaml` are used once, to populate
`data/friday.db` the first time it is created. Edit through the database (or
the dashboard) after that; a YAML edit post-migration is inert until
explicitly re-imported:

```python
from core.config_service import ConfigService
service = ConfigService()
service.export_to_yaml(service.config_dir)   # back up the live config to YAML
service.import_from_yaml(service.config_dir) # overwrite the database from YAML
```

### `commands.yaml` — what exists on this machine

```yaml
applications:
  vscode:
    exe: code.cmd                 # absolute path, or found on PATH / search_paths
    aliases: ["vs code", "code", "editor"]
    process_name: Code.exe        # used when closing the app
    search_paths:
      - "%LOCALAPPDATA%\\Programs\\Microsoft VS Code\\bin"

folders:
  downloads:
    path: "%USERPROFILE%\\Downloads"
    aliases: ["download folder"]

projects:
  backend:
    path: "D:\\Projects\\Backend"
    start: npm run dev            # executable must be in security.allowed_commands
    port: 8000                    # polled until it answers — no fixed sleeps
    browser: http://localhost:8000
    test_command: npm test
    aliases: ["back end", "api"]

defaults:
  project: backend                # used by a bare "jarvis git status"

routines:                         # "jarvis start work"
  work:
    speak: "Starting your work environment."
    applications: [chrome]
    projects: [backend, frontend]
    done_message: "Everything is up."

intents:
  - name: start_workspace
    patterns:
      - "start {target} workspace"
      - "boot {target}"
```

`aliases` exist because speech recognisers do not produce your folder names.
Lookup is exact → space-collapsed (`"back end"` → `backend`) → fuzzy, so
`api`, `Back End` and `backend` all resolve to the same project.

### `settings.yaml` — how it behaves

`commands.yaml` also holds `websites:` (see
[Understanding commands](#understanding-commands)), `workspaces:`,
`normalization:`, `defaults:` and `intents:`.

| Section | Controls |
| --- | --- |
| `speech` | Engine, recogniser backend, microphone tuning, interruption, Whisper model |
| `tts` | Engine, rate, volume, voice, Piper binary and model |
| `wake_word` | Engine, wake words, fuzzy threshold, whether it is required |
| `sounds` | Startup / success / error cues and optional `.wav` files |
| `logging` | Directory, levels, rotation size and backup count |
| `security` | Command allow list, URL schemes, path roots, confirmation policy |
| `execution` | Stop-on-failure, timeouts, port polling, process cleanup on exit |
| `workspace` | Which steps a single project's bring-up performs |
| `reminders` | Enabled, how soon an unacknowledged reminder nags again, how many stay active |
| `learning` | Enabled, extra folders to search when teaching an unknown target |
| `windows` | Start with Windows, start minimised |
| `assistant` | Name, greeting, farewell, error phrasing, exit phrases |

Configuration errors are fatal **at startup**, with the offending key named:

```
Configuration error: commands.yaml:projects.backend: 'path' is required
```

---

## Command reference

| Say | Intent | What happens |
| --- | --- | --- |
| `Jarvis open VS Code` | `OPEN_APPLICATION` | Launches the application |
| `Jarvis open downloads` | `OPEN_FOLDER` | Opens the folder in Explorer |
| `Jarvis open backend` | `OPEN_PROJECT` | Opens the project in the editor |
| `Jarvis open youtube` | `OPEN_WEBSITE` | Opens the configured URL |
| `Jarvis go to github` | `OPEN_WEBSITE` | Same, via a verb synonym |
| `Jarvis open E drive` | `OPEN_DRIVE` | Opens the configured root in Explorer |
| `Jarvis open sys` | `OPEN_PROJECT` | Opens a discovered project |
| `Jarvis open sys in cmd` | `OPEN_PROJECT` | Opens it *in* that application |
| `Jarvis play believer on youtube` | `OPEN_WEBSITE` | Opens the search URL |
| `Jarvis search youtube for laravel` | `OPEN_WEBSITE` | Opens the search URL |
| `Jarvis start backend workspace` | `start_workspace` | Full 7-step bring-up |
| `Jarvis start frontend workspace` | `start_workspace` | Same, for the frontend |
| `Jarvis start work` | `routine` | Runs the `work` routine |
| `Jarvis git status` | `git_status` | Branch + uncommitted change count |
| `Jarvis git pull` | `git_pull` | Fast-forward pull (asks first) |
| `Jarvis run tests` | `run_tests` | Runs `test_command`, speaks the verdict |
| `Jarvis open terminal` | `open_terminal` | Windows Terminal or PowerShell |
| `Jarvis open PowerShell` | `open_target` | Launches PowerShell |
| `Jarvis close chrome` | `close_application` | Terminates it (asks first) |
| `Jarvis system status` | `system_status` | CPU, memory, disk |
| `Jarvis diagnostics` | `diagnostics` | Devices, engines, configuration health |
| `Jarvis repeat last command` | `repeat_last` | Re-runs the previous command |
| `Jarvis what did I just run?` | `last_command` | Reads the last entry of history |
| `Jarvis what have I run?` | `recent_commands` | The last three commands |
| `Jarvis open sys in vscode and cmd` | `OPEN_PROJECT` | Opens the project in *both* applications |
| `Jarvis remind me to drink water every hour` | `create_reminder` | Creates a recurring reminder |
| `Jarvis cancel my water reminder` | `cancel_reminder` | Cancels it |
| `Jarvis what are my reminders?` | `list_reminders` | Reads back every active reminder |
| `Jarvis yes` | `acknowledge_reminder` | Clears a reminder that is waiting on you |
| `Jarvis remember my VPS IP is 1.2.3.4` | `remember_note` | Saves a free-text note |
| `Jarvis forget my VPS IP` | `forget_note` | Deletes the matching note |
| `Jarvis what do you remember?` | `list_notes` | Reads back every saved note |
| `Jarvis what did I do today?` | `activity_today` | Summarizes today's conversation history |
| `Jarvis what did I do yesterday?` | `activity_yesterday` | Same, for yesterday |
| `Jarvis what project did I open yesterday?` | `recent_projects_query` | Reads back recent project/application context |
| `Jarvis goodbye` / `exit` / `stop listening` | — | Shuts down cleanly, exit 0 |

When several patterns match, the **most specific** wins: `open terminal` beats
`open {target}`. Fixed phrases also match fuzzily, so a mis-heard
*"get status"* still reaches `git_status`.

---

## Example execution flow

```
$ python main.py --command "start backend workspace" --dry-run

INFO  jarvis.assistant  Heard: 'start backend workspace'
INFO  jarvis.assistant  Intent: start_workspace (confidence 0.95) slots={'target': 'backend'}
INFO  jarvis.planner    Planned 7 action(s) for intent start_workspace
INFO  jarvis.executor   Executing plan for intent 'start_workspace' (7 actions, source=rule_based)
INFO  jarvis.executor   [1/7] open_application | Open vscode
INFO  jarvis.executor   [2/7] open_folder      | Open folder D:\Projects\Backend in vscode
INFO  jarvis.executor   [3/7] open_terminal    | Open a terminal at D:\Projects\Backend
INFO  jarvis.executor   [4/7] run_command      | Run 'npm run dev' in D:\Projects\Backend
INFO  jarvis.executor   [5/7] wait_for_port    | Wait for port 8000 to accept connections
INFO  jarvis.executor   [6/7] open_browser     | Open http://localhost:8000 in the browser
INFO  jarvis.executor   [7/7] speak            | Say: back end workspace is ready.
INFO  jarvis.executor   Plan finished in 4.21 s (7 ok, 0 failed)
```

Step 5 is a **poll**, not a sleep: `utils.helpers.wait_for_port` probes the
port every `execution.port_poll_interval` seconds until it answers or
`execution.port_wait_timeout` elapses. A server that boots in two seconds costs
two seconds. If it never comes up, that step fails, is spoken and logged, and
the plan continues — the failure is not `critical`.

---

## Adding a command

Most commands need **no Python at all**.

To reach a new *thing*, add it to the catalogue — no pattern needed, because
`open {target}` already covers it and classification is automatic:

```yaml
websites:
  jira: https://your-company.atlassian.net
```

To accept a new *phrasing*, add a normalisation rule so it collapses onto an
existing command:

```yaml
normalization:
  rewrites:
    - from: "(fire up|get me) {rest}"
      to: "open {rest}"
```

For genuinely new behaviour, add a handler function and register it:

```python
# core/planner.py
def handle_lock_screen(intent: Intent, config: AppConfig) -> list[Action]:
    return [
        Action(ActionType.RUN_COMMAND, {"command": "rundll32 user32.dll,LockWorkStation"},
               description="Lock the screen"),
        speak("Locked."),
    ]

def default_intent_handlers() -> dict[str, IntentHandler]:
    return {..., "lock_screen": handle_lock_screen}
```

```yaml
# config/commands.yaml
intents:
  - name: lock_screen
    patterns: ["lock the screen", "lock my computer"]
```

Handlers are plain functions in a dictionary — no subclassing — and can also be
registered at runtime with `planner.register("lock_screen", handler)`.

---

## Creating a new executor

1. Add a member to `ActionType` in `core/models.py` (the whitelist).
2. Write a handler with the signature
   `(action: Action, context: ExecutionContext) -> ActionResult` in the
   appropriate `actions/` module.
3. Register it in `core/dispatcher.py::build_default_dispatcher`.

```python
# actions/notes.py
def append_note(action: Action, context: ExecutionContext) -> ActionResult:
    path = resolve_folder(action.require_str("folder"), context) / "notes.md"
    with path.open("a", encoding="utf-8") as handle:
        handle.write(action.require_str("text") + "\n")
    return ActionResult.ok(action, "Noted.", data={"path": str(path)})
```

Handler contract:

- Read parameters through `action.require_str` / `get_int` / `get_bool` — they
  raise `ParameterError` with a useful message instead of `KeyError`.
- Return `ActionResult.ok(...)` or `ActionResult.fail(...)` for *expected*
  outcomes; raise a `JarvisError` for genuine errors. Either way the engine
  converts it into a result and keeps going — a handler can never crash the
  assistant.
- **Never call `context.speaker`.** Pass `spoken="..."` to `ok()`/`fail()` when
  the handler learned something worth hearing; otherwise leave it and the
  assistant phrases the outcome from the intent. See
  [Spoken feedback](#spoken-feedback).
- Reach the outside world only through `context` (config, speaker, process
  registry, logger). No module-level global state.
- Validate every path with `resolve_folder` and every command with
  `CommandValidator` before touching the OS.

`test_executor.py::test_default_dispatcher_covers_every_action_type` fails if
you add an action type without a handler.

---

## Offline voice pipeline (Phase 3)

Every voice component has a fully offline option, selected entirely by
configuration — no code changes, no new abstractions. `Listener`,
`Speaker` and `WakeWordDetector` stay exactly as they were; Phase 3 only
adds new implementations behind them.

```
Microphone → openWakeWord (audio, low CPU) → wake detected → faster-whisper (local) → existing parser → Piper (local)
```

| Component | Default | Fallback (automatic if unavailable) |
| --- | --- | --- |
| Speech-to-text | `speech.engine: speech_recognition` (Google, needs internet) - **the default** | `speech.engine: whisper` (faster-whisper, local) - used automatically when Google is unreachable |
| Wake word | `wake_word.engine: openwakeword` (gates the microphone before transcription) | `wake_word.engine: text` (fuzzy match on the transcript) |
| Text-to-speech | `tts.engine: piper` (offline neural voices) | `tts.engine: pyttsx3` (offline already, SAPI5) |

Nothing is required to switch — pick the engine, everything downstream is
unaware. The offline stack ships as the *default* as of v1.0; nothing more
to install unless you want it, though: **`core/engines.py::resolve_engines`**
checks each configured engine's dependency at startup (`ConfigService`
builds it in, once, so every consumer - the assistant loop, diagnostics, the
dashboard - already sees whichever one will actually run) and falls back to
the column on the right automatically, logging why, when the package/binary
is not present. `Jarvis diagnostics` (and the dashboard) always reports the
engine actually running, not the one merely configured. See
[docs/INSTALLATION.md](docs/INSTALLATION.md) for installing each optional
piece, and [Migrating an existing install](#migrating-an-existing-install)
below if you set your database up before v1.0.

### No microphone at all

Voice is the way in, not the only way. `speech.engine: none` runs the whole
pipeline with no audio input (`speech.listen.NullListener`), driven entirely
by typed commands — the Home page's command box, or `POST
/api/assistant/command` directly. `--console` is the terminal equivalent,
reading stdin.

The tray app does this for you: if the microphone cannot be opened at
startup, `desktop/app.py::_run_assistant` restarts the assistant in
text-only mode rather than exiting. The dashboard then reports
`voice_input: false` and reads "Ready", not "Offline" — everything except
listening still works.

Typed commands take the same path a spoken one does
(`Assistant.handle_command`), one turn at a time, so a typed command and a
spoken one can never run at once. Two differences, both deliberate: the
reply comes back as text rather than being spoken, and an unrecognised
target is answered with "I don't know how to do that yet" instead of asking
you what it means out loud.

### Migrating an existing install

`data/friday.db` predating v1.0 upgrades itself automatically, once, the
next time it opens — but only a section still holding exactly the old
shipped default (`speech_recognition`/google, `pyttsx3`, `text`); anything
you had already changed, including a deliberate downgrade back to one of
those values, is left alone. See `db/migration.py::migrate_engine_defaults_v1`
for the exact rule, or just check `Jarvis diagnostics` after upgrading.

### Installing Whisper

Already in `requirements.txt` as of v1.0 (`faster-whisper`, `numpy`); this is
what to do if you removed it, or are reproducing the dependency by hand:

```powershell
pip install faster-whisper
```

```yaml
speech:
  engine: whisper
  model: base.en     # tiny.en / base.en / small.en — base.en suits 12 GB RAM
  device: auto        # cpu | cuda | auto
  compute_type: auto   # int8 | float16 | float32 | ... | auto
```

`model` / `device` / `compute_type` are shorthand for `speech.whisper.model_size`
/ `.device` / `.compute_type` — use whichever reads better; the nested keys
win if both are set. The model loads once, in `Listener.start()`, and is
reused for every utterance. A bad device/compute_type combination (no CUDA,
an unsupported compute type) fails with a friendly `SpeechError` naming the
model, device and compute type rather than a raw traceback.

### Installing openWakeWord

Already in `requirements.txt` as of v1.0 (`openwakeword`); its pretrained
models still need downloading once, same as before:

```powershell
pip install openwakeword numpy
python -c "import openwakeword.utils; openwakeword.utils.download_models()"
```

```yaml
wake_word:
  engine: openwakeword
  words: [hey_jarvis]   # openWakeWord model name(s) — reuses the existing words list
  threshold: 0.5         # score needed to count as detected
```

Gating happens on raw audio (`speech.OpenWakeWordListener`), monitoring
80 ms frames continuously at low cost — no transcription runs, and nothing
is spoken, until the wake word actually fires. That is also what keeps
"I did not catch that" from firing repeatedly: with `speech_recognition` or
`whisper` alone, every phrase gets transcribed and checked for the wake word
after the fact; with `openwakeword`, only genuine post-wake commands ever
reach the parser. The transcription listener (Whisper, typically) only loads
its model the first time the wake word actually fires — startup stays fast
even with heavy engines configured.

Since gating already happened before transcription, `wake_word.engine:
openwakeword` pairs with `AlwaysActiveDetector` internally (the same class
`always_on` already used) — `core/assistant.py` does not change.

### Installing Piper

```powershell
# download a release + a .onnx voice from
# https://github.com/rhasspy/piper/releases
```

```yaml
tts:
  engine: piper
  model: "C:\\tools\\piper\\en_US-amy-medium.onnx"   # shorthand for tts.piper.model
  piper:
    executable: "C:\\tools\\piper\\piper.exe"
```

Synthesis runs through the binary; playback through the stdlib `winsound`
(`SND_ASYNC`) — no extra Python dependency, and `stop()` purges playback
immediately, so barge-in (`speech.interrupt_on_speech`) works exactly as it
does for pyttsx3.

### Extending further

To add a different engine, implement the relevant protocol
(`say()`/`stop()`/`shutdown()` for `Speaker`, `start()`/`listen()`/`stop()`
for `Listener`, `detect()` for `WakeWordDetector`) and add one entry to the
matching `factories` dict (`speech/speak.py::create_speaker`,
`speech/listen.py::create_listener`, `speech/wakeword.py::create_wake_word_detector`).
Nothing else in the codebase refers to a concrete implementation.

---

## Ollama planner (Phase 4)

A **planner**, not a replacement. `main.py` wires it in as a fallback:

```python
planner = RuleBasedPlanner(config, history=history)
if config.ollama.enabled:
    planner = FallbackPlanner(planner, LLMPlanner(OllamaClient(config.ollama), config))
```

```
Voice → Wake Word → Whisper → Normalizer → Parser
                                              │
                                     known intent?
                                    ┌────yes────┴────no────┐
                                    ▼                       ▼
                            Rule Planner            Ollama Planner → Validator
                                    │                       │
                                    └───────────┬───────────┘
                                                 ▼
                                             Executor → Speaker
```

**Known commands never reach Ollama.** `RuleBasedPlanner.plan()` is tried
first; only when it returns an *empty* plan (the intent matched nothing) does
`FallbackPlanner` try the LLM planner at all — and a rule planner error
(a known command that failed, e.g. "open sys" when `sys` doesn't exist) is
never treated as "try the model instead", it's reported as-is. Latency and
non-determinism from a local model are a cost only novel phrasing ever pays.

### Installing Ollama

```powershell
# https://ollama.com/download
ollama pull qwen3:4b
ollama serve   # usually already running as a service after install
```

```yaml
# settings.yaml
ollama:
  enabled: true
  host: http://localhost:11434
  model: qwen3:4b
  temperature: 0.0
  timeout: 60
  keep_alive: 5m
```

Any model Ollama can run works — change `model`. Nothing else in the codebase
names a model.

### The capability registry

`core/capabilities.py` is the **single source of truth** for what the model
may do — a static table of `Capability` entries (action type, description,
typed parameters, whether it requires confirmation). Nothing is hardcoded in
the prompt or the validator:

- `llm/planner.py::PLANNER_SYSTEM_PROMPT` is rendered from the registry once,
  at import time (`build_system_prompt()`), not on every request.
- `llm/planner.py::parse_action_json` — the validator — checks every entry
  against the *same* registry: the action type is registered, every required
  parameter is present, every value has the right type (`string` / `integer`
  / `number` / `boolean`), and any `allowed_values` constraint is respected.

Extending what the model can do is a registry edit — add a `Capability`,
nothing else changes. An action type the registry does not list (`git_pull`,
for instance) can **never** be emitted by the model, full stop, regardless of
anything else in its response.

### Safety

Ollama only ever returns JSON, and that JSON is data until validated:

- It never executes shell commands, generates Python, or calls `subprocess` —
  it has no tool access at all, just a text-in/text-out HTTP call.
- The **executor is still the only execution layer**. A validated LLM action
  passes through exactly the same `CommandValidator` and allowed-roots checks
  a rule-planned action does.
- A model can never self-authorise a destructive step: `requires_confirmation`
  and `critical` on the resulting `Action` are set **from the registry**,
  never from the model's JSON — see `test_confirmation_stays_off_for_an_ungated_capability`
  / `test_confirmation_is_forced_on_for_a_gated_capability` in
  `tests/test_llm_planner.py`. `close_application` is registered with
  `requires_confirmation=True`, so the model can ask to close an app, but the
  existing `ConfirmationProvider` prompt still gates it either way.

### Fallback behaviour

| Situation | What happens |
| --- | --- |
| `ollama.enabled: false` | Silent skip — identical to not having an LLM planner configured at all |
| Ollama unreachable, times out, or returns malformed JSON | *"I couldn't reach the local AI model."* / *"I couldn't understand that request."* — the rule planner is unaffected |
| Configured model not pulled | Same as unreachable — `is_available()` checks the model is actually installed, not just that the daemon answers |
| A known command | Never reaches Ollama at all |

A `ConnectionError` (the "just restarted" case) gets one quick retry; a
timeout does not — it already spent the full configured budget once, and
voice interactions have a latency ceiling a second full timeout would blow
through. The HTTP session is built once and reused (`OllamaClient._get_session`),
so there is no repeated handshake cost per utterance, and the system prompt is
rendered once at import time, not reassembled per request.

### Diagnostics and the dashboard

`Jarvis diagnostics` (and the dashboard's Diagnostics page) adds an "Ollama"
check: reachable, configured model installed, and how long the round trip
took, in one line — a friendly reason either way
(`"unreachable at http://localhost:11434 (...)"`, `"model 'qwen3:4b' is not
installed"`). The Assistant page's "AI planner (Ollama)" card shows the same
live status and lets you change `enabled` / `host` / `model` without touching
YAML — like every other setting, it goes through `ConfigService`.

---

## Memory layer (Phase 5)

Everything Friday remembers, beyond the catalogue and the command log,
lives in `data/friday.db` — the same SQLite database as everything else.
**Local only**: no cloud storage, no telemetry, no external API calls, ever.
Every read and write goes through `core/memory.py::MemoryService` /
`ContextService` — nothing else touches these tables directly, the same
repository-pattern rule the rest of the database already follows.

### What's stored, and where

| Kind | Table | Reused from an earlier phase? |
| --- | --- | --- |
| Conversation log (transcript + spoken response) | `conversations` | No — `history` only logs *actions*, not what was said back |
| Free-text notes ("remember ...") | `notes` | No |
| Structured facts (key → value, e.g. `preferred_editor`) | `memories` | Reuses the table reserved in Phase 2A as `learned_items` — same shape, this is what it was reserved for |
| Freeform preferences (dashboard state, anything without its own settings section) | `preferences` | No |
| Recently opened projects/applications | `recent_context` | No — `history` has the raw command text, not "this counts as project X" |
| Recent *commands*, reminder state | — | Fully reused: `history` and `reminders` already covered these; nothing new was added |
| Assistant name, wake words, voice/speech engine, AI (Ollama) settings | — | Fully reused: already `settings`/`assistant`, via `ConfigService` — **never** duplicated into a memory table |

### Notes: remember, forget, list

```
Jarvis remember my VPS IP is 1.2.3.4
Jarvis remember that my preferred editor is VS Code
Jarvis forget my VPS IP
Jarvis what do you remember
```

`forget` matches by substring against existing notes (same rule
`cancel_reminder` already uses for reminders): say enough to disambiguate,
or say nothing when exactly one note exists.

### Retrieval

```
Jarvis what did I do today?
Jarvis what did I do yesterday?
Jarvis what project did I open yesterday?
Jarvis what reminders are pending?          (already existed - list_reminders)
Jarvis repeat last command                  (already existed - history)
```

Rule planner first, same as everything else: each of these is a normal
`commands.yaml` pattern feeding a small bound-method handler on
`RuleBasedPlanner` that reads `MemoryService` directly (mirroring how
`last_command`/`recent_commands` already read `CommandHistory`). Ollama is
only ever consulted for phrasing these patterns do not cover.

### Context for the Ollama planner

`ContextService` is what `llm/planner.py::build_user_prompt` calls for the
"Recent activity" section of the prompt — **never the whole database**:

- Three items per category (recent commands, projects, applications, active
  reminders, one recent conversation pair), each independently capped.
- The whole rendered summary is capped again at
  `ContextService.MAX_SUMMARY_CHARS` (1200 characters) - a single long note
  or transcript can never blow out the prompt budget on its own.
- Built fresh per request from small, indexed queries — nothing is cached
  or precomputed, and nothing beyond what's disclosed ever reaches the model
  (the same boundary the catalogue context already enforces).

### Dashboard

The **Memory** page: tabs for Notes, Conversations, Preferences and Facts,
each with search, edit (notes), and delete — all through `/api/memory/*`,
never SQLite directly from the browser. The header shows live counts and
storage size from the same diagnostics summary described below.

### Diagnostics

`Jarvis diagnostics` (and the dashboard) adds a "Memory" check: conversation
count, note count, fact count, storage size, and whether the expected
indexes exist - computed from SQLite's own page accounting
(`PRAGMA page_count`/`page_size`), so it works the same for a real file or
an in-memory test database. A database error is caught and reported as a
failed check, never a crash.

### Performance

- `notes.text`, `memories.key`/`category`, `conversations.time` and
  `recent_context.(kind, accessed_at)` are all indexed — the same
  `CREATE INDEX` pattern every other table already uses, not a new
  mechanism.
- Recording a conversation or a recent-context touch is a single indexed
  insert; nothing scans the whole table.
- `--dry-run` disables *writes* (`MemoryService(conn, enabled=False)`) but
  reads still work — listing notes or preferences never needs a live
  assistant loop.

---

## Learning (Phase 6)

Friday teaches itself the things it doesn't know yet, instead of just
failing. The flow is always the same, in this order:

```
Unknown -> Search -> Ask -> Remember -> Rule Planner next time
```

- **Unknown** — the parser couldn't classify an "open X" against the
  catalogue (`core/catalog.py::ConfigTargetResolver`), or a phrase matched
  no pattern at all.
- **Search** — `core/learning.py::LearningService` looks for *X* itself:
  `PATH` and the Start Menu for an application, a handful of well known
  folders (home, Desktop, Documents, Downloads, plus `learning.search_roots`)
  for a project or a folder. Nothing is guessed for a website — there is no
  network call here, ever.
- **Ask** — confirms the guess (or, when nothing was found, asks what kind
  of thing it is and where to find it) through the same speaker/listener the
  rest of the pipeline already uses.
- **Remember** — written through `ConfigService` (the catalogue — the same
  store the Rule Planner already reads) and logged through `MemoryService`
  (the audit trail behind the Learning dashboard page and diagnostics),
  reusing the Capability Registry (`core/capabilities.py`) to phrase what
  kinds of thing can be taught.
- **Rule Planner next time** — the catalogue write reloads `AppConfig` as
  part of the write, so Friday rebuilds its parser and planner and retries
  the very same command immediately, in the same turn. Say it again later
  (or after a restart) and it's a normal Rule Planner match, no asking.

### What can be learned

Applications, projects, folders and websites — exactly the catalogue kinds
the Rule Planner already resolves "open X" against. A completely
unrecognised phrase ("make me a sandwich") can also be taught as a new
*command*: Friday asks what it should do (from the same four kinds) and
which one, then remembers a `commands.yaml`-style intent mapping that exact
phrase to it — reusing the existing custom-intent mechanism the **Commands**
dashboard page already edits, nothing new.

Running a shell command is deliberately **not** one of the choices: command
strings are only ever allowed to originate from `commands.yaml` or a
planner, never from a raw transcript (see `actions/terminal.py`) — Learning
does not get an exception to that rule.

### Example

```
Jarvis open notion
Friday> I don't know what notion is. Is it an application, a project,
        a folder, a website? Say never mind to skip.
you> an application
Friday> What is the file path to notion, or say 'skip' if it is already
        on my PATH?
you> skip
Friday> Got it. I'll remember notion as an application.
Friday> Notion has been opened.

Jarvis open notion        (later, or after a restart)
Friday> Notion has been opened.          (no questions asked)
```

### Dashboard

The **Learning** page lists everything Friday has taught itself — filterable
by kind — with a "forget" action per item. It's a review/undo surface, not
where teaching happens: teaching is what voice (or `--console`) already does
better, by actually asking the questions.

### Diagnostics

`Jarvis diagnostics` (and the dashboard) adds a "Learning" check: how many
of each kind have been learned, and whether the layer is enabled at all.

### Settings

```yaml
learning:
  enabled: true
  search_roots: []      # extra folders to search, beyond home/Desktop/Documents/Downloads
```

Off entirely (`enabled: false`, or `--dry-run`) makes the whole flow a
no-op: an unresolved "open X" falls back to the plain "I don't know" reply,
exactly as it did before Phase 6.

### Privacy

Local only, same as every other phase: everything Learning finds or asks
stays in `data/friday.db`. No network call, ever — not even to guess a
website's URL.

---

## Building a release (v1.0)

```powershell
pip install pyinstaller
python build.py                  # dashboard -> icon -> version resource -> exe
```

That produces `dist/Friday/Friday.exe` — a **folder** build, not one-file:
one-file unpacks itself to a temp directory on every launch, which is the
wrong trade for something that starts with Windows and bundles models.

`build.py` runs the four stages in the order they depend on each other, and
fails loudly if the result looks incomplete rather than at the user's first
launch. `--skip-dashboard` reuses `dashboard/dist` as it stands; `--clean`
discards PyInstaller's cache.

### Identity lives in one place

`core/branding.py` owns the version, publisher, app id and the icon. The
Windows resource block, the tray tooltip, the About dialog, the API's
OpenAPI version and `installer.iss` all read from it, and tests assert the
installer has not drifted out of step. Bump `VERSION` there, nowhere else.

The icon is *generated*, not shipped: `write_ico()` draws the same orb the
dashboard renders, at every size Windows asks for, so there is no binary
asset to go missing and no resampling blur at 16 px.

### Where installed data goes

| | Source checkout | Installed build |
| --- | --- | --- |
| Config templates, dashboard, models | project root | inside the bundle (read-only) |
| `friday.db`, logs | project root | `%LOCALAPPDATA%\Friday` |

`utils.config.user_data_root()` is what makes that split: under
`C:\Program Files` the bundle is not writable, so the database and logs move
out while everything read-only stays put. From a checkout it returns the
project root, so a developer's `data/` and `logs/` never move.

### Installer

```powershell
iscc installer.iss               # -> dist/FridaySetup.exe
```

Needs [Inno Setup 6](https://jrsoftware.org/isdl.php). The installer puts
Friday under Program Files (or per-user when not elevated), always creates a
Start Menu shortcut, and offers a desktop shortcut and a "start when I sign
in" shortcut as opt-in tasks. It refuses to install over a running copy —
overwriting a locked exe leaves a half-updated install — by checking the same
named mutex `desktop/single_instance.py` takes.

Uninstalling removes the program and leaves `%LOCALAPPDATA%\Friday` alone:
notes, history and learned commands are the user's, not the installer's.

---

## Security model

| Rule | Where it is enforced |
| --- | --- |
| Speech is never executed | Only `Action` objects reach the dispatcher |
| Whitelisted actions only | `ActionType` enum + dispatcher registry |
| Whitelisted commands only | `actions/terminal.py::CommandValidator` |
| No shell metacharacters | Rejected before parsing, even though `shell=False` |
| No `eval`, no `exec`, no `os.system`, never `shell=True` | Enforced by `tests/test_security.py` |
| Paths confined to allowed roots | `actions/folders.py::resolve_folder` |
| Only `http`/`https` URLs | `actions/browser.py::validate_url` |
| Destructive actions need confirmation | `requires_confirmation` + `ConfirmationProvider` |

`security.allowed_commands` lists *executables*, not command lines, and
extensions are ignored, so `npm`, `npm.cmd` and `C:\...\npm.exe` are the same
entry. Voice confirmation defaults to **deny** when the answer is not
intelligible, so a misrecognition can never approve a destructive action.

---

## Logging

`core/logger.py` installs two `RotatingFileHandler`s (1 MB × 5 backups by
default):

- `logs/assistant.log` — microphone startup, recognised speech, wake word
  detection, parsed intent and confidence, planned actions, per-action timings,
  results.
- `logs/error.log` — `ERROR` and above only, with full tracebacks.
- `logs/history.jsonl` — one JSON object per executed command (see
  [Command history](#command-history)).

```
2026-07-31 20:03:57 | INFO  | jarvis.executor | [2/2] run_tests | Run tests for assistant
2026-07-31 20:04:22 | INFO  | jarvis.executor | [2/2] ok in 25.13 s | Tests passed for assistant.
```

Use `--log-level DEBUG` to also log compiled patterns, fuzzy match scores,
resolved argument vectors and full subprocess output.

---

## Testing and code quality

```powershell
pip install -r requirements-dev.txt

python -m pytest              # 1037 tests
python -m pytest --cov=. --cov-report=term-missing
black . && ruff check . && mypy .
```

The suite is hermetic: configuration is generated into a temporary directory,
microphone and speaker are fakes, and `subprocess` is never really invoked.
Coverage includes the configuration loader, parser, planner, dispatcher,
execution engine, speakers, wake word detection, the LLM validation boundary
and the security rules — plus end-to-end tests that drive the whole pipeline
through `Assistant` with only the audio edges replaced.

Conventions: type hints everywhere, frozen dataclasses for data, protocols for
seams, docstrings on every public symbol, no global state, and Black/Ruff/mypy
configured in `pyproject.toml`.

---

## Troubleshooting

**`pip install PyAudio` fails to build.**
Install the prebuilt wheel instead: `pip install pipwin && pipwin install pyaudio`.
Or skip audio entirely and use `python main.py --console`.

**"No microphone available."**
Check Windows *Settings → Privacy → Microphone*. List device indexes with:

```powershell
python -c "import speech_recognition as sr; print(sr.Microphone.list_microphone_names())"
```

Then set `speech.device_index` to the index you want.

**It never hears the wake word.**
Raise `speech.energy_threshold` (noisy room) or lower
`wake_word.fuzzy_threshold` to ~0.7. Run with `--log-level DEBUG` to see what
was actually transcribed — usually the recogniser heard something else entirely.

**Long commands get cut off halfway.**
Raise `speech.pause_threshold` (try 1.0–1.2). Jarvis ends a phrase after that
much silence, and a natural pause mid-sentence can trip it.

**It reacts to the radio / a podcast.**
Raise `speech.energy_threshold` and `wake_word.fuzzy_threshold`. Setting
`speech.calibration_seconds` to 2 or more also helps in a consistently noisy
room.

**"Speech service unavailable."**
The `google` recogniser needs internet. For a fully offline setup switch to
`speech.engine: whisper` (see [Offline voice pipeline](#offline-voice-pipeline-phase-3)).

**It hears the wake word constantly.**
Raise `wake_word.fuzzy_threshold` toward 0.9 and `speech.energy_threshold`.

**"'x' is not in security.allowed_commands".**
Working as designed. Add the executable name to `security.allowed_commands` in
`settings.yaml` if you genuinely want it.

**"Path is outside the allowed roots".**
Add its parent to `security.allowed_path_roots`.

**"Could not find 'code.cmd' for 'vscode'".**
Either add VS Code's `bin` directory to that application's `search_paths`, or
set `exe` to the absolute path.

**No speech output.**
Confirm `tts.enabled: true` and that `--quiet` is not set. pyttsx3 uses SAPI5 —
check *Settings → Time & Language → Speech* for an installed voice.

**The port wait always times out.**
Confirm the dev server actually binds the configured `port`, and that it binds
`127.0.0.1` (some bind `::1` only). Raise `execution.port_wait_timeout` for
slow-starting servers.

**Nothing is logged.**
`logging.directory` is relative to the project root. Check write permissions and
that the process is not running from a read-only location.

**Jarvis keeps interrupting itself.**
`speech.interrupt_on_speech` is on and the microphone is hearing the speakers.
Use headphones, raise `speech.interrupt_sensitivity`, or turn it back off.

**"the name 'x' is already used by ..." at startup.**
Two entries claim the same spoken alias, so one would be unreachable. Rename
one of them. Run `--check` for the full list.

**"open X" opens the wrong kind of thing.**
Two entries answer to the same name. Search order is websites → applications →
projects → folders → workspaces, and `--check` reports duplicate aliases as
errors. Run with `--log-level DEBUG` to see what the target resolved to.

**A website phrasing is not recognised.**
Add a rewrite under `normalization.rewrites` so it collapses onto `open X`;
`--log-level DEBUG` logs each normalisation as `Normalised 'x' -> 'y'`.

**"repeat last command" says there is nothing to repeat.**
History is written to `logs/history.jsonl` — `--dry-run` deliberately does not
record. Meta commands (repeat, "what did I just run") are never recorded either.

**No beeps.**
Check `sounds.enabled`, and note that `--quiet` disables cues along with
speech. Cues are Windows only.

**Only the greeting is spoken; command feedback is silent.**
Fixed — the SAPI5 driver stops speaking after the first `runAndWait()`, so
`Pyttsx3Speaker` now builds a fresh engine per utterance (about 30 ms). If you
see this again, check `tts.enabled` and that `--quiet` is not set.

**"open Z drive" opened the wrong disk.**
Fixed — fuzzy matching now requires the first letter to agree, so single-letter
names can never be mistaken for one another.

**A discovered project is missing.**
Discovery is one level deep under `projects_root`, skips files, and skips
anything matching `projects_ignore`. Run `--check` to see what was found, or
`--log-level DEBUG` for the discovery count.

**Jarvis did not start with Windows.**
Confirm `windows.start_with_windows: true`, then check that
`%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Jarvis.cmd` exists.
If a file of that name exists but Jarvis did not create it, Jarvis will not
touch it — rename it and try again.
