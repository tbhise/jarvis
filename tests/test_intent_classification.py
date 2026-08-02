"""Tests for normalisation and typed intent classification.

The website tests run against the **shipped** ``config/`` rather than a test
fixture, because the thing worth proving is that the configuration people
actually get handles the phrasings people actually use.
"""

from __future__ import annotations

import pytest

from core.catalog import ConfigTargetResolver, NullTargetResolver, TargetResolver
from core.models import Intent, IntentType
from core.normalizer import NullNormalizer, RuleBasedNormalizer
from core.parser import RuleBasedParser, create_parser, expand_template
from utils.config import AppConfig, IntentDefinition, load_config


@pytest.fixture
def shipped(realistic_config: AppConfig) -> AppConfig:
    """The shipped configuration, re-rooted at a temporary projects tree."""
    return realistic_config


@pytest.fixture
def shipped_parser(shipped: AppConfig) -> RuleBasedParser:
    return create_parser(shipped)


# ---------------------------------------------------------------------------
# The reported bug
# ---------------------------------------------------------------------------


def test_the_reported_bug(shipped_parser: RuleBasedParser) -> None:
    """ "open browser in YouTube" used to parse as target="browser in youtube"."""
    intent = shipped_parser.parse("open browser in YouTube")

    assert intent.type is IntentType.OPEN_WEBSITE
    assert intent.name == "open_website"
    assert intent.slot("target") == "youtube"
    assert intent.slot("url") == "https://youtube.com"


# ---------------------------------------------------------------------------
# 30+ ways to ask for a website
# ---------------------------------------------------------------------------

WEBSITE_PHRASINGS = [
    # The specification's examples.
    "open youtube",
    "open browser to youtube",
    "open browser in youtube",
    "open youtube in browser",
    "launch youtube",
    "go to youtube",
    "take me to youtube",
    # Verb synonyms.
    "goto youtube",
    "navigate to youtube",
    "browse to youtube",
    "head to youtube",
    "visit youtube",
    "pull up youtube",
    "bring up youtube",
    "open up youtube",
    "show me youtube",
    "bring me to youtube",
    # Browser mentioned in every position.
    "open the browser to youtube",
    "open a browser to youtube",
    "open web browser to youtube",
    "open chrome to youtube",
    "open browser on youtube",
    "open browser at youtube",
    "open browser and go to youtube",
    "open youtube in the browser",
    "open youtube in my browser",
    "open youtube in chrome",
    "open youtube on chrome",
    "open youtube with the browser",
    "open youtube using chrome",
    # Talking about it as a site.
    "open the website youtube",
    "open website youtube",
    "open the site youtube",
    "open page youtube",
    "open youtube website",
    "open youtube page",
    # Politeness and padding.
    "please open youtube",
    "open youtube please",
    "can you open youtube",
    "could you please open youtube for me",
    "i want to open youtube",
    "i would like to go to youtube",
    # Casing and punctuation, as a recogniser would deliver them.
    "Open YouTube",
    "OPEN YOUTUBE",
    "open youtube.",
    "  open   youtube  ",
    # Aliases.
    "open yt",
    "go to yt",
    "take me to you tube",
    "open videos",
]


@pytest.mark.parametrize("utterance", WEBSITE_PHRASINGS)
def test_every_phrasing_opens_the_same_website(
    shipped_parser: RuleBasedParser, utterance: str
) -> None:
    intent = shipped_parser.parse(utterance)

    assert intent.type is IntentType.OPEN_WEBSITE, utterance
    assert intent.slot("target") == "youtube", utterance
    assert intent.slot("url") == "https://youtube.com", utterance


def test_there_are_at_least_thirty_variations() -> None:
    assert len(WEBSITE_PHRASINGS) >= 30
    assert len(set(WEBSITE_PHRASINGS)) == len(WEBSITE_PHRASINGS), "no duplicates"


@pytest.mark.parametrize(
    ("utterance", "expected"),
    [
        ("open github", "https://github.com"),
        ("go to git hub", "https://github.com"),
        ("open gmail", "https://mail.google.com"),
        ("take me to my email", "https://mail.google.com"),
        ("open chatgpt", "https://chat.openai.com"),
        ("go to chat gpt", "https://chat.openai.com"),
        ("open stackoverflow", "https://stackoverflow.com"),
    ],
)
def test_other_configured_sites(
    shipped_parser: RuleBasedParser, utterance: str, expected: str
) -> None:
    intent = shipped_parser.parse(utterance)
    assert intent.type is IntentType.OPEN_WEBSITE
    assert intent.slot("url") == expected


# ---------------------------------------------------------------------------
# Bare domains
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("utterance", "expected"),
    [
        ("open example.com", "https://example.com"),
        ("open example dot com", "https://example.com"),
        ("go to news.ycombinator.com", "https://news.ycombinator.com"),
        ("open python.org", "https://python.org"),
    ],
)
def test_unconfigured_domains_still_work(
    shipped_parser: RuleBasedParser, utterance: str, expected: str
) -> None:
    intent = shipped_parser.parse(utterance)
    assert intent.type is IntentType.OPEN_WEBSITE
    assert intent.slot("url") == expected


@pytest.mark.parametrize("utterance", ["open mail merge", "open the big report"])
def test_ordinary_words_are_not_mistaken_for_domains(
    shipped_parser: RuleBasedParser, utterance: str
) -> None:
    assert shipped_parser.parse(utterance).type is not IntentType.OPEN_WEBSITE


# ---------------------------------------------------------------------------
# The other typed intents
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("utterance", "expected_type", "expected_name"),
    [
        ("open chrome", IntentType.OPEN_APPLICATION, "open_application"),
        ("open vs code", IntentType.OPEN_APPLICATION, "open_application"),
        ("open notepad", IntentType.OPEN_APPLICATION, "open_application"),
        ("open downloads", IntentType.OPEN_FOLDER, "open_folder"),
        ("open documents", IntentType.OPEN_FOLDER, "open_folder"),
        ("open sys", IntentType.OPEN_PROJECT, "open_project"),
        ("open frontend", IntentType.OPEN_PROJECT, "open_project"),
        ("open start your story", IntentType.OPEN_PROJECT, "open_project"),
        ("open e drive", IntentType.OPEN_DRIVE, "open_drive"),
        ("open sys in cmd", IntentType.OPEN_PROJECT, "open_project"),
        ("play believer on youtube", IntentType.OPEN_WEBSITE, "play_on_website"),
        ("search youtube for laravel", IntentType.OPEN_WEBSITE, "search_website"),
        ("open work", IntentType.OPEN_WORKSPACE, "open_workspace"),
        ("start backend workspace", IntentType.OPEN_WORKSPACE, "start_workspace"),
        ("start work", IntentType.OPEN_WORKSPACE, "routine"),
        ("run tests", IntentType.RUN_COMMAND, "run_tests"),
        ("open terminal", IntentType.RUN_COMMAND, "open_terminal"),
        ("git status", IntentType.GIT_COMMAND, "git_status"),
        ("git pull", IntentType.GIT_COMMAND, "git_pull"),
        ("system status", IntentType.SYSTEM_COMMAND, "system_status"),
        ("diagnostics", IntentType.SYSTEM_COMMAND, "diagnostics"),
    ],
)
def test_typed_classification(
    shipped_parser: RuleBasedParser,
    utterance: str,
    expected_type: IntentType,
    expected_name: str,
) -> None:
    intent = shipped_parser.parse(utterance)
    assert intent.type is expected_type, utterance
    assert intent.name == expected_name, utterance


def test_every_required_intent_type_is_reachable(shipped_parser: RuleBasedParser) -> None:
    """All eight types in the specification can be produced by a spoken command."""
    utterances = [
        "open chrome",
        "open downloads",
        "open sys",
        "start work",
        "open youtube",
        "run tests",
        "git status",
        "system status",
    ]
    produced = {shipped_parser.parse(text).type for text in utterances}
    assert produced == {
        IntentType.OPEN_APPLICATION,
        IntentType.OPEN_FOLDER,
        IntentType.OPEN_PROJECT,
        IntentType.OPEN_WORKSPACE,
        IntentType.OPEN_WEBSITE,
        IntentType.RUN_COMMAND,
        IntentType.GIT_COMMAND,
        IntentType.SYSTEM_COMMAND,
    }


def test_an_unresolvable_target_stays_polymorphic(
    shipped_parser: RuleBasedParser,
) -> None:
    """So the planner can say "I do not know what X is" rather than a shrug."""
    intent = shipped_parser.parse("open photoshop")
    assert intent.name == "open_target"
    assert intent.type is IntentType.UNKNOWN
    assert intent.slot("target") == "photoshop"


def test_unrelated_speech_is_still_unknown(shipped_parser: RuleBasedParser) -> None:
    assert shipped_parser.parse("order me a pizza").type is IntentType.UNKNOWN


# ---------------------------------------------------------------------------
# Search order
# ---------------------------------------------------------------------------


def test_websites_are_searched_before_everything_else(config_dir, workspace_root) -> None:
    """The documented priority: a site name wins over a project of that name."""
    (config_dir / "commands.yaml").write_text(
        "websites:\n"
        "  github:\n"
        "    url: https://github.com\n"
        "projects:\n"
        "  github:\n"
        f'    path: "{(workspace_root / "Projects" / "Backend").as_posix()}"\n'
        "intents:\n"
        "  - name: open_target\n"
        "    patterns: ['open {target}']\n",
        encoding="utf-8",
    )
    parser = create_parser(load_config(config_dir, root_dir=workspace_root))

    assert parser.parse("open github").type is IntentType.OPEN_WEBSITE


def test_an_exact_application_beats_a_fuzzy_website(config: AppConfig) -> None:
    """Fuzzy matching must never overrule an exact name in a later category."""
    resolver = ConfigTargetResolver(config)

    match = resolver.resolve("chrome")

    assert match is not None
    assert match.kind is IntentType.OPEN_APPLICATION


def test_resolution_order_is_stable(config: AppConfig) -> None:
    resolver = ConfigTargetResolver(config)

    assert resolver.resolve("youtube").kind is IntentType.OPEN_WEBSITE  # type: ignore[union-attr]
    assert resolver.resolve("chrome").kind is IntentType.OPEN_APPLICATION  # type: ignore[union-attr]
    assert resolver.resolve("backend").kind is IntentType.OPEN_PROJECT  # type: ignore[union-attr]
    assert resolver.resolve("downloads").kind is IntentType.OPEN_FOLDER  # type: ignore[union-attr]
    assert resolver.resolve("work").kind is IntentType.OPEN_WORKSPACE  # type: ignore[union-attr]
    assert resolver.resolve("nothing at all") is None


def test_null_resolver_resolves_nothing() -> None:
    assert isinstance(NullTargetResolver(), TargetResolver)
    assert NullTargetResolver().resolve("youtube") is None


def test_resolver_ignores_blank_input(config: AppConfig) -> None:
    assert ConfigTargetResolver(config).resolve("   ") is None


def test_bare_domains_can_be_switched_off(config: AppConfig) -> None:
    resolver = ConfigTargetResolver(config, allow_bare_domains=False)
    assert resolver.resolve("example.com") is None


# ---------------------------------------------------------------------------
# The normalisation layer on its own
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("utterance", "expected"),
    [
        ("open youtube", "open youtube"),
        ("go to youtube", "open youtube"),
        ("take me to youtube", "open youtube"),
        ("launch youtube", "open youtube"),
        ("open browser to youtube", "open youtube"),
        ("open browser in youtube", "open youtube"),
        ("open youtube in browser", "open youtube"),
        ("open youtube in the browser", "open youtube"),
        ("please open youtube for me", "open youtube"),
        ("open the website youtube", "open youtube"),
        ("open youtube website", "open youtube"),
    ],
)
def test_normalizer_collapses_phrasings(
    shipped: AppConfig, utterance: str, expected: str
) -> None:
    assert RuleBasedNormalizer(shipped.normalization).normalize(utterance) == expected


def test_normalizer_leaves_ordinary_commands_alone(shipped: AppConfig) -> None:
    normalizer = RuleBasedNormalizer(shipped.normalization)

    for command in ("git status", "run tests", "open terminal", "start work"):
        assert normalizer.normalize(command) == command


def test_normalizer_does_not_gut_words_containing_fillers(shipped: AppConfig) -> None:
    """Stripping "a" must not turn "backend" into "bckend"."""
    normalizer = RuleBasedNormalizer(shipped.normalization)
    assert normalizer.normalize("start backend workspace") == "start backend workspace"


def test_normalizer_handles_empty_input(shipped: AppConfig) -> None:
    assert RuleBasedNormalizer(shipped.normalization).normalize("   ") == ""


def test_null_normalizer_only_tidies() -> None:
    assert NullNormalizer().normalize("  Open   YouTube!  ") == "open youtube"


def test_chained_rewrites_resolve(shipped: AppConfig) -> None:
    """Two rules must be able to fire in sequence."""
    normalizer = RuleBasedNormalizer(shipped.normalization)
    # "in chrome" now names an application to open it *with*, so it survives.
    assert normalizer.normalize("take me to youtube in chrome") == "open youtube in chrome"


def test_rewrites_stop_when_stable(shipped: AppConfig) -> None:
    normalizer = RuleBasedNormalizer(shipped.normalization)
    once = normalizer.normalize("go to youtube")
    assert normalizer.normalize(once) == once


def test_a_parser_without_a_normalizer_still_works(config: AppConfig) -> None:
    """The collaborators are optional; the parser degrades, it does not break."""
    parser = RuleBasedParser(config.intents)
    assert parser.parse("open terminal").name == "open_terminal"


# ---------------------------------------------------------------------------
# Template alternation
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("template", "expected"),
    [
        ("open {target}", ["open {target}"]),
        ("(open|launch) {target}", ["open {target}", "launch {target}"]),
        ("open (the|a|) site", ["open the site", "open a site", "open  site"]),
        ("(a|b) (c|d)", ["a c", "a d", "b c", "b d"]),
    ],
)
def test_expand_template(template: str, expected: list[str]) -> None:
    assert expand_template(template) == expected


def test_alternation_works_in_intent_patterns(config: AppConfig) -> None:
    parser = RuleBasedParser(
        [IntentDefinition(name="custom", patterns=("(engage|activate) {mode} mode",))]
    )

    for verb in ("engage", "activate"):
        intent = parser.parse(f"{verb} silent mode")
        assert intent.name == "custom"
        assert intent.slot("mode") == "silent"


def test_runaway_templates_are_rejected() -> None:
    from core.models import ParsingError

    with pytest.raises(ParsingError, match="too many variants"):
        expand_template(" ".join(["(a|b|c|d)"] * 6))


# ---------------------------------------------------------------------------
# Intent types are configurable
# ---------------------------------------------------------------------------


def test_an_intent_can_declare_its_type(config_dir, workspace_root) -> None:
    (config_dir / "commands.yaml").write_text(
        "intents:\n"
        "  - name: deploy\n"
        "    type: run_command\n"
        "    patterns: ['deploy everything']\n",
        encoding="utf-8",
    )
    parser = create_parser(load_config(config_dir, root_dir=workspace_root))

    assert parser.parse("deploy everything").type is IntentType.RUN_COMMAND


def test_an_unknown_declared_type_is_rejected(config_dir, workspace_root) -> None:
    from core.models import ConfigurationError

    (config_dir / "commands.yaml").write_text(
        "intents:\n  - name: deploy\n    type: teleport\n    patterns: ['deploy']\n",
        encoding="utf-8",
    )
    with pytest.raises(ConfigurationError, match="'type' must be one of"):
        load_config(config_dir, root_dir=workspace_root)


def test_intent_carries_its_type_through_to_the_planner(
    shipped_parser: RuleBasedParser,
) -> None:
    intent = shipped_parser.parse("open youtube")
    assert isinstance(intent, Intent)
    assert intent.type is IntentType.OPEN_WEBSITE
    assert intent.confidence > 0
