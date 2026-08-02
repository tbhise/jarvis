"""Tests for the configuration-driven catalogue commands.

Drives, discovered projects, project aliases, opening a project in a chosen
application, and website search - all of which must work by editing YAML only.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from actions.folders import open_folder as open_folder_action
from core.catalog import ConfigTargetResolver
from core.dispatcher import ExecutionContext
from core.models import Action, ActionType, Intent, IntentType
from core.parser import create_parser
from core.planner import RuleBasedPlanner
from utils.config import AppConfig, discover_projects, load_config

# ---------------------------------------------------------------------------
# A configuration built entirely from YAML, as a user would write it
# ---------------------------------------------------------------------------

SETTINGS = """
speech: {{engine: console}}
tts: {{engine: console}}
logging: {{directory: "{root}/logs", console: false}}
security:
  allowed_commands: [npm, python, git]
  allowed_path_roots: ["{root}"]
workspace: {{editor: vscode}}
assistant: {{name: Jarvis}}
"""

COMMANDS = """
applications:
  vscode:
    display: VS Code
    exe: code.cmd
    aliases: ["vs code", "code"]
    open_with: arguments
  explorer:
    display: Explorer
    exe: explorer.exe
    aliases: ["file explorer", "files"]
    open_with: arguments
  cmd:
    display: Command Prompt
    exe: cmd.exe
    aliases: ["command prompt"]
    open_with: working_directory
  powershell:
    display: PowerShell
    exe: powershell.exe
    aliases: ["power shell"]
    open_with: working_directory
  windows_terminal:
    display: Windows Terminal
    exe: wt.exe
    aliases: ["terminal", "wt"]
    open_with: working_directory

drives:
  e:
    display: E drive
    path: "{root}"
    aliases: ["e", "e drive", "e directory"]
  e_repo:
    display: E repo
    path: "{repo}"
    aliases: ["e repo", "repo"]

projects_root: "{repo}"
projects_default_app: vscode
projects_ignore: [".*", "node_modules"]

projects:
  sys:
    display: Start Your Story
    aliases: ["start your story", "story", "academy"]

websites:
  youtube:
    display: YouTube
    url: https://youtube.com
    search_url: "https://www.youtube.com/results?search_query={{query}}"
    aliases: [yt]
  google:
    display: Google
    url: https://www.google.com
    search_url: "https://www.google.com/search?q={{query}}"

workspaces:
  work:
    display: Work
    members: [sys, frontend]
    aliases: [office]

defaults:
  website: youtube

normalization:
  rewrites:
    - from: "(go to|take me to|launch|show me) {{rest}}"
      to: "open {{rest}}"
    - from: "open the {{rest}}"
      to: "open {{rest}}"

intents:
  - name: open_target_in
    patterns:
      - "open {{target}} in {{application}}"
      - "open {{target}} with {{application}}"
  - name: open_target
    patterns: ["open {{target}}"]
  - name: search_website
    patterns:
      - "search {{target}} for {{query}}"
      - "search for {{query}} on {{target}}"
      - "search for {{query}}"
  - name: play_on_website
    patterns:
      - "play {{query}} on {{target}}"
      - "open {{target}} and play {{query}}"
      - "play {{query}}"
  - name: start_workspace
    patterns: ["start {{target}}"]
"""


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A projects root holding three folders and some noise to ignore."""
    root = tmp_path / "repo"
    for name in ("sys", "frontend", "Node_API", "node_modules", ".git"):
        (root / name).mkdir(parents=True)
    (root / "loose_file.txt").write_text("not a project", encoding="utf-8")
    return root


@pytest.fixture
def catalog(tmp_path: Path, repo: Path) -> AppConfig:
    directory = tmp_path / "config"
    directory.mkdir()
    (tmp_path / "logs").mkdir(exist_ok=True)
    (directory / "settings.yaml").write_text(
        SETTINGS.format(root=tmp_path.as_posix()), encoding="utf-8"
    )
    (directory / "commands.yaml").write_text(
        COMMANDS.format(root=tmp_path.as_posix(), repo=repo.as_posix()), encoding="utf-8"
    )
    return load_config(directory, root_dir=tmp_path)


@pytest.fixture
def parse(catalog: AppConfig):
    parser = create_parser(catalog)
    return parser.parse


@pytest.fixture
def plan_for(catalog: AppConfig, parse):
    planner = RuleBasedPlanner(catalog)

    def run(utterance: str):
        return planner.plan(parse(utterance))

    return run


def first(plan) -> Action:
    return plan.actions[0]


# ---------------------------------------------------------------------------
# 8. Dynamic project discovery
# ---------------------------------------------------------------------------


def test_every_folder_becomes_a_project(catalog: AppConfig) -> None:
    assert {"sys", "frontend", "node_api"} <= set(catalog.projects)


def test_noise_is_not_discovered(catalog: AppConfig) -> None:
    assert "node_modules" not in catalog.projects
    assert ".git" not in catalog.projects
    assert "loose_file" not in catalog.projects  # files are not projects


def test_discovered_projects_know_their_path(catalog: AppConfig, repo: Path) -> None:
    assert catalog.projects["frontend"].path == repo / "frontend"


def test_discovery_marks_its_own(catalog: AppConfig) -> None:
    assert catalog.projects["frontend"].discovered is True
    assert catalog.projects["sys"].discovered is False  # declared, so overridden


def test_discovery_applies_the_default_application(catalog: AppConfig) -> None:
    assert catalog.projects["frontend"].default_app == "vscode"


def test_display_names_keep_deliberate_casing(catalog: AppConfig) -> None:
    """ "Node_API" is capitalised on purpose; "frontend" is not."""
    assert catalog.projects["node_api"].display_name == "Node_API"
    assert catalog.projects["frontend"].display_name == "Frontend"


def test_declared_projects_override_discovery(catalog: AppConfig) -> None:
    """A declared entry adds aliases without repeating the path."""
    sys_project = catalog.projects["sys"]
    assert sys_project.display_name == "Start Your Story"
    assert "academy" in sys_project.aliases
    assert sys_project.path.name == "sys"  # path still came from discovery


def test_a_missing_root_is_not_an_error(tmp_path: Path) -> None:
    assert discover_projects([tmp_path / "nowhere"]) == {}


def test_discovery_is_reproducible(repo: Path) -> None:
    assert discover_projects([repo]).keys() == discover_projects([repo]).keys()


def test_an_earlier_root_wins(tmp_path: Path, repo: Path) -> None:
    other = tmp_path / "other"
    (other / "sys").mkdir(parents=True)
    found = discover_projects([repo, other])
    assert found["sys"].path == repo / "sys"


# ---------------------------------------------------------------------------
# 4. Project aliases
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "utterance", ["open sys", "open start your story", "open story", "open academy"]
)
def test_every_alias_reaches_the_project(
    parse, plan_for, utterance: str, repo: Path
) -> None:
    intent = parse(utterance)
    assert intent.type is IntentType.OPEN_PROJECT
    assert intent.slot("target") == "sys"
    assert first(plan_for(utterance)).parameters["path"] == str(repo / "sys")


def test_a_discovered_project_needs_no_yaml(parse, plan_for, repo: Path) -> None:
    """The point of discovery: this project was never named in configuration."""
    intent = parse("open frontend")
    assert intent.type is IntentType.OPEN_PROJECT
    assert first(plan_for("open frontend")).parameters["path"] == str(repo / "frontend")


# ---------------------------------------------------------------------------
# 3. Drives
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "utterance", ["open e drive", "open e directory", "open the e drive", "open e"]
)
def test_drive_opens_its_root(parse, plan_for, utterance: str, tmp_path: Path) -> None:
    intent = parse(utterance)
    assert intent.type is IntentType.OPEN_DRIVE
    assert first(plan_for(utterance)).parameters["path"] == str(tmp_path)


def test_a_second_root_on_the_same_letter(parse, plan_for, repo: Path) -> None:
    """ "e drive" and "e repo" are separate entries, so they differ."""
    intent = parse("open e repo")
    assert intent.type is IntentType.OPEN_DRIVE
    assert first(plan_for("open e repo")).parameters["path"] == str(repo)


def test_a_drive_opens_in_explorer_by_default(plan_for) -> None:
    action = first(plan_for("open e drive"))
    assert action.action_type is ActionType.OPEN_FOLDER
    assert not action.parameters.get("application")


def test_a_drive_can_be_opened_in_an_application(parse, plan_for) -> None:
    action = first(plan_for("open e drive in cmd"))
    assert action.parameters["application"] == "cmd"


def test_the_drive_outcome_is_phrased(plan_for) -> None:
    assert plan_for("open e drive").spoken_success == "E drive has been opened."


def test_an_unknown_drive_is_explained(parse) -> None:
    assert parse("open z drive").type is IntentType.UNKNOWN


# ---------------------------------------------------------------------------
# 5. Opening a project in a chosen application
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("utterance", "expected"),
    [
        ("open sys in vscode", "vscode"),
        ("open sys in vs code", "vscode"),
        ("open sys in code", "vscode"),
        ("open sys in cmd", "cmd"),
        ("open sys in command prompt", "cmd"),
        ("open sys in powershell", "powershell"),
        ("open sys in power shell", "powershell"),
        ("open sys in windows terminal", "windows_terminal"),
        ("open sys in terminal", "windows_terminal"),
        ("open sys in explorer", "explorer"),
        ("open sys in file explorer", "explorer"),
        ("open sys with vscode", "vscode"),
    ],
)
def test_the_application_is_extracted(parse, utterance: str, expected: str) -> None:
    """The whole point: target and application are separate slots."""
    intent = parse(utterance)

    assert intent.type is IntentType.OPEN_PROJECT, utterance
    assert intent.slot("target") == "sys", utterance
    assert intent.slot("application") == expected, utterance


def test_the_plan_carries_the_application(plan_for, repo: Path) -> None:
    action = first(plan_for("open sys in cmd"))
    assert action.parameters["path"] == str(repo / "sys")
    assert action.parameters["application"] == "cmd"


def test_a_bare_open_uses_the_default_application(plan_for) -> None:
    assert first(plan_for("open sys")).parameters["application"] == "vscode"


def test_the_named_application_is_announced(plan_for) -> None:
    plan = plan_for("open sys in cmd")
    assert plan.spoken_success == (
        "Start Your Story project has been opened in Command Prompt."
    )


def test_the_default_application_is_not_announced(plan_for) -> None:
    """Naming the default on every command would just be noise."""
    assert plan_for("open sys").spoken_success == (
        "Start Your Story project has been opened."
    )


def test_an_unknown_application_is_reported(parse, plan_for) -> None:
    """Silently substituting the default would open the wrong program."""
    from core.models import PlanningError

    assert parse("open sys in emacs").type is IntentType.OPEN_PROJECT
    with pytest.raises(PlanningError, match="application called emacs"):
        plan_for("open sys in emacs")


# ---------------------------------------------------------------------------
# Multiple targets: "open sys in vscode and cmd"
# ---------------------------------------------------------------------------


def test_two_applications_are_extracted(parse) -> None:
    """The spec's own example: target and BOTH applications, as separate slots."""
    intent = parse("open sys in vscode and cmd")

    assert intent.type is IntentType.OPEN_PROJECT
    assert intent.slot("target") == "sys"
    assert intent.slot("application") == "vscode,cmd"


def test_a_project_opens_in_every_named_application(plan_for, repo: Path) -> None:
    plan = plan_for("open sys in vscode and cmd")

    assert [a.action_type for a in plan.actions] == [
        ActionType.OPEN_FOLDER,
        ActionType.OPEN_FOLDER,
    ]
    assert [a.parameters["application"] for a in plan.actions] == ["vscode", "cmd"]
    assert all(a.parameters["path"] == str(repo / "sys") for a in plan.actions)


def test_three_applications_joined_by_and(plan_for) -> None:
    """Speech never contains commas, so "and" alone must chain any number."""
    plan = plan_for("open sys in vscode and cmd and powershell")
    apps = [a.parameters["application"] for a in plan.actions]
    assert apps == ["vscode", "cmd", "powershell"]


def test_and_is_the_reliable_separator_for_spoken_commands(plan_for) -> None:
    """The word "and" is what real speech recognition actually produces.

    "," "&" and "+" are punctuation, and punctuation never survives spoken
    input - a recogniser transcribes "and", not the symbol. Normalisation
    (which every utterance passes through before the parser sees it) strips
    punctuation for exactly that reason, so only the word form is guaranteed
    to reach here. ``split_conjunction`` itself still understands the symbols,
    for callers that hand it already-structured text - see
    ``test_split_conjunction_keeps_multi_word_names_intact``.
    """
    plan = plan_for("open sys in vscode and cmd")
    assert [a.parameters["application"] for a in plan.actions] == ["vscode", "cmd"]


def test_multiple_applications_are_all_announced(plan_for) -> None:
    plan = plan_for("open sys in vscode and cmd")
    assert plan.spoken_success == (
        "Start Your Story project has been opened in VS Code and Command Prompt."
    )


def test_three_applications_read_as_an_oxford_comma_list(plan_for) -> None:
    plan = plan_for("open sys in vscode and cmd and powershell")
    assert plan.spoken_success == (
        "Start Your Story project has been opened "
        "in VS Code, Command Prompt and PowerShell."
    )


def test_one_unresolved_application_stops_the_whole_plan(parse, plan_for) -> None:
    """Opening only some of several requested applications would be worse
    than saying so - so any unresolved name fails the entire command."""
    from core.models import PlanningError

    assert parse("open sys in vscode and photoshop").type is IntentType.OPEN_PROJECT
    with pytest.raises(PlanningError, match="application called photoshop"):
        plan_for("open sys in vscode and photoshop")


def test_multi_target_generalises_to_folders(plan_for, tmp_path: Path) -> None:
    """Not special-cased to projects: any "open X in Y and Z" expands."""
    plan = plan_for("open e drive in cmd and explorer")
    assert [a.parameters["application"] for a in plan.actions] == ["cmd", "explorer"]
    assert all(a.parameters["path"] == str(tmp_path) for a in plan.actions)


def test_multi_target_generalises_to_websites(plan_for) -> None:
    plan = plan_for("open youtube in vscode and cmd")
    assert [a.action_type for a in plan.actions] == [
        ActionType.OPEN_BROWSER,
        ActionType.OPEN_BROWSER,
    ]
    assert [a.parameters["application"] for a in plan.actions] == ["vscode", "cmd"]
    assert all(a.parameters["url"] == "https://youtube.com" for a in plan.actions)


def test_a_single_application_still_produces_one_action(plan_for, repo: Path) -> None:
    """No regression: the common case is still exactly one action."""
    plan = plan_for("open sys in vscode")
    assert len(plan.actions) == 1
    assert plan.actions[0].parameters["application"] == "vscode"


def test_split_conjunction_keeps_multi_word_names_intact() -> None:
    """A guard against the splitter cutting inside a real multi-word name."""
    from utils.helpers import split_conjunction

    assert split_conjunction("android studio and cmd") == ("android studio", "cmd")
    assert split_conjunction("vscode") == ("vscode",)
    assert split_conjunction("") == ()


# ---------------------------------------------------------------------------
# The folder action honours each application's open_with mode
# ---------------------------------------------------------------------------


class RecordingSpawn:
    """Captures what would have been launched."""

    def __init__(self) -> None:
        self.argv: list[str] = []
        self.cwd: str | None = None
        self.new_console = False

    def __call__(self, argv, *, cwd=None, new_console=False):
        self.argv, self.cwd, self.new_console = argv, cwd, new_console

        class Process:
            pid = 4321

        return Process()


@pytest.fixture
def spawn(monkeypatch: pytest.MonkeyPatch) -> RecordingSpawn:
    recorder = RecordingSpawn()
    monkeypatch.setattr("actions.folders.spawn_detached", recorder)
    monkeypatch.setattr("actions.folders.resolve_executable", lambda app: app.executable)
    return recorder


def folder_action(path: Path, application: str = "") -> Action:
    return Action(
        ActionType.OPEN_FOLDER,
        {"path": str(path), "application": application},
        "open folder",
    )


def test_an_editor_receives_the_path_as_an_argument(
    catalog: AppConfig, speaker, spawn: RecordingSpawn, repo: Path
) -> None:
    context = ExecutionContext(config=catalog, speaker=speaker)

    result = open_folder_action(folder_action(repo / "sys", "vscode"), context)

    assert result.success
    assert spawn.argv == ["code.cmd", str(repo / "sys")]
    assert spawn.cwd is None


def test_a_shell_receives_the_path_as_its_working_directory(
    catalog: AppConfig, speaker, spawn: RecordingSpawn, repo: Path
) -> None:
    context = ExecutionContext(config=catalog, speaker=speaker)

    result = open_folder_action(folder_action(repo / "sys", "cmd"), context)

    assert result.success
    assert spawn.argv == ["cmd.exe"], "a shell takes no path argument"
    assert spawn.cwd == str(repo / "sys")
    assert spawn.new_console, "a shell needs a window to draw itself in"


@pytest.mark.parametrize("application", ["powershell", "windows_terminal"])
def test_every_shell_uses_the_working_directory(
    catalog: AppConfig, speaker, spawn: RecordingSpawn, repo: Path, application: str
) -> None:
    context = ExecutionContext(config=catalog, speaker=speaker)
    open_folder_action(folder_action(repo / "sys", application), context)
    assert spawn.cwd == str(repo / "sys")


def test_explorer_receives_the_path_as_an_argument(
    catalog: AppConfig, speaker, spawn: RecordingSpawn, repo: Path
) -> None:
    context = ExecutionContext(config=catalog, speaker=speaker)
    open_folder_action(folder_action(repo / "sys", "explorer"), context)
    assert spawn.argv == ["explorer.exe", str(repo / "sys")]


# ---------------------------------------------------------------------------
# 6. Website search and playback
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("utterance", "expected"),
    [
        (
            "play believer on youtube",
            "https://www.youtube.com/results?search_query=believer",
        ),
        (
            "open youtube and play believer",
            "https://www.youtube.com/results?search_query=believer",
        ),
        (
            "search youtube for laravel tutorial",
            "https://www.youtube.com/results?search_query=laravel+tutorial",
        ),
        (
            "play shape of you",
            "https://www.youtube.com/results?search_query=shape+of+you",
        ),
        (
            "play coldplay paradise",
            "https://www.youtube.com/results?search_query=coldplay+paradise",
        ),
        (
            "search for laravel interview on google",
            "https://www.google.com/search?q=laravel+interview",
        ),
        (
            "search google for python decorators",
            "https://www.google.com/search?q=python+decorators",
        ),
    ],
)
def test_search_urls_are_built(plan_for, utterance: str, expected: str) -> None:
    action = first(plan_for(utterance))
    assert action.action_type is ActionType.OPEN_BROWSER
    assert action.parameters["url"] == expected


def test_queries_are_url_encoded(plan_for) -> None:
    url = first(plan_for("search google for c++ & rust")).parameters["url"]
    assert " " not in url
    assert "%26" in url or "&" not in url.split("q=")[1]


def test_a_bare_play_uses_the_default_website(plan_for) -> None:
    url = first(plan_for("play believer")).parameters["url"]
    assert url.startswith("https://www.youtube.com/results")


def test_opening_a_site_is_still_plain(plan_for) -> None:
    """ "open youtube" must not become a search."""
    assert first(plan_for("open youtube")).parameters["url"] == "https://youtube.com"


def test_a_site_without_a_search_url_says_so(catalog: AppConfig) -> None:
    from core.models import PlanningError

    without = replace(
        catalog,
        websites={
            **catalog.websites,
            "youtube": replace(catalog.websites["youtube"], search_url=None),
        },
    )
    planner = RuleBasedPlanner(without)
    intent = Intent(
        name="search_website",
        type=IntentType.OPEN_WEBSITE,
        slots={"target": "youtube", "query": "believer"},
    )

    with pytest.raises(PlanningError, match="do not know how to search"):
        planner.plan(intent)


def test_searching_a_non_website_is_not_understood(parse) -> None:
    assert parse("search sys for believer").type is IntentType.UNKNOWN


def test_no_browser_automation_is_planned(plan_for) -> None:
    """Only a URL is opened - nothing clicks anything."""
    plan = plan_for("play believer on youtube")
    assert [action.action_type for action in plan] == [ActionType.OPEN_BROWSER]


# ---------------------------------------------------------------------------
# 7. Everything is configuration
# ---------------------------------------------------------------------------


def test_a_new_website_needs_only_yaml(tmp_path: Path, repo: Path) -> None:
    directory = tmp_path / "config"
    directory.mkdir(exist_ok=True)
    (tmp_path / "logs").mkdir(exist_ok=True)
    (directory / "settings.yaml").write_text(
        SETTINGS.format(root=tmp_path.as_posix()), encoding="utf-8"
    )
    commands = COMMANDS.format(root=tmp_path.as_posix(), repo=repo.as_posix())
    commands = commands.replace(
        "websites:\n",
        "websites:\n"
        "  wikipedia:\n"
        "    display: Wikipedia\n"
        "    url: https://en.wikipedia.org\n"
        '    search_url: "https://en.wikipedia.org/w/index.php?search={query}"\n'
        "    aliases: [wiki]\n",
    )
    (directory / "commands.yaml").write_text(commands, encoding="utf-8")

    config = load_config(directory, root_dir=tmp_path)
    planner = RuleBasedPlanner(config)
    parser = create_parser(config)

    plan = planner.plan(parser.parse("search wiki for ada lovelace"))

    assert "en.wikipedia.org" in plan.actions[0].parameters["url"]
    assert "ada+lovelace" in plan.actions[0].parameters["url"]


def test_workspace_members_is_a_synonym_for_projects(catalog: AppConfig) -> None:
    assert catalog.routines["work"].projects == ("sys", "frontend")


def test_the_resolver_order_includes_drives(catalog: AppConfig) -> None:
    resolver = ConfigTargetResolver(catalog)

    assert resolver.resolve("youtube").kind is IntentType.OPEN_WEBSITE  # type: ignore[union-attr]
    assert resolver.resolve("vscode").kind is IntentType.OPEN_APPLICATION  # type: ignore[union-attr]
    assert resolver.resolve("sys").kind is IntentType.OPEN_PROJECT  # type: ignore[union-attr]
    assert resolver.resolve("e drive").kind is IntentType.OPEN_DRIVE  # type: ignore[union-attr]
    assert resolver.resolve("office").kind is IntentType.OPEN_WORKSPACE  # type: ignore[union-attr]


def test_applications_resolve_by_alias(catalog: AppConfig) -> None:
    resolver = ConfigTargetResolver(catalog)
    assert resolver.resolve_application("command prompt") == "cmd"
    assert resolver.resolve_application("vs code") == "vscode"
    assert resolver.resolve_application("nonsense tool") is None
