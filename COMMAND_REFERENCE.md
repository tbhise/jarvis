# Friday — Runtime Command Reference

What every voice command does, which intent it maps to, which handler plans it, which actions run, and exactly what Friday says back.

Derived from `config/commands.yaml` (intents), `core/parser.py` (classification), `core/planner.py` (handlers), `core/models.py` (action types) and `config/settings.yaml` → `feedback` (spoken responses).

---

## How a command is processed

```
Wake word → transcript
  → normalization (fillers stripped, verb synonyms rewritten)
  → parser: match intent pattern → extract slots → classify type
  → planner: handler builds Action list (or raises PlanningError)
  → executor: runs each Action in order
  → feedback: ONE spoken sentence for the whole plan
```

**Speech is centralised.** Handlers never speak; `Assistant._finish()` composes exactly one sentence per turn, so a 7-action workspace bring-up says one thing, not seven.

### Wake word
Required by default (`wake_word.require_wake_word = true`). Wake words: `friday`, `hey friday`, `hello friday` (follows `assistant.display_name`). Prefixes `hey/hello/hi/ok/okay` are accepted. Fuzzy matched at threshold `0.8`.

### Conversation mode
After any successful command, follow-ups need **no wake word** for `8s` (`wake_word.conversation_timeout`), resetting on each success.

### Feedback resolution order
`feedback` messages are matched by **intent name first, then intent type, then `default`**. A handler that learned something meaningful (a git branch, a test tally) overrides the generic message.

Placeholders: `{target}` `{command}` `{intent}` `{reason}`

### Target resolution order
For polymorphic `open {target}`, the catalogue is searched in this order (`core/catalog.py`):

**websites → applications → projects → folders → drives → workspaces**

First match wins. This is why a website alias can shadow a project of the same name.

### Confirmation-gated actions
These prompt before running when `security.confirm_destructive = true`:
`git_pull`, `close_application`.

---

## Applications

### Open an application

| | |
|---|---|
| **Voice** | "open chrome" · "open vs code" · "launch notepad" · "open terminal" (see System) |
| **Intent name** | `open_application` (via `open_target` classification) |
| **Intent type** | `open_application` |
| **Handler** | `handle_open_application` |
| **Actions** | `OPEN_APPLICATION` |
| **Required slots** | `target` |
| **Success** | "{target} has been opened." |
| **Failure** | "Sorry, I couldn't open {target}." |
| **Planning error** | "I do not have an application called {target}" |

**Flow:** `"friday open chrome"` → wake word stripped → `open_target{target=chrome}` → catalogue resolves `chrome` to an application → retyped `open_application` → `handle_open_application` → `OPEN_APPLICATION(application=chrome)` → resolves exe via PATH/`search_paths` → spawns detached → *"Chrome has been opened."*

### Open something in a specific application

| | |
|---|---|
| **Voice** | "open sys in vscode" · "open downloads with explorer" · "open youtube in chrome and firefox" |
| **Intent name** | `open_target_in` |
| **Intent type** | resolved from the target (project/folder/website/…) |
| **Handler** | whichever typed handler the target resolves to |
| **Actions** | one action **per named application** |
| **Required slots** | `target`, `application` |

Multiple apps open in **all** of them, not just the last.

### Close an application

| | |
|---|---|
| **Voice** | "close chrome" · "quit notepad" · "kill vscode" |
| **Intent name** | `close_application` |
| **Intent type** | `system_command` |
| **Handler** | `handle_close_application` |
| **Actions** | `CLOSE_APPLICATION` — **requires confirmation** |
| **Required slots** | `target` |
| **Success** | "{target} has been closed." |
| **Failure** | "Sorry, that didn't work." *(system_command default)* |
| **Planning error** | "I do not have an application called {target}" |

Matches by `process_name` when configured, else the executable name.

---

## Projects

### Open a project

| | |
|---|---|
| **Voice** | "open sys" · "open jarvis" · "open backend in vscode" |
| **Intent name** | `open_project` |
| **Intent type** | `open_project` |
| **Handler** | `handle_open_project` |
| **Actions** | `OPEN_FOLDER(target=editor)` — one per application |
| **Required slots** | `target` |
| **Success** | "{project} project has been opened." (+ " in {apps}" only when apps were explicitly named) |
| **Failure** | "Sorry, I couldn't open the {project} project." |
| **Planning error** | "I do not have a project called {target}" |

App precedence: explicit `in <app>` → project's `default_app` → `workspace.editor`.

Projects are **auto-discovered** from every folder under `projects_root` (`E:\`), so a project exists the moment its folder does. Declared entries in `projects:` layer on top, adding aliases/start/port.

### Git status

| | |
|---|---|
| **Voice** | "git status" · "git status for sys" · "what is the git status" |
| **Intent name** | `git_status` |
| **Intent type** | `git_command` |
| **Handler** | `handle_git_status` |
| **Actions** | `GIT_STATUS` |
| **Required slots** | none — falls back to `defaults.project` |
| **Success** | "Git status completed." *(or the real branch/dirty summary from the handler)* |
| **Failure** | "Sorry, I couldn't check the git status." |

### Git pull

| | |
|---|---|
| **Voice** | "git pull" · "pull latest" · "pull latest for sys" |
| **Intent name** | `git_pull` |
| **Intent type** | `git_command` |
| **Handler** | `handle_git_pull` |
| **Actions** | `GIT_PULL` — **requires confirmation** |
| **Required slots** | none — falls back to `defaults.project` |
| **Success** | "Git pull completed." |
| **Failure** | "Sorry, I couldn't pull the latest changes." |

### Run tests

| | |
|---|---|
| **Voice** | "run tests" · "run tests for sys" · "test jarvis" |
| **Intent name** | `run_tests` |
| **Intent type** | `run_command` |
| **Handler** | `handle_run_tests` |
| **Actions** | `SPEAK("Running tests for X.")` → `RUN_TESTS` |
| **Required slots** | none — falls back to `defaults.project` |
| **Success** | "Tests completed successfully." *(or the real pass/fail tally)* |
| **Failure** | "Sorry, the tests did not pass." |
| **Planning error** | "No test command is configured for {project}" |

The only handler that speaks **before** acting — tests are slow, so it narrates first.

---

## Websites

### Open a website

| | |
|---|---|
| **Voice** | "open youtube" · "open github" · "go to gmail" |
| **Intent name** | `open_website` |
| **Intent type** | `open_website` |
| **Handler** | `handle_open_website` |
| **Actions** | `OPEN_BROWSER` — one per named application |
| **Required slots** | `target` (parser attaches `url`) |
| **Success** | "{target} has been opened." |
| **Failure** | "Sorry, I couldn't open {target}." |
| **Planning error** | "I do not have a website called {target}" |

Websites are resolved **first** in the catalogue order.

### Search a website

| | |
|---|---|
| **Voice** | "search youtube for laravel" · "search for php on github" · "youtube search for tutorials" · "search for X" (uses `defaults.website`) |
| **Intent name** | `search_website` |
| **Intent type** | `open_website` |
| **Handler** | `handle_website_query` |
| **Actions** | `OPEN_BROWSER` |
| **Required slots** | `query`; `target` optional (defaults to `defaults.website`) |
| **Success** | "{target} has been opened." |
| **Failure** | "Sorry, I couldn't open {target}." |
| **Planning errors** | "Tell me what to search for" · "I do not have a website called {target}" · "I do not know how to search {site}" |

Requires the site to have a `search_url` containing `{query}`. No browser automation — the query is URL-encoded and the browser is pointed at the finished URL.

### Play on a website

| | |
|---|---|
| **Voice** | "play believer on youtube" · "play X" (uses `defaults.website`) |
| **Intent name** | `play_on_website` |
| **Intent type** | `open_website` |
| **Handler** | `handle_website_query` *(same as search)* |
| **Actions** | `OPEN_BROWSER` |
| **Required slots** | `query`; `target` optional |

Identical mechanism to search — it just fills the site's `search_url`.

---

## Workspaces

### Start a workspace / project bring-up

| | |
|---|---|
| **Voice** | "start sys workspace" · "open sys workspace" · "boot sys" · "start sys" |
| **Intent name** | `start_workspace` |
| **Intent type** | `open_workspace` |
| **Handler** | `handle_start_workspace` |
| **Required slots** | `target` |
| **Success** | "{name} workspace is ready." |
| **Failure** | "Sorry, I couldn't start the {name} workspace." |

**Resolution:** a workspace **group** with that name wins; otherwise it falls back to a project.

**Actions (each step individually switchable in `settings.yaml` → `workspace`):**

| Step | Action | Setting | Condition |
|---|---|---|---|
| 1 | `OPEN_APPLICATION` (editor) | `open_editor` | editor is a configured app |
| 2 | `OPEN_FOLDER` (in editor) | `open_folder` | — |
| 3 | `OPEN_TERMINAL` (at project path) | `open_terminal` | — |
| 4 | `RUN_COMMAND` (background) | `run_start_command` | project has `start` |
| 5 | `WAIT_FOR_PORT` | `wait_for_port` | project has `port` |
| 6 | `OPEN_BROWSER` | `open_browser` | project has `browser` |

Step 5 is a real TCP readiness probe, not a fixed sleep — a server that boots in 2s costs 2s.

**Flow:** `"friday start sys workspace"` → `start_workspace{target=sys}` → no group named `sys` → project `sys` → 3 actions planned (no `start`/`port`/`browser` configured) → VS Code opens, folder opens, terminal opens at `E:\sys` → *"SYS workspace is ready."*

### Run a workspace group (routine)

| | |
|---|---|
| **Voice** | "start work" · "start my work" · "start routine work" · "run routine work" · "start group work" |
| **Intent name** | `routine` (also `open_workspace`) |
| **Intent type** | `open_workspace` |
| **Handler** | `handle_routine` |
| **Actions** | optional `SPEAK` → `OPEN_APPLICATION`×n → `OPEN_FOLDER`×n → full 6-step bring-up **per project** |
| **Required slots** | `routine` or `target` (defaults to `work`) |
| **Success** | the group's `done_message`, else "{name} workspace is ready." |
| **Failure** | "Sorry, I couldn't start the {name} workspace." |
| **Planning errors** | "I do not have a routine called {name}" · "Routine X refers to unknown application/project Y" |

---

## Folders

### Open a folder

| | |
|---|---|
| **Voice** | "open downloads" · "open documents" · "open desktop" · "open downloads in explorer" |
| **Intent name** | `open_folder` |
| **Intent type** | `open_folder` |
| **Handler** | `handle_open_folder` |
| **Actions** | `OPEN_FOLDER` — one per named application |
| **Required slots** | `target` |
| **Success** | "{target} folder has been opened." |
| **Failure** | "Sorry, I couldn't open the {target} folder." |
| **Planning error** | "I do not have a folder called {target}" |

### Open a drive

| | |
|---|---|
| **Voice** | "open e drive" · "open c drive" · "open repo" |
| **Intent name** | `open_drive` |
| **Intent type** | `open_drive` |
| **Handler** | `handle_open_drive` |
| **Actions** | `OPEN_FOLDER` — one per named application |
| **Required slots** | `target` |
| **Success** | "{drive} has been opened." |
| **Failure** | "Sorry, I couldn't open {drive}." |
| **Planning error** | "I do not have a drive called {target}" |

All paths are validated against `security.allowed_path_roots` before opening.

---

## Reminders

### Create a reminder

| | |
|---|---|
| **Voice** | "remind me to drink water every hour" · "remind me every 30 minutes to stretch" · "set a reminder to stand up every 45 minutes" · "create a reminder every 2 hours to log time" |
| **Intent name** | `create_reminder` |
| **Intent type** | `system_command` |
| **Handler** | `handle_create_reminder` |
| **Actions** | `CREATE_REMINDER` |
| **Required slots** | `message`, `interval` |
| **Success** | "Done." *(system_command default; handler supplies the real confirmation)* |
| **Failure** | "Sorry, that didn't work." |
| **Planning errors** | "Tell me what to remind you about" · "I did not understand that interval. Try 'every hour' or 'every 30 minutes'." |

The interval is parsed at **plan time** — a bad interval fails before anything is stored.

**Nagging:** a fired reminder that gets no acknowledgement repeats every `retry_after_seconds` (900s / 15 min). Max `50` active.

### Cancel a reminder

| | |
|---|---|
| **Voice** | "cancel my water reminder" · "stop reminding me to drink water" · "delete my water reminder" · "cancel reminder" |
| **Intent name** | `cancel_reminder` |
| **Intent type** | `system_command` |
| **Handler** | `handle_cancel_reminder` |
| **Actions** | `CANCEL_REMINDER` |
| **Required slots** | `message` (optional — bare "cancel reminder" is valid) |

Matched against **live** reminders at run time, not plan time.

### List reminders

| | |
|---|---|
| **Voice** | "what are my reminders" · "list reminders" · "show my reminders" · "what reminders are due" |
| **Intent name** | `list_reminders` |
| **Intent type** | `system_command` |
| **Handler** | `handle_list_reminders` |
| **Actions** | `LIST_REMINDERS` |
| **Required slots** | none |

### Acknowledge a reminder

| | |
|---|---|
| **Voice** | "yes" · "yeah" · "ok" · "done" · "got it" · "i did it" · "yes i did drink water" · "done with stretching" |
| **Intent name** | `acknowledge_reminder` |
| **Intent type** | `system_command` |
| **Handler** | `handle_acknowledge_reminder` |
| **Actions** | `ACKNOWLEDGE_REMINDER` |
| **Required slots** | `message` (optional — bare "yes" clears whatever is nagging) |

Clears whichever reminders are currently waiting for a response, stopping the repeat cycle.

---

## Memory

### Remember a note

| | |
|---|---|
| **Voice** | "remember my VPS IP is 1.2.3.4" · "remember that the deploy key is in vault" · "make a note that X" · "note that X" |
| **Intent name** | `remember_note` |
| **Intent type** | `system_command` |
| **Handler** | `handle_remember_note` |
| **Actions** | `REMEMBER_NOTE` |
| **Required slots** | `text` |
| **Planning error** | "Tell me what to remember" |

### Forget a note

| | |
|---|---|
| **Voice** | "forget my VPS IP" · "forget that X" · "forget about X" |
| **Intent name** | `forget_note` |
| **Intent type** | `system_command` |
| **Handler** | `handle_forget_note` |
| **Actions** | `FORGET_NOTE` |
| **Required slots** | `text` |
| **Planning error** | "Tell me what to forget" |

Matched against live notes at run time.

### List notes

| | |
|---|---|
| **Voice** | "what do you remember" · "what do you remember about me" · "list my notes" · "show my notes" · "list my memories" |
| **Intent name** | `list_notes` |
| **Intent type** | `system_command` |
| **Handler** | `handle_list_notes` |
| **Actions** | `LIST_NOTES` |
| **Required slots** | none |

### Activity recall

| | |
|---|---|
| **Voice** | "what did i do today" · "what have i done today" |
| **Intent name** | `activity_today` |
| **Handler** | `RuleBasedPlanner._handle_activity_today` (bound method — needs history) |
| **Actions** | `SPEAK` |
| **Required slots** | none |

| | |
|---|---|
| **Voice** | "what did i do yesterday" · "what have i done yesterday" |
| **Intent name** | `activity_yesterday` |
| **Handler** | `RuleBasedPlanner._handle_activity_yesterday` |
| **Actions** | `SPEAK` |

| | |
|---|---|
| **Voice** | "what project did i open yesterday" · "which project did i open monday" |
| **Intent name** | `recent_projects_query` |
| **Handler** | `RuleBasedPlanner._handle_recent_projects_query` |
| **Actions** | `SPEAK` |
| **Required slots** | `day` |

All three are answered **from stored history/context** — no model involved.

---

## Learning

Not a voice command — an automatic fallback when a target cannot be resolved.

**Flow:** `Unknown → Search → Ask → Remember → Rule Planner (same turn)`

1. `open X` fails to resolve against the catalogue.
2. `LearningService.try_learn_target(X)` searches for a **matching executable** on the system, then a **matching folder** under `learning.search_roots` (constrained to `security.allowed_path_roots`).
3. If found, Friday **asks aloud**:
   - executable → "I don't have anything called X, but I found an application at …"
   - folder → "…Should I remember it as a project, a folder, or not at all?"
4. On confirmation the catalogue entry is written to the DB, config reloads, the parser is rebuilt, and **the same command is retried immediately** — so it works on the first ask, not the next one.
5. If nothing is found, Friday asks the user to supply the target directly.

Controlled by `learning.enabled`. Disabled for `--dry-run`. Learned entries appear in the dashboard tagged `source: learned`.

---

## Diagnostics

| | |
|---|---|
| **Voice** | "diagnostics" · "run diagnostics" · "self test" · "system check" · "are you okay" |
| **Intent name** | `diagnostics` |
| **Intent type** | `system_command` |
| **Handler** | `handle_diagnostics` |
| **Actions** | `DIAGNOSTICS` |
| **Required slots** | none |
| **Success** | "Diagnostics complete." *(handler overrides with the real summary)* |
| **Failure** | "Sorry, I couldn't run diagnostics." |

**Checks reported:** Microphone · Speaker · Speech engine · Voice engine · Wake word · Ollama · Memory · Learning · Configuration · Projects · Workspaces · Applications · Background processes.

Typical spoken result: *"All systems check out. I have 16 projects, 1 workspaces, 7 applications."*

---

## AI

Friday's LLM planner (Ollama) is a **fallback only** — it never sees a command the rules already understand.

| | |
|---|---|
| **Trigger** | Any utterance the rule planner cannot plan |
| **Planner** | `FallbackPlanner(RuleBasedPlanner, LLMPlanner)` |
| **Backend** | Ollama at `http://localhost:11434`, model `qwen3:4b` (`settings.yaml` → `ollama`) |
| **Actions** | Only members of the `ActionType` enum — validated before anything runs |
| **Failure (unreachable)** | "I couldn't reach the local AI model." |
| **Failure (bad output)** | "I couldn't understand that request." |
| **Disabled backend** | Silent fall-through — same as having no LLM configured |

**Safety model:** the model can only emit whitelisted `ActionType` values, and every emitted action is re-validated (path roots, command allowlist, URL schemes) before execution. A model cannot invent a new capability.

> Note: general knowledge questions ("what is laravel") are **not** answered — there is no Q&A path. The planner only produces *actions*. Such utterances fail as unknown commands.

---

## System

### Open a terminal

| | |
|---|---|
| **Voice** | "open terminal" · "open a terminal" · "new terminal" · "open terminal in sys" |
| **Intent name** | `open_terminal` |
| **Intent type** | `run_command` |
| **Handler** | `handle_open_terminal` |
| **Actions** | `OPEN_TERMINAL` |
| **Required slots** | `target` optional → falls back to `defaults.terminal_path` (`%USERPROFILE%`) |
| **Success** | "Terminal is open." |
| **Failure** | "Sorry, I couldn't open a terminal." |

Terminal chosen by `workspace.terminal` (`windows_terminal` \| `powershell` \| `pwsh` \| `cmd`).

### System status

| | |
|---|---|
| **Voice** | "system status" · "how is the system" · "status report" |
| **Intent name** | `system_status` |
| **Intent type** | `system_command` |
| **Handler** | `handle_system_status` |
| **Actions** | `SYSTEM_STATUS` |
| **Required slots** | none |
| **Success** | "System status reported." *(handler supplies real CPU/memory/disk readings)* |
| **Failure** | "Sorry, I couldn't read the system status." |

### Last command

| | |
|---|---|
| **Voice** | "what did i just run" · "what did i just do" · "last command" |
| **Intent name** | `last_command` |
| **Handler** | `RuleBasedPlanner._handle_last_command` |
| **Actions** | `SPEAK` |
| **Response** | "You last ran {command} {when} {successfully\|but it failed}." · "I have not run anything yet." |

### Recent commands

| | |
|---|---|
| **Voice** | "what have i run" · "recent commands" · "command history" |
| **Intent name** | `recent_commands` |
| **Handler** | `RuleBasedPlanner._handle_recent_commands` |
| **Actions** | `SPEAK` |
| **Response** | The last few commands, **oldest read first** · "I have not run anything yet." |

### Repeat last command

| | |
|---|---|
| **Voice** | "repeat last command" · "repeat that" · "do that again" · "run that again" · "again" |
| **Intent name** | `repeat_last` |
| **Intent type** | `system_command` |
| **Handler** | **none** — intercepted in `Assistant.run_once()` before planning |
| **Actions** | whatever the repeated command plans |

Narrates what it is about to re-run, then the repeated command reports its own outcome. Meta commands are excluded from history (`NON_REPEATABLE_INTENTS`), so "repeat" never repeats itself.

---

## Conversation

### Greeting

| | |
|---|---|
| **Voice** | "hello" · "hi" · "are you there" · "wake up" |
| **Intent name** | `greeting` |
| **Intent type** | `system_command` |
| **Handler** | `handle_greeting` |
| **Actions** | `SPEAK(assistant.acknowledgement)` |
| **Response** | "Yes?" *(configurable)* |

### Bare wake word
Saying only "friday" with no command → speaks `acknowledgement` ("Yes?") if `speak_acknowledgement` is on, then waits. No plan runs.

### Exit conversation mode

| | |
|---|---|
| **Voice** | "cancel" · "never mind" · "nevermind" |
| **Handled by** | `Assistant._is_conversation_exit()` |
| **Effect** | Drops back to wake-word mode. **Does not stop Friday.** |
| **Config** | `wake_word.conversation_exit_phrases` |

### Unrecognised speech
| Situation | Response |
|---|---|
| No wake word, not in conversation | Silently ignored (logged only) |
| Wake word + unknown command | "Sorry, I don't know how to {command} yet." |
| Unresolved target | "I do not know what {target} is" — triggers the Learning flow first |
| Recognition failure | "I did not catch that." |

---

## Shutdown

| | |
|---|---|
| **Voice** | "stop listening" · "goodbye" · "shut down" · "exit" |
| **Handled by** | `Assistant._is_exit_phrase()` — checked before parsing |
| **Config** | `assistant.exit_phrases` |
| **Response** | `assistant.shutdown_greeting` (default "Goodbye.") |
| **Effect** | Speaks farewell → stops the voice loop → releases microphone → optionally stops spawned dev servers |

Whether background processes Friday started are killed is controlled by `execution.stop_processes_on_exit` (default `true`). Set it `false` to leave dev servers running after goodbye.

> Exit phrases must match the **whole** utterance after the wake word — "goodbye" ends the session, "say goodbye to X" does not.

---

## Settings

**There are no voice commands for settings.** Configuration is deliberately read-only from voice — everything is changed through the dashboard or the YAML/DB config.

| Where | What |
|---|---|
| Dashboard → Applications / Projects / Folders / Websites / Workspaces / Commands | Catalogue entries + aliases |
| Dashboard → Assistant | Name, wake words, spoken lines, engines, start-with-Windows |
| Dashboard → Settings | Security, execution, workspace steps, feedback wording |
| Dashboard → Reminders / Memory / Learning / History / Diagnostics | Live state |
| `config/settings.yaml`, `config/commands.yaml` | Seed values (imported into the DB on first run) |

**Runtime config lives in SQLite**, not the YAML files:
- Source checkout → `data/friday.db`
- Installed build → `%LOCALAPPDATA%\Friday\data\friday.db`

The YAML files only seed the DB on first run. Editing them afterwards has no effect unless re-imported.

> **Important:** the running voice loop is built from a config snapshot at startup. Dashboard edits write to the DB immediately, but the assistant keeps using its in-memory copy — **restart Friday for catalogue or security changes to take effect.**

---

## Quick lookup

| Say | Intent | Type |
|---|---|---|
| open chrome | `open_application` | `open_application` |
| close chrome | `close_application` | `system_command` |
| open sys | `open_project` | `open_project` |
| open youtube | `open_website` | `open_website` |
| search youtube for X | `search_website` | `open_website` |
| play X on youtube | `play_on_website` | `open_website` |
| open downloads | `open_folder` | `open_folder` |
| open e drive | `open_drive` | `open_drive` |
| start sys workspace | `start_workspace` | `open_workspace` |
| start work | `routine` | `open_workspace` |
| open terminal | `open_terminal` | `run_command` |
| git status | `git_status` | `git_command` |
| git pull | `git_pull` | `git_command` |
| run tests | `run_tests` | `run_command` |
| system status | `system_status` | `system_command` |
| diagnostics | `diagnostics` | `system_command` |
| remind me to X every Y | `create_reminder` | `system_command` |
| cancel my X reminder | `cancel_reminder` | `system_command` |
| list reminders | `list_reminders` | `system_command` |
| yes / done | `acknowledge_reminder` | `system_command` |
| remember X | `remember_note` | `system_command` |
| forget X | `forget_note` | `system_command` |
| what do you remember | `list_notes` | `system_command` |
| what did i do today | `activity_today` | `system_command` |
| what did i just run | `last_command` | `system_command` |
| recent commands | `recent_commands` | `system_command` |
| repeat that | `repeat_last` | `system_command` |
| hello | `greeting` | `system_command` |
| cancel / never mind | *(conversation exit)* | — |
| goodbye | *(exit phrase)* | — |

---

## Action type reference

Every action Friday can execute. Nothing outside this list can run — this is what makes the LLM planner safe.

| Action | Handler module |
|---|---|
| `OPEN_APPLICATION` / `CLOSE_APPLICATION` | `actions/apps.py` |
| `OPEN_FOLDER` | `actions/folders.py` |
| `OPEN_TERMINAL` / `RUN_COMMAND` / `RUN_TESTS` | `actions/terminal.py` |
| `GIT_STATUS` / `GIT_PULL` | `actions/git.py` |
| `OPEN_BROWSER` | `actions/browser.py` |
| `WAIT_FOR_PORT` | `actions/workspace.py` |
| `SYSTEM_STATUS` | `actions/apps.py` |
| `DIAGNOSTICS` | `actions/diagnostics.py` |
| `CREATE_REMINDER` / `CANCEL_REMINDER` / `LIST_REMINDERS` / `ACKNOWLEDGE_REMINDER` | `actions/reminders.py` |
| `REMEMBER_NOTE` / `FORGET_NOTE` / `LIST_NOTES` | `actions/memory.py` |
| `SPEAK` | `actions/speech.py` |

**Security invariants** (`actions/terminal.py`): `shell=False` everywhere · executables must appear in `security.allowed_commands` · shell metacharacters rejected outright · working directories must resolve inside `security.allowed_path_roots`.
