"""Planning: :class:`Intent` -> :class:`Plan`.

A planner decides *what should happen*; it never performs I/O and never
executes anything.  That separation is what lets an LLM planner drop in later
(:mod:`llm.planner`) without touching the execution engine: both planners emit
the same validated ``Action`` objects.

Intent handlers are plain functions registered in a dictionary, so adding a
command means adding one function plus a pattern in ``commands.yaml`` -
no subclassing, no changes to this module's control flow.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from typing import Protocol, runtime_checkable
from urllib.parse import quote_plus

from core.history import HistoryReader, NullCommandHistory
from core.logger import get_logger
from core.memory import MemoryService
from core.models import Action, ActionType, Intent, Plan, PlanningError
from core.reminders import parse_interval
from utils.config import AppConfig, ProjectConfig

__all__ = [
    "FallbackPlanner",
    "IntentHandler",
    "PlanDraft",
    "Planner",
    "RuleBasedPlanner",
    "default_intent_handlers",
]

_LOGGER = get_logger(__name__)


@dataclass(frozen=True, slots=True)
class PlanDraft:
    """Actions plus how the outcome should be described.

    A handler returns this instead of a bare list when it knows how the result
    should sound - "Backend workspace is ready." - so the phrasing lives with
    the intent rather than in a trailing ``speak`` action that would double up
    with the assistant's own feedback.
    """

    actions: list[Action]
    spoken_success: str = ""
    spoken_failure: str = ""


#: An intent handler turns one intent into the actions that satisfy it.  It may
#: return a bare list, or a :class:`PlanDraft` when it wants to phrase the
#: outcome as well.
IntentHandler = Callable[[Intent, AppConfig], "list[Action] | PlanDraft"]

#: How many past commands "what have I run?" reads back.
_RECENT_COMMAND_LIMIT = 3


@runtime_checkable
class Planner(Protocol):
    """Produces an executable plan for an intent."""

    def plan(self, intent: Intent) -> Plan:
        """Return the actions that satisfy *intent* (possibly empty)."""


# ---------------------------------------------------------------------------
# Action builders - small, reusable, side effect free
# ---------------------------------------------------------------------------


def speak(text: str) -> Action:
    return Action(
        action_type=ActionType.SPEAK,
        parameters={"text": text},
        description=f"Say: {text}",
    )


def open_application(name: str, arguments: Iterable[str] = ()) -> Action:
    args = [str(item) for item in arguments]
    suffix = f" with {' '.join(args)}" if args else ""
    return Action(
        action_type=ActionType.OPEN_APPLICATION,
        parameters={"application": name, "arguments": args},
        description=f"Open {name}{suffix}",
    )


def open_folder(path: str, *, target: str = "explorer", application: str = "") -> Action:
    """Open *path*.

    With no ``application`` this is File Explorer.  Otherwise the application's
    configured ``open_with`` mode decides whether the path is passed as an
    argument (editors) or becomes the working directory (shells).
    """
    return Action(
        action_type=ActionType.OPEN_FOLDER,
        parameters={"path": path, "target": target, "application": application},
        description=f"Open folder {path} in {application or target}",
    )


def open_terminal(cwd: str, *, command: str = "", terminal: str = "") -> Action:
    return Action(
        action_type=ActionType.OPEN_TERMINAL,
        parameters={"cwd": cwd, "command": command, "terminal": terminal},
        description=f"Open a terminal at {cwd}",
    )


def run_command(
    command: str, *, cwd: str, background: bool = False, label: str = ""
) -> Action:
    return Action(
        action_type=ActionType.RUN_COMMAND,
        parameters={
            "command": command,
            "cwd": cwd,
            "background": background,
            "label": label or command,
        },
        description=f"Run '{command}' in {cwd}",
    )


def wait_for_port(port: int, *, label: str = "") -> Action:
    return Action(
        action_type=ActionType.WAIT_FOR_PORT,
        parameters={"port": port, "label": label},
        description=f"Wait for port {port} to accept connections",
        critical=False,
    )


def open_browser(url: str, *, application: str = "") -> Action:
    return Action(
        action_type=ActionType.OPEN_BROWSER,
        parameters={"url": url, "application": application},
        description=f"Open {url} in {application or 'the browser'}",
    )


# ---------------------------------------------------------------------------
# Resolution helpers
# ---------------------------------------------------------------------------


def _resolve_project(
    intent: Intent, config: AppConfig, slot: str = "target"
) -> ProjectConfig:
    """Find the project named in the utterance, else the configured default."""
    spoken = intent.slot(slot)
    if spoken:
        project = config.find_project(spoken)
        if project is not None:
            return project
        raise PlanningError(f"I do not have a project called {spoken}")

    default = config.defaults.project
    if default and default in config.projects:
        return config.projects[default]
    raise PlanningError("Tell me which project you mean")


def _requested_applications(intent: Intent, config: AppConfig) -> tuple[str, ...]:
    """The application(s) named in "open X in Y [and Z ...]", if any.

    The parser has already resolved each name to a configuration key, comma
    joined; a value that survived unresolved means the user asked for
    something we do not have, and quietly dropping it - or opening only some
    of several requested applications - would be worse than saying so.

    Returns:
        Zero or more configured application keys, in the order they were
        spoken.  Empty when the command named no application at all.

    Raises:
        PlanningError: When any named application is not configured.
    """
    raw = intent.slot("application")
    if not raw:
        return ()
    names = tuple(part.strip() for part in raw.split(",") if part.strip())
    for name in names:
        if name not in config.applications:
            raise PlanningError(f"I do not have an application called {name}")
    return names


def _display_names(keys: Iterable[str], config: AppConfig) -> str:
    """Join application display names for speech: "VS Code and Command Prompt".

    Three or more reads as an Oxford-comma list: "A, B and C".
    """
    names = [config.applications[key].display_name for key in keys]
    if len(names) <= 1:
        return "".join(names)
    return f"{', '.join(names[:-1])} and {names[-1]}"


def _workspace_actions(project: ProjectConfig, config: AppConfig) -> list[Action]:
    """The canonical "bring this project up" sequence.

    Every step is individually switchable from ``settings.yaml`` so the routine
    can be trimmed without touching code.
    """
    workspace = config.workspace
    actions: list[Action] = []

    if workspace.open_editor and workspace.editor in config.applications:
        actions.append(open_application(workspace.editor))

    if workspace.open_folder:
        actions.append(
            open_folder(
                str(project.path),
                target="editor" if workspace.editor else "explorer",
                application=workspace.editor,
            )
        )

    if workspace.open_terminal:
        actions.append(open_terminal(str(project.path), terminal=workspace.terminal))

    if workspace.run_start_command and project.start:
        actions.append(
            run_command(
                project.start,
                cwd=str(project.path),
                background=True,
                label=f"{project.name}-server",
            )
        )

    if workspace.wait_for_port and project.port:
        actions.append(wait_for_port(project.port, label=project.spoken_name))

    if workspace.open_browser and project.browser:
        actions.append(open_browser(project.browser))

    # No trailing speak action: the assistant announces the outcome once, and
    # a group of three projects should not say "ready" three times.
    return actions


# ---------------------------------------------------------------------------
# Intent handlers
# ---------------------------------------------------------------------------


def handle_open_target(intent: Intent, config: AppConfig) -> list[Action]:
    """The unresolved "open X" fallback.

    Classification happens in the parser, so reaching this handler means the
    catalogue had nothing matching.  Its only job is to phrase that for a human.
    """
    spoken = intent.slot("spoken") or intent.slot("target")
    if not spoken:
        raise PlanningError("Tell me what to open")
    raise PlanningError(f"I do not know what {spoken} is")


def handle_open_website(intent: Intent, config: AppConfig) -> list[Action]:
    """ "open youtube" - the parser already resolved the URL.

    "open youtube in chrome and firefox" opens it in both: one action per
    named application, the same pattern every other "open X in Y" handler uses.
    """
    url = intent.slot("url")
    name = intent.slot("target")

    if not url:
        # Reached only if an LLM planner or a hand written intent supplies a
        # bare name; resolve it the same way the parser would.
        website = config.find_website(name)
        if website is None:
            raise PlanningError(f"I do not have a website called {name or 'that'}")
        url, name = website.url, website.name

    targets = _requested_applications(intent, config)
    if not targets:
        return [open_browser(url)]
    return [open_browser(url, application=app) for app in targets]


def handle_website_query(intent: Intent, config: AppConfig) -> list[Action]:
    """ "search youtube for X", "play X on youtube" - build the search URL.

    No browser automation: the query is URL encoded into the site's configured
    ``search_url`` and the browser is pointed straight at it.
    """
    query = intent.slot("query")
    if not query:
        raise PlanningError("Tell me what to search for")

    spoken = intent.slot("target") or config.defaults.website or ""
    website = config.find_website(spoken) if spoken else None
    if website is None:
        raise PlanningError(
            f"I do not have a website called {spoken}"
            if spoken
            else "Tell me which site to search"
        )

    if not website.search_url:
        raise PlanningError(f"I do not know how to search {website.display_name}")

    url = website.search_url.format(query=quote_plus(query))
    targets = _requested_applications(intent, config)
    if not targets:
        return [open_browser(url)]
    return [open_browser(url, application=app) for app in targets]


def handle_open_drive(intent: Intent, config: AppConfig) -> PlanDraft:
    """ "open e drive" - a configured root, opened like a folder.

    "open e drive in cmd and explorer" opens it in both.
    """
    spoken = intent.slot("target")
    drive = config.find_drive(spoken)
    if drive is None:
        raise PlanningError(f"I do not have a drive called {spoken}")

    targets = _requested_applications(intent, config)
    actions = (
        [open_folder(str(drive.path), application=app) for app in targets]
        if targets
        else [open_folder(str(drive.path))]
    )

    return PlanDraft(
        actions=actions,
        spoken_success=f"{drive.display_name} has been opened.",
        spoken_failure=f"Sorry, I couldn't open {drive.display_name}.",
    )


def handle_open_application(intent: Intent, config: AppConfig) -> list[Action]:
    spoken = intent.slot("target")
    application = config.find_application(spoken)
    if application is None:
        raise PlanningError(f"I do not have an application called {spoken}")
    return [open_application(application.name)]


def handle_open_project(intent: Intent, config: AppConfig) -> PlanDraft:
    """ "open backend" - opens the project folder in the configured editor."""
    project = config.find_project(intent.slot("target"))
    if project is None:
        raise PlanningError(f"I do not have a project called {intent.slot('target')}")

    # Explicit "in <app> [and <app> ...]" wins, then the project's own
    # default_app, then the configured editor.  One action per application, so
    # "open sys in vscode and cmd" opens both rather than only the last one.
    requested = _requested_applications(intent, config)
    targets = requested or (project.default_app or config.workspace.editor,)

    actions = [
        open_folder(str(project.path), target="editor", application=app) for app in targets
    ]

    # Only name the application(s) when the user asked for them; announcing
    # the default on every plain "open sys" would just be noise.
    suffix = f" in {_display_names(requested, config)}" if requested else ""

    return PlanDraft(
        actions=actions,
        spoken_success=f"{project.display_name} project has been opened{suffix}.",
        spoken_failure=f"Sorry, I couldn't open the {project.display_name} project.",
    )


def handle_open_folder(intent: Intent, config: AppConfig) -> list[Action]:
    spoken = intent.slot("target")
    path = config.find_location(spoken)
    if path is None:
        raise PlanningError(f"I do not have a folder called {spoken}")
    targets = _requested_applications(intent, config)
    if not targets:
        return [open_folder(str(path))]
    return [open_folder(str(path), application=app) for app in targets]


def handle_start_workspace(intent: Intent, config: AppConfig) -> PlanDraft:
    """ "start <name>" - a workspace group if there is one, else a project.

    Groups are checked first so that a group called ``work`` wins over fuzzy
    matching against a project with a similar name.
    """
    spoken = intent.slot("target")
    if spoken:
        routine = config.find_routine(spoken)
        if routine is not None:
            return handle_routine(intent, config)

    project = _resolve_project(intent, config)
    return PlanDraft(
        actions=_workspace_actions(project, config),
        spoken_success=f"{project.display_name} workspace is ready.",
        spoken_failure=f"Sorry, I couldn't start the {project.display_name} workspace.",
    )


def handle_open_terminal(intent: Intent, config: AppConfig) -> list[Action]:
    spoken = intent.slot("target")
    location = config.find_location(spoken) if spoken else None
    cwd = (
        str(location) if location else str(config.defaults.terminal_path or config.root_dir)
    )
    return [open_terminal(cwd, terminal=config.workspace.terminal)]


def handle_git_status(intent: Intent, config: AppConfig) -> list[Action]:
    project = _resolve_project(intent, config)
    return [
        Action(
            action_type=ActionType.GIT_STATUS,
            parameters={"path": str(project.path), "project": project.spoken_name},
            description=f"Check git status of {project.spoken_name}",
        )
    ]


def handle_git_pull(intent: Intent, config: AppConfig) -> list[Action]:
    project = _resolve_project(intent, config)
    return [
        Action(
            action_type=ActionType.GIT_PULL,
            parameters={"path": str(project.path), "project": project.spoken_name},
            description=f"Pull latest changes for {project.spoken_name}",
            requires_confirmation=True,
        )
    ]


def handle_run_tests(intent: Intent, config: AppConfig) -> list[Action]:
    project = _resolve_project(intent, config)
    if not project.test_command:
        raise PlanningError(f"No test command is configured for {project.spoken_name}")
    return [
        speak(f"Running tests for {project.spoken_name}."),
        Action(
            action_type=ActionType.RUN_TESTS,
            parameters={
                "command": project.test_command,
                "cwd": str(project.path),
                "project": project.spoken_name,
            },
            description=f"Run tests for {project.spoken_name}",
        ),
    ]


def handle_system_status(intent: Intent, config: AppConfig) -> list[Action]:
    return [
        Action(
            action_type=ActionType.SYSTEM_STATUS,
            parameters={},
            description="Report CPU, memory and disk usage",
        )
    ]


def handle_close_application(intent: Intent, config: AppConfig) -> list[Action]:
    spoken = intent.slot("target")
    application = config.find_application(spoken)
    if application is None:
        raise PlanningError(f"I do not have an application called {spoken}")
    return [
        Action(
            action_type=ActionType.CLOSE_APPLICATION,
            parameters={"application": application.name},
            description=f"Close {application.spoken_name}",
            requires_confirmation=True,
        )
    ]


def handle_routine(intent: Intent, config: AppConfig) -> PlanDraft:
    """ "start work" - a workspace group declared in ``commands.yaml``.

    Every project in the group gets the same seven step bring-up a single
    project gets, so one phrase can launch a whole environment.
    """
    name = intent.slot("routine") or intent.slot("target") or "work"
    routine = config.find_routine(name)
    if routine is None:
        raise PlanningError(f"I do not have a routine called {name}")

    actions: list[Action] = []
    if routine.speak:
        actions.append(speak(routine.speak))
    for application_name in routine.applications:
        application = config.applications.get(application_name)
        if application is None:
            raise PlanningError(
                f"Routine {routine.name} refers to unknown application {application_name}"
            )
        actions.append(open_application(application.name))
    for folder_name in routine.folders:
        folder = config.folders.get(folder_name)
        if folder is None:
            raise PlanningError(
                f"Routine {routine.name} refers to unknown folder {folder_name}"
            )
        actions.append(open_folder(str(folder.path)))
    for project_name in routine.projects:
        project = config.projects.get(project_name)
        if project is None:
            raise PlanningError(
                f"Routine {routine.name} refers to unknown project {project_name}"
            )
        actions.extend(_workspace_actions(project, config))

    # `done_message` is the group's own wording for a good outcome, so it
    # becomes the spoken feedback rather than a trailing speak action.
    return PlanDraft(
        actions=actions,
        spoken_success=routine.done_message
        or f"{routine.display_name} workspace is ready.",
        spoken_failure=f"Sorry, I couldn't start the {routine.display_name} workspace.",
    )


def handle_greeting(intent: Intent, config: AppConfig) -> list[Action]:
    return [speak(config.assistant.acknowledgement)]


def handle_diagnostics(intent: Intent, config: AppConfig) -> list[Action]:
    return [
        Action(
            action_type=ActionType.DIAGNOSTICS,
            parameters={},
            description="Run self diagnostics",
        )
    ]


# ---------------------------------------------------------------------------
# Reminders
# ---------------------------------------------------------------------------
#
# Creation is validated here, at plan time, exactly like every other command:
# an interval that does not parse is a planning error, not something the
# executor discovers.  Cancel/list/acknowledge, by contrast, depend on *live*
# reminder state (which reminders currently exist, which are nagging) that
# only the executor can see via ``context.reminders`` - the planner has no
# access to it, by design, the same way it has no access to running processes
# or the filesystem.  Those three simply build the Action and let the handler
# in ``actions/reminders.py`` report success or a friendly failure.


def handle_create_reminder(intent: Intent, config: AppConfig) -> list[Action]:
    """ "remind me to drink water every hour"."""
    message = intent.slot("message")
    if not message:
        raise PlanningError("Tell me what to remind you about")

    interval_text = intent.slot("interval")
    interval_seconds = parse_interval(interval_text) if interval_text else None
    if interval_seconds is None:
        raise PlanningError(
            "I did not understand that interval. Try 'every hour' or 'every 30 minutes'."
        )

    return [
        Action(
            action_type=ActionType.CREATE_REMINDER,
            parameters={"message": message, "interval_seconds": interval_seconds},
            description=f"Remind to {message} every {interval_text}",
        )
    ]


def handle_cancel_reminder(intent: Intent, config: AppConfig) -> list[Action]:
    """ "cancel my water reminder" - matched against live reminders at run time."""
    return [
        Action(
            action_type=ActionType.CANCEL_REMINDER,
            parameters={"message": intent.slot("message")},
            description="Cancel a reminder",
        )
    ]


def handle_list_reminders(intent: Intent, config: AppConfig) -> list[Action]:
    return [
        Action(
            action_type=ActionType.LIST_REMINDERS,
            parameters={},
            description="List active reminders",
        )
    ]


def handle_acknowledge_reminder(intent: Intent, config: AppConfig) -> list[Action]:
    """ "yes" - clears whichever reminder(s) are currently nagging."""
    return [
        Action(
            action_type=ActionType.ACKNOWLEDGE_REMINDER,
            parameters={"message": intent.slot("message")},
            description="Acknowledge a reminder",
        )
    ]


# ---------------------------------------------------------------------------
# Notes
# ---------------------------------------------------------------------------
#
# Same shape as reminders: creation is plan-time, "forget"/"list" depend on
# live state (which notes currently exist) that only ``context.memory`` can
# see, so they just build the Action and let ``actions/memory.py`` answer.


def handle_remember_note(intent: Intent, config: AppConfig) -> list[Action]:
    """ "remember my VPS IP is 1.2.3.4"."""
    text = intent.slot("text")
    if not text:
        raise PlanningError("Tell me what to remember")
    return [
        Action(
            action_type=ActionType.REMEMBER_NOTE,
            parameters={"text": text},
            description=f"Remember: {text}",
        )
    ]


def handle_forget_note(intent: Intent, config: AppConfig) -> list[Action]:
    """ "forget my VPS IP" - matched against live notes at run time."""
    text = intent.slot("text")
    if not text:
        raise PlanningError("Tell me what to forget")
    return [
        Action(
            action_type=ActionType.FORGET_NOTE,
            parameters={"text": text},
            description="Forget a note",
        )
    ]


def handle_list_notes(intent: Intent, config: AppConfig) -> list[Action]:
    return [
        Action(action_type=ActionType.LIST_NOTES, parameters={}, description="List notes")
    ]


def default_intent_handlers() -> dict[str, IntentHandler]:
    """The built-in intent -> handler registry.

    Extend it by passing extra entries to :class:`RuleBasedPlanner`.
    """
    return {
        # The polymorphic fallback, plus one handler per typed intent.
        "open_target": handle_open_target,
        "open_application": handle_open_application,
        "open_website": handle_open_website,
        "search_website": handle_website_query,
        "play_on_website": handle_website_query,
        "open_project": handle_open_project,
        "open_drive": handle_open_drive,
        "open_folder": handle_open_folder,
        "open_workspace": handle_routine,
        "open_terminal": handle_open_terminal,
        "start_workspace": handle_start_workspace,
        "git_status": handle_git_status,
        "git_pull": handle_git_pull,
        "run_tests": handle_run_tests,
        "system_status": handle_system_status,
        "close_application": handle_close_application,
        "routine": handle_routine,
        "greeting": handle_greeting,
        "diagnostics": handle_diagnostics,
        "create_reminder": handle_create_reminder,
        "cancel_reminder": handle_cancel_reminder,
        "list_reminders": handle_list_reminders,
        "acknowledge_reminder": handle_acknowledge_reminder,
        "remember_note": handle_remember_note,
        "forget_note": handle_forget_note,
        "list_notes": handle_list_notes,
    }


# ---------------------------------------------------------------------------
# Planners
# ---------------------------------------------------------------------------


class RuleBasedPlanner:
    """Deterministic planner driven by the intent handler registry."""

    def __init__(
        self,
        config: AppConfig,
        handlers: Mapping[str, IntentHandler] | None = None,
        history: HistoryReader | None = None,
        memory: MemoryService | None = None,
    ) -> None:
        self._config = config
        self._history = history or NullCommandHistory()
        self._memory = memory
        self._handlers: dict[str, IntentHandler] = {
            **default_intent_handlers(),
            # Bound methods satisfy IntentHandler, so history/memory stay
            # injected rather than reached for through a global.
            "last_command": self._handle_last_command,
            "recent_commands": self._handle_recent_commands,
            "activity_today": self._handle_activity_today,
            "activity_yesterday": self._handle_activity_yesterday,
            "recent_projects_query": self._handle_recent_projects_query,
            **(handlers or {}),
        }

    def _handle_last_command(self, intent: Intent, config: AppConfig) -> list[Action]:
        """ "what did I just run?" - answered from history, no model needed."""
        previous = self._history.last()
        if previous is None:
            return [speak("I have not run anything yet.")]

        outcome = "successfully" if previous.success else "but it failed"
        when = previous.spoken_time
        parts = [f"You last ran {previous.command}"]
        if when:
            parts.append(when)
        parts.append(outcome)
        return [speak(" ".join(parts) + ".")]

    def _handle_recent_commands(self, intent: Intent, config: AppConfig) -> list[Action]:
        """ "what have I run?" - the last few commands, oldest read first."""
        entries = self._history.recent(limit=_RECENT_COMMAND_LIMIT)
        if not entries:
            return [speak("I have not run anything yet.")]
        listed = ", ".join(entry.command for entry in reversed(entries))
        return [speak(f"Recently you ran: {listed}.")]

    def _handle_activity_today(self, intent: Intent, config: AppConfig) -> list[Action]:
        """ "what did I do today?" - read from the conversation log."""
        return [speak(self._activity_summary(days_ago=0, label="today"))]

    def _handle_activity_yesterday(self, intent: Intent, config: AppConfig) -> list[Action]:
        """ "what did I do yesterday?" """
        return [speak(self._activity_summary(days_ago=1, label="yesterday"))]

    def _activity_summary(self, *, days_ago: int, label: str) -> str:
        if self._memory is None:
            return "I don't have any memory of that yet."
        from datetime import UTC, datetime, timedelta

        day = datetime.now(UTC) - timedelta(days=days_ago)
        entries = self._memory.conversations_on(day)
        commands = [e["transcript"] for e in reversed(entries) if e.get("intent")]
        if not commands:
            return f"I don't have anything recorded for {label}."
        return f"{label.capitalize()} you: " + ", ".join(commands) + "."

    def _handle_recent_projects_query(
        self, intent: Intent, config: AppConfig
    ) -> list[Action]:
        """ "what project did I open yesterday?" / "...today?" """
        if self._memory is None:
            return [speak("I don't have any memory of that yet.")]
        from datetime import UTC, datetime, timedelta

        spoken_day = intent.slot("day").lower()
        days_ago = 1 if "yesterday" in spoken_day else 0
        day = datetime.now(UTC) - timedelta(days=days_ago)
        label = "yesterday" if days_ago else "today"

        projects = self._memory.context_on("project", day)
        if not projects:
            return [speak(f"I don't see any project you opened {label}.")]
        return [speak(f"{label.capitalize()} you opened: " + ", ".join(projects) + ".")]

    @property
    def supported_intents(self) -> tuple[str, ...]:
        return tuple(sorted(self._handlers))

    def register(self, intent_name: str, handler: IntentHandler) -> None:
        """Add or replace a handler at runtime (used by plugins and tests)."""
        self._handlers[intent_name] = handler

    def refresh_config(self, config: AppConfig) -> None:
        """Pick up a config reloaded after a catalogue write (core.learning),
        without rebuilding the handler registry - a duck-typed capability,
        the same way ``Listener.recalibrate`` is optional."""
        self._config = config

    def plan(self, intent: Intent) -> Plan:
        # A learned command (core.learning) gets its own unique name - it has
        # to, "commands" is a primary key - but reuses one of the built-in
        # types (open_application, ...), so it falls back to the handler
        # already registered for that type rather than needing one of its own.
        handler = self._handlers.get(intent.name) or self._handlers.get(intent.type.value)
        if handler is None:
            _LOGGER.debug("No rule based handler for intent %s", intent.name)
            return Plan.empty(intent.name)

        draft = handler(intent, self._config)
        if not isinstance(draft, PlanDraft):
            draft = PlanDraft(actions=list(draft))

        _LOGGER.info("Planned %d action(s) for intent %s", len(draft.actions), intent.name)
        return Plan.of(
            draft.actions,
            intent=intent.name,
            source="rule_based",
            transcript=intent.transcript,
            spoken_success=draft.spoken_success,
            spoken_failure=draft.spoken_failure,
        )


class FallbackPlanner:
    """Tries planners in order until one produces actions.

    This is the seam for AI: ``FallbackPlanner(RuleBasedPlanner(...),
    LLMPlanner(...))`` keeps every known command fast and deterministic while
    letting the model handle novel phrasing.
    """

    def __init__(self, *planners: Planner) -> None:
        if not planners:
            raise PlanningError("FallbackPlanner requires at least one planner")
        self._planners = planners

    def refresh_config(self, config: AppConfig) -> None:
        """Forward to every wrapped planner that supports it (see
        ``RuleBasedPlanner.refresh_config``) - optional per planner."""
        for planner in self._planners:
            refresh = getattr(planner, "refresh_config", None)
            if callable(refresh):
                refresh(config)

    def plan(self, intent: Intent) -> Plan:
        last = Plan.empty(intent.name)
        for planner in self._planners:
            try:
                plan = planner.plan(intent)
            except PlanningError:
                raise
            except Exception:
                _LOGGER.exception("Planner %s failed", type(planner).__name__)
                continue
            if plan:
                return plan
            last = plan
        return last
