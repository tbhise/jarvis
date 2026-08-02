"""Shared fixtures.

Every fixture builds a complete, *hermetic* Jarvis: configuration is written to
a temporary directory pointing at temporary project folders, so the tests never
read the developer's real ``config/`` or touch real paths.
"""

from __future__ import annotations

import re
import sys
from pathlib import Path
from typing import Any

import pytest

# Tests import the packages the same way main.py does.
_PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(_PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(_PROJECT_ROOT))

from core.dispatcher import Dispatcher, ExecutionContext  # noqa: E402
from core.executor import AutoApproveConfirmation, ExecutionEngine  # noqa: E402
from core.parser import RuleBasedParser, create_parser  # noqa: E402
from core.planner import RuleBasedPlanner  # noqa: E402
from utils.config import AppConfig, load_config  # noqa: E402

SETTINGS_TEMPLATE = """
speech:
  engine: console
  recognizer: google
tts:
  engine: console
  rate: 200
wake_word:
  engine: text
  words: [jarvis]
  fuzzy_threshold: 0.8
ollama:
  enabled: false
logging:
  directory: {log_dir}
  level: DEBUG
  console: false
security:
  allowed_commands: [npm, python, pytest, git, node]
  allowed_url_schemes: [http, https]
  allowed_path_roots: ["{root}"]
  confirm_destructive: true
execution:
  stop_on_failure: false
  speak_failures: true
  command_timeout: 5.0
  port_wait_timeout: 2.0
  port_poll_interval: 0.1
workspace:
  editor: vscode
  terminal: powershell
assistant:
  name: Jarvis
  greeting: "Online."
  farewell: "Bye."
  acknowledgement: "Yes?"
  unknown_response: "I do not know how to do that."
  exit_phrases: [stop listening, goodbye]
"""

COMMANDS_TEMPLATE = """
applications:
  vscode:
    exe: code.cmd
    aliases: ["vs code", "code", "editor"]
    process_name: Code.exe
  chrome:
    exe: chrome.exe
    aliases: ["browser"]
  powershell:
    exe: powershell.exe
    aliases: ["shell"]

folders:
  downloads:
    path: "{downloads}"
    aliases: ["download folder"]

projects:
  backend:
    path: "{backend}"
    start: npm run dev
    port: 8000
    browser: http://localhost:8000
    test_command: npm test
    aliases: ["back end", "api"]
  frontend:
    path: "{frontend}"
    start: npm run dev
    port: 5173
    browser: http://localhost:5173
    aliases: ["front end"]

websites:
  youtube:
    url: https://youtube.com
    aliases: [yt, you tube]
  github:
    url: https://github.com
    aliases: [git hub]

normalization:
  fillers: [please, for me, can you]
  rewrites:
    - from: "(go to|take me to|navigate to|visit|pull up|show me|launch) {{rest}}"
      to: "open {{rest}}"
    - from: "open (browser|the browser|chrome) (to|in|on|at) {{rest}}"
      to: "open {{rest}}"
    - from: "open {{rest}} (in|on|with) (the|my|) (browser|chrome)"
      to: "open {{rest}}"
    - from: "open (the|a|) (website|site|page) {{rest}}"
      to: "open {{rest}}"

defaults:
  project: backend
  terminal_path: "{root}"

routines:
  work:
    speak: "Starting work."
    applications: [chrome]
    projects: [backend]
    done_message: "All set."

intents:
  - name: open_terminal
    patterns: ["open terminal", "open terminal in {{target}}"]
  - name: start_workspace
    patterns: ["start {{target}} workspace", "boot {{target}}", "start {{target}}"]
  - name: routine
    patterns: ["start work"]
    defaults:
      routine: work
  - name: repeat_last
    patterns: ["repeat last command", "do that again"]
  - name: last_command
    patterns: ["what did i just run", "last command"]
  - name: recent_commands
    patterns: ["what have i run", "recent commands"]
  - name: diagnostics
    patterns: ["diagnostics", "self test"]
  - name: git_status
    patterns: ["git status", "git status of {{target}}"]
  - name: git_pull
    patterns: ["git pull"]
  - name: run_tests
    patterns: ["run tests", "run tests for {{target}}"]
  - name: system_status
    patterns: ["system status"]
  - name: close_application
    patterns: ["close {{target}}"]
  - name: open_target
    patterns: ["open {{target}}", "launch {{target}}"]
  - name: greeting
    patterns: ["hello"]
  - name: create_reminder
    patterns:
      - "remind me to {{message}} every {{interval}}"
      - "remind me every {{interval}} to {{message}}"
  - name: cancel_reminder
    patterns:
      - "cancel my {{message}} reminder"
      - "cancel my reminder"
  - name: list_reminders
    patterns: ["list my reminders", "what are my reminders"]
  - name: acknowledge_reminder
    patterns: ["yes i did {{message}}", "yes", "okay", "ok"]
  - name: remember_note
    patterns: ["remember {{text}}"]
  - name: forget_note
    patterns: ["forget {{text}}"]
  - name: list_notes
    patterns: ["what do you remember", "list my notes"]
"""


class RecordingSpeaker:
    """A :class:`~speech.speak.Speaker` that remembers what it was told to say."""

    def __init__(self) -> None:
        self.said: list[str] = []
        self.closed = False
        self.stops = 0

    def say(self, text: str) -> None:
        self.said.append(text)

    def stop(self) -> None:
        self.stops += 1

    def shutdown(self) -> None:
        self.closed = True

    @property
    def last(self) -> str:
        return self.said[-1] if self.said else ""


class ScriptedListener:
    """Replays a fixed list of utterances, then falls silent."""

    def __init__(self, *utterances: str) -> None:
        self._queue = list(utterances)
        self.started = False
        self.stopped = False

    def start(self) -> None:
        self.started = True

    def listen(self) -> Any:
        from speech.listen import Transcript

        if not self._queue:
            return Transcript(text="", engine="test")
        return Transcript(text=self._queue.pop(0), confidence=1.0, engine="test")

    def stop(self) -> None:
        self.stopped = True


@pytest.fixture
def workspace_root(tmp_path: Path) -> Path:
    """A temporary stand-in for the developer's projects drive."""
    for name in ("Projects/Backend", "Projects/Frontend", "Downloads", "logs"):
        (tmp_path / name).mkdir(parents=True, exist_ok=True)
    return tmp_path


@pytest.fixture
def config_dir(workspace_root: Path) -> Path:
    """A ``config/`` directory wired to the temporary workspace."""
    directory = workspace_root / "config"
    directory.mkdir(exist_ok=True)

    def posix(*parts: str) -> str:
        return (workspace_root.joinpath(*parts)).as_posix()

    (directory / "settings.yaml").write_text(
        SETTINGS_TEMPLATE.format(root=workspace_root.as_posix(), log_dir=posix("logs")),
        encoding="utf-8",
    )
    (directory / "commands.yaml").write_text(
        COMMANDS_TEMPLATE.format(
            root=workspace_root.as_posix(),
            downloads=posix("Downloads"),
            backend=posix("Projects", "Backend"),
            frontend=posix("Projects", "Frontend"),
        ),
        encoding="utf-8",
    )
    return directory


@pytest.fixture
def config(config_dir: Path, workspace_root: Path) -> AppConfig:
    return load_config(config_dir, root_dir=workspace_root)


@pytest.fixture(scope="session")
def realistic_config(tmp_path_factory: pytest.TempPathFactory) -> AppConfig:
    """The **shipped** configuration, re-rooted at a temporary projects folder.

    Tests that assert on real wording should exercise the configuration users
    actually get, but the shipped paths (``E:\\``) belong to the developer's
    machine.  This copies the real files and points them at a scratch tree
    containing a couple of projects, so discovery and drives are live.
    """
    from utils.config import project_root

    root = tmp_path_factory.mktemp("realistic")
    repo = root / "repo"
    for name in ("sys", "frontend", "node_modules"):
        (repo / name).mkdir(parents=True)

    shipped = project_root() / "config"
    settings = (shipped / "settings.yaml").read_text(encoding="utf-8")
    commands = (shipped / "commands.yaml").read_text(encoding="utf-8")

    # Re-root by pattern rather than by literal, so this fixture keeps working
    # whatever drive the shipped configuration happens to point at.
    drive_root = re.compile(r'"[A-Za-z]:\\\\?"')
    drive_repo = re.compile(r'"[A-Za-z]:\\\\[^"]*"')

    commands = re.sub(
        r"^projects_root:.*$",
        f'projects_root: "{repo.as_posix()}"',
        commands,
        flags=re.MULTILINE,
    )
    commands = drive_root.sub(f'"{root.as_posix()}"', commands)
    commands = drive_repo.sub(f'"{repo.as_posix()}"', commands)
    settings = drive_root.sub(f'"{root.as_posix()}"', settings)
    settings = drive_repo.sub(f'"{repo.as_posix()}"', settings)
    # Give the discovered "sys" project the aliases from the specification.
    commands = commands.replace(
        "projects:\n  # The assistant itself",
        "projects:\n"
        "  sys:\n"
        "    display: Start Your Story\n"
        '    aliases: ["start your story", "story", "academy"]\n'
        "  # The assistant itself",
    )

    directory = root / "config"
    directory.mkdir()
    (directory / "settings.yaml").write_text(settings, encoding="utf-8")
    (directory / "commands.yaml").write_text(commands, encoding="utf-8")
    return load_config(directory, root_dir=root)


@pytest.fixture
def speaker() -> RecordingSpeaker:
    return RecordingSpeaker()


@pytest.fixture
def context(config: AppConfig, speaker: RecordingSpeaker) -> ExecutionContext:
    return ExecutionContext(config=config, speaker=speaker)


@pytest.fixture
def parser(config: AppConfig) -> RuleBasedParser:
    return create_parser(config)


@pytest.fixture
def planner(config: AppConfig) -> RuleBasedPlanner:
    return RuleBasedPlanner(config)


@pytest.fixture
def engine(context: ExecutionContext) -> ExecutionEngine:
    """An engine with no handlers - register what each test needs."""
    return ExecutionEngine(Dispatcher(), context, confirmations=AutoApproveConfirmation())
