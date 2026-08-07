"""The assistant loop - the one place where the pipeline is stitched together.

::

    listener -> wake word -> parser -> planner -> execution engine -> speaker

Every collaborator is injected, and each is referenced only through its
protocol.  That is what makes the phase-2 swaps (faster-whisper, Piper,
openWakeWord, an LLM planner) configuration changes rather than rewrites: this
file does not change at all.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

from core.executor import ExecutionEngine
from core.feedback import (
    FeedbackComposer,
    NullFeedbackComposer,
    TurnOutcome,
)
from core.history import (
    NON_REPEATABLE_INTENTS,
    CommandHistory,
    HistoryEntry,
    NullCommandHistory,
)
from core.learning import LearningOutcome, LearningRecorder, NullLearningRecorder
from core.logger import get_logger
from core.memory import MemoryRecorder, NullMemoryRecorder
from core.models import (
    AssistantState,
    ExecutionReport,
    Intent,
    IntentType,
    JarvisError,
    ListenerClosedError,
    Plan,
    PlanningError,
    SpeechError,
)
from core.parser import POLYMORPHIC_INTENTS, Parser, create_parser
from core.planner import Planner
from core.reminders import NullReminderStore, ReminderStore
from core.status import SilentStatusReporter, StatusReporter
from core.transcript import NullTranscriptRelay, TranscriptRelay
from speech.listen import Listener
from speech.sounds import NullSoundPlayer, SoundEvent, SoundPlayer
from speech.speak import NullSpeaker, Speaker
from speech.wakeword import WakeWordDetector
from utils.config import AppConfig
from utils.helpers import Stopwatch, normalize_text

__all__ = ["MAX_CONSECUTIVE_LISTEN_FAILURES", "Assistant", "Turn"]

_LOGGER = get_logger(__name__)

#: How many audio failures in a row before the loop gives up.  A microphone
#: that has been unplugged fails instantly and forever; without this the loop
#: would spin at full CPU printing the same error.
MAX_CONSECUTIVE_LISTEN_FAILURES = 5


@dataclass(frozen=True, slots=True)
class Turn:
    """The result of processing one utterance - useful for tests and the CLI."""

    transcript: str
    intent: Intent
    plan: Plan
    report: ExecutionReport
    should_continue: bool = True
    #: What the assistant said about this turn - "" when it stayed quiet.
    #: Composed in :meth:`Assistant._finish` either way, so a caller that
    #: suppressed the speech (``speak=False``) still gets the words back.
    response: str = ""


class Assistant:
    """Owns the listen/understand/act loop."""

    def __init__(
        self,
        config: AppConfig,
        *,
        listener: Listener,
        wake_word: WakeWordDetector,
        parser: Parser,
        planner: Planner,
        engine: ExecutionEngine,
        speaker: Speaker,
        status: StatusReporter | None = None,
        sounds: SoundPlayer | None = None,
        history: CommandHistory | None = None,
        feedback: FeedbackComposer | None = None,
        reminders: ReminderStore | None = None,
        memory: MemoryRecorder | None = None,
        learning: LearningRecorder | None = None,
        wake_cue_is_external: bool = False,
        transcripts: TranscriptRelay | None = None,
        max_listen_failures: int = MAX_CONSECUTIVE_LISTEN_FAILURES,
        voice_input: bool = True,
    ) -> None:
        self._config = config
        self._listener = listener
        self._wake_word = wake_word
        self._parser = parser
        self._planner = planner
        self._engine = engine
        self._speaker = speaker
        self._status = status or SilentStatusReporter()
        self._sounds = sounds or NullSoundPlayer()
        self._history = history or NullCommandHistory()
        self._feedback = feedback or NullFeedbackComposer()
        self._reminders = reminders or NullReminderStore()
        self._memory = memory or NullMemoryRecorder()
        self._learning = learning or NullLearningRecorder()
        # True when the listener itself plays the wake cue at detection time
        # (the openWakeWord gate). Keeps the beep from sounding twice.
        self._wake_cue_is_external = wake_cue_is_external
        self._transcripts = transcripts or NullTranscriptRelay()
        self._max_listen_failures = max_listen_failures
        self._voice_input = voice_input
        self._listen_failures = 0
        self._running = False
        self._state = AssistantState.OFFLINE
        # One turn at a time. `handle_command` is called from the loop thread
        # *and* from the API thread (a typed command - see
        # api/routers/assistant.py), and a turn drives the speaker and the
        # execution engine, neither of which is safe to run twice at once.
        # Deliberately not held across `listener.listen()`, which lives in
        # `run_once`: a typed command should queue behind real work, never
        # behind an idle microphone.
        #
        # Re-entrant because `_repeat_last` calls `handle_command` again.
        self._turn_lock = threading.RLock()
        #: Monotonic deadline until which follow-ups need no wake word.
        #: 0.0 means "not in conversation mode".
        self._conversation_until = 0.0
        #: The most recent thing actually heard, for the dashboard to show.
        #: Whisper is not streaming - this is set once per turn, the moment
        #: transcription completes, never word by word.
        self._last_transcript = ""
        #: The most recent thing said back, spoken or not.  Lets the dashboard
        #: show both halves of an exchange rather than only the question.
        self._last_response = ""
        #: Monotonic time the assistant was last addressed - wake word, or a
        #: conversation-mode follow-up. 0.0 before the first one. Read by the
        #: desktop shell to decide when to surface the floating overlay, so
        #: it appears because the user called Friday rather than whenever
        #: some background turn happens to run.
        self._addressed_at = 0.0

    # -- lifecycle ----------------------------------------------------------

    @property
    def in_conversation(self) -> bool:
        """True while follow-up commands are accepted without the wake word.

        Reported to the dashboard through ``/api/home`` so the mode is
        visible, and used by :meth:`run_once` to decide whether an utterance
        with no wake word in it is still meant for us.
        """
        return self._conversation_until > time.monotonic()

    def _open_conversation(self) -> None:
        """Start (or extend) conversation mode after a successful command."""
        settings = self._config.wake_word
        if not settings.conversation_mode or settings.conversation_timeout <= 0:
            return
        was_open = self.in_conversation
        self._conversation_until = time.monotonic() + settings.conversation_timeout
        if not was_open:
            # Only on entry - a beep after every follow-up would be noise.
            _LOGGER.info("Conversation mode open for %.0fs", settings.conversation_timeout)
            self._sounds.play(SoundEvent.WAKE)

    def _close_conversation(self) -> None:
        if self._conversation_until:
            _LOGGER.info("Conversation mode closed")
        self._conversation_until = 0.0

    @property
    def partial_transcript(self) -> str:
        """What the recogniser currently thinks it is hearing, mid-phrase.

        Empty for every backend shipped today - see
        :mod:`core.transcript`. A streaming recogniser publishes here and the
        dashboard shows it live; the parser never sees it, only the final
        text from :attr:`last_transcript`.
        """
        return self._transcripts.partial

    @property
    def last_transcript(self) -> str:
        """The last utterance transcribed, or "" before anything was heard.

        Surfaced through ``/api/home`` so the dashboard can show what Friday
        actually heard. Updated once per turn when transcription finishes -
        faster-whisper decodes a complete phrase, so there is no partial text
        to stream while the user is still speaking.
        """
        return self._last_transcript

    @property
    def last_response(self) -> str:
        """The last thing said back, or "" before anything has been.

        Set whether or not it was actually spoken aloud, so a typed exchange
        (``handle_command(..., speak=False)``) shows up in the dashboard the
        same as a voice one.
        """
        return self._last_response

    @property
    def voice_input(self) -> bool:
        """False when there is no microphone and commands must be typed.

        A *mode*, not a state: a text-only assistant still reports ``thinking``
        and ``executing`` through :attr:`state` like any other.  Surfaced
        through ``/api/home`` so the dashboard can say "text only" instead of
        showing a permanently idle microphone.
        """
        return self._voice_input

    @property
    def addressed_at(self) -> float:
        """Monotonic time Friday was last addressed; ``0.0`` if never.

        Identifies one wake, so the desktop shell can tell a fresh summons
        from the one it is already showing (and scope a manual dismissal to
        the current turn rather than forever).
        """
        return self._addressed_at

    @property
    def seconds_since_addressed(self) -> float:
        """Seconds since the wake word (or a conversation follow-up) was heard.

        ``inf`` before Friday has been addressed at all. The desktop shell
        gates the floating overlay on this: ``AssistantState.LISTENING``
        cannot serve that purpose because it covers passively waiting for
        the wake word too, which is most of the time.
        """
        if not self._addressed_at:
            return float("inf")
        return time.monotonic() - self._addressed_at

    @property
    def state(self) -> AssistantState:
        """What the assistant is doing right now - see :class:`AssistantState`.

        Read by the desktop composition root (``api/routers/home.py``) so the
        dashboard's Orb reacts to the real pipeline; nothing in the pipeline
        itself reads this back.
        """
        return self._state

    def start(self) -> None:
        """Prepare audio devices and greet the user.

        Raises:
            SpeechError: When the input device cannot be opened.  The CLI turns
                this into an actionable message instead of a traceback.
        """
        self._listener.start()
        self._running = True
        self._state = AssistantState.IDLE
        self._listen_failures = 0
        _LOGGER.info("%s is online", self._config.assistant.display_name)
        self._status.ready(self._config.assistant.display_name)
        # Beep first, then speak: the cue tells you the microphone is live
        # even if you are not looking at the terminal.
        self._sounds.play(SoundEvent.STARTUP)
        self._speaker.say(self._config.assistant.startup_greeting)

    def close(self) -> None:
        """Release audio resources but leave started processes running.

        Used by one-shot mode: a dev server that was just launched should
        outlive the assistant process that started it.
        """
        self._running = False
        self._state = AssistantState.OFFLINE
        self._listener.stop()
        self._speaker.shutdown()

    def shutdown(self) -> None:
        """Say goodbye, release resources and stop background processes.

        Safe to call twice; the farewell is only spoken on the first call.
        """
        was_running = self._running
        self._running = False
        self._state = AssistantState.OFFLINE
        self._conversation_until = 0.0
        if was_running:
            _LOGGER.info("Shutting down")
            try:
                self._speaker.say(self._config.assistant.shutdown_greeting)
            except Exception:
                _LOGGER.exception("Failed to speak the farewell")

        self._listener.stop()
        self._speaker.shutdown()

        if not self._config.execution.stop_processes_on_exit:
            running = len(self._engine.context.processes)
            if running:
                _LOGGER.info("Leaving %d background process(es) running", running)
            return

        stopped = self._engine.context.processes.terminate_all()
        if stopped:
            _LOGGER.info("Stopped %d background process(es)", stopped)

    def run_forever(self) -> None:
        """Listen until an exit phrase is heard or Ctrl+C is pressed.

        The loop is the last line of defence: a command that blows up must
        never end the session, so unexpected exceptions are logged, reported
        and swallowed here. Only ``KeyboardInterrupt`` stops it.
        """
        try:
            # start() is inside the try so a failure to open the microphone
            # still releases whatever was already acquired.  The exception is
            # re-raised for the CLI to turn into actionable advice.
            self.start()
            while self._running:
                try:
                    if not self.run_once():
                        break
                except KeyboardInterrupt:
                    raise
                except Exception:
                    _LOGGER.exception("Unexpected error while handling a turn")
                    self._status.warning("Something went wrong. Still listening.")
        except KeyboardInterrupt:
            _LOGGER.info("Interrupted by the user")
            self._status.notice("Interrupted.")
        finally:
            self.shutdown()
            self._status.stopped()

    # -- one turn -----------------------------------------------------------

    def run_once(self) -> bool:
        """Capture one utterance and act on it if it was addressed to us.

        Returns:
            ``False`` when the user asked the assistant to stop, when the input
            source ran out of input, or when the microphone failed repeatedly.
        """
        self._check_reminders()
        if self._voice_input:
            self._status.listening()
            # Covers both "waiting for the wake word" and "capturing the
            # command" as one state: Listener.listen() is a single blocking
            # call for every engine, so the two are not separable without
            # changing that protocol (see AssistantState.LISTENING).
            self._state = AssistantState.LISTENING
        # With no microphone the loop still ticks (NullListener returns silence
        # on a timer, so reminders keep firing), but claiming LISTENING would
        # leave the dashboard reading "Listening" essentially always - there is
        # nothing to listen to. IDLE is the truth; typed commands arrive
        # through `handle_command` instead.

        try:
            transcript = self._listener.listen()
        except ListenerClosedError:
            _LOGGER.info("Input stream closed")
            return False
        except SpeechError as exc:
            return self._handle_listen_failure(exc)

        self._listen_failures = 0
        # Listening is over: whatever the recogniser guessed mid-phrase is
        # now superseded, whether by a final transcript, silence or an error.
        self._transcripts.clear()

        if transcript.error:
            # Unintelligible speech or an unreachable service: tell the user
            # what happened and go straight back to listening.
            _LOGGER.info("Recognition problem: %s", transcript.error)
            self._status.warning(transcript.error)
            self._state = AssistantState.IDLE
            return True

        if not transcript:
            self._state = AssistantState.IDLE
            if self._wake_cue_is_external:
                # An audio-gated listener only returns at all once the wake
                # word has fired, so an empty transcript here is not silence -
                # it is a turn that failed. (With transcript-matched wake
                # words the loop hears every passing sound, and empty really
                # does mean nobody spoke, so this must stay conditional.)
                _LOGGER.info("Wake word fired but nothing was transcribed")
                self._speaker.say(self._config.assistant.not_understood_response)
                # We just asked them to try again; do not make them re-wake.
                self._open_conversation()
            return True  # plain silence - normal in a continuous loop

        _LOGGER.info("Heard: %r", transcript.text)
        self._last_transcript = transcript.text
        self._status.heard(transcript.text)

        match = self._wake_word.detect(transcript.text)
        if match:
            _LOGGER.info("Wake word detected: %r", match.wake_word or "(implicit)")
            self._addressed_at = time.monotonic()
            # The cue is played here only for text-matched wake words, where
            # `listen()` returns as soon as a phrase is transcribed. The
            # openWakeWord gate plays it itself at detection time instead
            # (main.build_listener), because there `listen()` does not return
            # until the command has already been captured - a beep at this
            # point would arrive after the recording window had closed.
            if not self._wake_cue_is_external:
                self._sounds.play(SoundEvent.WAKE)
            command = match.command.strip()
        elif self.in_conversation:
            # Follow-up: the wake word is not required again until the
            # conversation window closes.
            command = normalize_text(transcript.text)
            _LOGGER.info("Conversation follow-up: %r", command)
            # Still an utterance aimed at us, so it counts as being
            # addressed - otherwise the overlay would vanish mid-conversation.
            self._addressed_at = time.monotonic()
        else:
            _LOGGER.debug("No wake word in %r, ignoring", transcript.text)
            self._status.ignored(transcript.text)
            self._state = AssistantState.IDLE
            return True

        if not command:
            # Bare wake word: acknowledge and wait for the actual command.
            if self._config.assistant.speak_acknowledgement:
                self._speaker.say(self._config.assistant.acknowledgement)
            # Saying "Yes?" is a promise to keep listening. Without opening
            # the window here the follow-up arrives with no wake word in it
            # and is discarded below - which breaks saying the name, waiting
            # for the acknowledgement, and only then giving the command.
            self._open_conversation()
            self._state = AssistantState.IDLE
            return True

        if self._is_exit_phrase(command):
            _LOGGER.info("Exit phrase recognised: %r", command)
            self._close_conversation()
            return False

        if self.in_conversation and self._is_conversation_exit(command):
            _LOGGER.info("Leaving conversation mode: %r", command)
            self._close_conversation()
            self._state = AssistantState.IDLE
            return True

        turn = self.handle_command(command)
        # Reset the window on every success, so a productive back-and-forth
        # never times out mid-conversation.
        if bool(turn.plan) and turn.report.succeeded:
            self._open_conversation()
        return True

    def _handle_listen_failure(self, exc: SpeechError) -> bool:
        """Decide whether an audio failure is worth retrying.

        Returns:
            ``True`` to keep listening, ``False`` to end the loop.
        """
        self._listen_failures += 1
        _LOGGER.error(
            "Listening failed (%d/%d): %s",
            self._listen_failures,
            self._max_listen_failures,
            exc,
        )

        if self._listen_failures >= self._max_listen_failures:
            self._status.warning(
                f"Microphone unavailable after {self._listen_failures} attempts: {exc}"
            )
            self._status.notice("Giving up. Try --console for keyboard input.")
            return False

        self._status.warning(f"{exc} Retrying...")
        # Room noise may have changed; re-measure before the next attempt.
        recalibrate = getattr(self._listener, "recalibrate", None)
        if callable(recalibrate):
            try:
                recalibrate()
            except SpeechError:
                _LOGGER.debug("Recalibration failed too", exc_info=True)
        return True

    def _check_reminders(self) -> None:
        """Speak any reminder whose time has come.

        Called once per loop tick, before the blocking listen call, so a due
        reminder is never more than one turn late.  Nobody spoke to trigger
        this, so it bypasses Parser/Planner entirely and speaks directly -
        the one deliberate exception to "handlers never speak", justified by
        there being no :class:`Action` here to attach ``spoken`` to.

        Under the turn lock because it speaks: a reminder firing on the loop
        thread while a typed command is being answered on the API thread would
        drive the speaker from two threads at once.
        """
        with self._turn_lock:
            for reminder in self._reminders.due():
                self._fire_reminder(reminder.id)

    def _fire_reminder(self, reminder_id: str) -> None:
        fired = self._reminders.mark_fired(reminder_id)
        if fired is None:
            return  # cancelled between due() and here - nothing to say
        _LOGGER.info("Reminder due: %r", fired.message)
        self._speaker.say(fired.spoken_prompt())

    def handle_command(
        self, command: str, *, learn: bool = True, speak: bool = True
    ) -> Turn:
        """Parse, plan and execute one command string.

        Never raises for ordinary failures: unknown commands and planning
        problems are spoken back to the user and logged.

        Safe to call from another thread - one turn runs at a time.  Callers
        that are not the loop thread should say so:

        Args:
            learn: When false, an unrecognised target is answered with "I don't
                know how to do that yet" instead of asking the user what it
                means.  The ask-back listens on the microphone
                (``core.learning.SpeakerAsker``), which only the loop thread
                owns, so the typed path must opt out.
            speak: When false the reply is composed and returned but not said
                aloud.  Typing a command should not make the machine talk.
        """
        with self._turn_lock:
            self._status.command(command)
            self._state = AssistantState.THINKING
            intent = self._parser.parse(command)
            _LOGGER.info(
                "Intent: %s (confidence %.2f) slots=%s",
                intent.name,
                intent.confidence,
                dict(intent.slots),
            )

            if intent.name == "repeat_last":
                return self._repeat_last(learn=learn, speak=speak)

            with Stopwatch() as watch:
                turn = self._plan_and_execute(command, intent, learn=learn, speak=speak)
            self._record(turn, duration=watch.elapsed)
            return turn

    def _plan_and_execute(
        self,
        command: str,
        intent: Intent,
        *,
        retrying: bool = False,
        learn: bool = True,
        speak: bool = True,
    ) -> Turn:
        """Plan, run, then say what happened - exactly once.

        Every path out of this method ends at :meth:`_finish`, which is the
        only place in the application that speaks about an outcome - except
        the Phase 6 learning retry below, which narrates rather than reports
        (see :meth:`_repeat_last` for the same pattern: a "here's what I'm
        about to do" line, then the retried command reports its own outcome).
        """
        try:
            plan = self._planner.plan(intent)
        except PlanningError as exc:
            _LOGGER.warning("Planning failed for %r: %s", command, exc)
            # An unresolved "open X" is not a planning problem, it is a command
            # we never understood - so it gets the friendlier "I don't know how
            # to ... yet" rather than a lookup failure read aloud.
            if self._is_unresolved(intent):
                if not retrying and learn:
                    retried = self._try_learn_and_retry(
                        command,
                        self._learning.try_learn_target(self._unresolved_target(intent)),
                        speak=speak,
                    )
                    if retried is not None:
                        return retried
                return self._finish(
                    command, intent, Plan.empty(intent.name), understood=False, speak=speak
                )
            return self._finish(
                command, intent, Plan.empty(intent.name), reason=str(exc), speak=speak
            )
        except JarvisError:
            _LOGGER.exception("Planner error for %r", command)
            return self._finish(
                command,
                intent,
                Plan.empty(intent.name),
                reason=self._config.assistant.error_response,
                speak=speak,
            )

        if not plan:
            _LOGGER.info("No plan produced for %r", command)
            if not retrying and learn and not intent.is_known:
                retried = self._try_learn_and_retry(
                    command, self._learning.try_learn_command(command), speak=speak
                )
                if retried is not None:
                    return retried
            return self._finish(command, intent, plan, understood=False, speak=speak)

        _LOGGER.debug("Plan:\n%s", plan.describe())
        self._status.executing(len(plan))
        self._state = AssistantState.EXECUTING
        with self._speech_suppressed(speak):
            report = self._engine.execute(plan)
        return self._finish(command, intent, plan, report=report, speak=speak)

    @contextmanager
    def _speech_suppressed(self, speak: bool) -> Iterator[None]:
        """Mute the speaker handlers use, for the duration of one plan.

        ``_finish`` is the funnel for speech *about* an outcome, but a plan can
        also contain SPEAK actions that are the answer itself ("what did I just
        run?"). Those go through ``ExecutionContext.speaker``, not the funnel,
        so silencing a typed turn means silencing both.

        Swapping an attribute is safe here only because the turn lock is held:
        one turn runs at a time, so no other turn can observe the swap. The
        words are not lost - :meth:`_spoken_answer` recovers them from the
        report, where the SPEAK handler records them.
        """
        context = self._engine.context
        if speak:
            yield
            return
        original = context.speaker
        context.speaker = NullSpeaker()
        try:
            yield
        finally:
            context.speaker = original

    @staticmethod
    def _unresolved_target(intent: Intent) -> str:
        return intent.slot("spoken") or intent.slot("target")

    def _try_learn_and_retry(
        self, command: str, outcome: LearningOutcome | None, *, speak: bool = True
    ) -> Turn | None:
        """Search -> Ask already happened; this is Remember -> Rule Planner
        next time, made to happen in the very same turn.

        Rebuilds the parser from the freshly learned config (catalogue writes
        reload ``AppConfig`` as part of the write - see
        ``ConfigService.upsert_catalog_entry``/``upsert_command``) and
        re-enters the pipeline for the same command, this time with the Rule
        Planner able to resolve it.
        """
        if outcome is None:
            return None
        _LOGGER.info("Learned %s %r", outcome.kind, outcome.key)
        if speak:
            self._speaker.say(outcome.spoken)
        self._config = outcome.config
        self._parser = create_parser(outcome.config)
        self._engine.context.config = outcome.config
        refresh = getattr(self._planner, "refresh_config", None)
        if callable(refresh):
            refresh(outcome.config)
        return self._plan_and_execute(
            command, self._parser.parse(command), retrying=True, speak=speak
        )

    def _finish(
        self,
        command: str,
        intent: Intent,
        plan: Plan,
        *,
        report: ExecutionReport | None = None,
        reason: str = "",
        understood: bool = True,
        speak: bool = True,
    ) -> Turn:
        """Report the outcome to the console and to the user, then return it.

        The single funnel for user-facing speech.  Handlers return results, the
        engine logs them, and the words are chosen here - so a plan of seven
        actions produces one sentence, not seven.

        ``speak=False`` silences the funnel without bypassing it: the words are
        still composed, still recorded, and still returned on the
        :class:`Turn` - they just are not said out loud.
        """
        outcome = TurnOutcome(
            command=command,
            intent=intent,
            plan=plan,
            report=report or ExecutionReport(),
            reason=reason,
            understood=understood,
        )

        spoken = self._feedback.compose(outcome)
        self._status.finished(success=outcome.succeeded, message=spoken)
        # A conversational plan answers for itself, so the composer returns ""
        # (core/feedback.py) - correct for speech, useless for a caller that
        # wants the reply as text. Recover the answer the plan gave.
        self._last_response = spoken or self._spoken_answer(outcome.report)
        if spoken and speak:
            # Through the configured speaker, so barge-in still applies.
            self._state = AssistantState.SPEAKING
            self._speaker.say(spoken)

        # Every path through the pipeline ends here - this is the one place
        # that always returns to IDLE, whether or not anything was said.
        self._state = AssistantState.IDLE

        self._memory.record_conversation(command, spoken, intent=intent.name)
        if outcome.succeeded and intent.type in (
            IntentType.OPEN_PROJECT,
            IntentType.OPEN_APPLICATION,
        ):
            target = intent.slot("target") or intent.slot("application")
            if target:
                kind = (
                    "project" if intent.type is IntentType.OPEN_PROJECT else "application"
                )
                self._memory.record_context(kind, target)

        return Turn(command, intent, plan, outcome.report, response=self._last_response)

    @staticmethod
    def _spoken_answer(report: ExecutionReport) -> str:
        """What the plan's own SPEAK actions said, joined into one reply.

        ``actions.speech.speak`` records the line it voiced on the result, so
        the answer survives whether or not it was actually audible.
        """
        return " ".join(
            str(result.data["text"])
            for result in report.results
            if result.success and "text" in result.data
        ).strip()

    # -- history ------------------------------------------------------------

    def _record(self, turn: Turn, *, duration: float) -> None:
        """Store the outcome and play the matching cue.

        Meta commands are skipped so that "repeat last command" never repeats
        itself, and so "what did I just run?" reports a real command.
        """
        succeeded = bool(turn.plan) and turn.report.succeeded
        self._sounds.play(SoundEvent.SUCCESS if succeeded else SoundEvent.ERROR)

        if turn.intent.name in NON_REPEATABLE_INTENTS:
            return

        failures = turn.report.failures
        self._history.record(
            HistoryEntry.create(
                turn.transcript,
                success=succeeded,
                intent=turn.intent.name,
                duration=duration,
                detail=failures[0].message if failures else "",
            )
        )

    def _repeat_last(self, *, learn: bool = True, speak: bool = True) -> Turn:
        """Re-run the previous command.

        This lives in the assistant rather than the planner because repeating
        is a control-flow decision - it re-enters the pipeline - not a plan.
        That re-entry is why the turn lock is an ``RLock``.
        """
        previous = self._history.last()
        if previous is None:
            _LOGGER.info("Nothing to repeat")
            return self._finish(
                "repeat last command",
                Intent(name="repeat_last"),
                Plan.empty("repeat_last"),
                reason="I have no previous command to repeat",
                speak=speak,
            )

        # Narration, not feedback: the repeated command reports its own outcome.
        _LOGGER.info("Repeating: %r", previous.command)
        if speak:
            self._speaker.say(f"Repeating: {previous.command}.")
        return self.handle_command(previous.command, learn=learn, speak=speak)

    # -- helpers ------------------------------------------------------------

    @staticmethod
    def _is_unresolved(intent: Intent) -> bool:
        """True when the parser could not work out what the target was."""
        return not intent.is_known or intent.name in POLYMORPHIC_INTENTS

    def _is_conversation_exit(self, command: str) -> bool:
        """ "cancel" / "never mind" - leave the conversation, keep running."""
        normalized = normalize_text(command)
        return any(
            normalized == normalize_text(phrase)
            for phrase in self._config.wake_word.conversation_exit_phrases
        )

    def _is_exit_phrase(self, command: str) -> bool:
        normalized = normalize_text(command)
        return any(
            normalized == normalize_text(phrase)
            for phrase in self._config.assistant.exit_phrases
        )

    @property
    def is_running(self) -> bool:
        return self._running
