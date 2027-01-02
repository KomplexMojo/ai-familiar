"""The conversation loop: wake, listen, think, speak, return to idle.

The states and everything that can go wrong are in docs/conversation.md.

The loop's own thread only reads the microphone, so it can hear "stop" at any
time. Each question is answered in a thread of its own. That thread may get stuck
on a computer that does not answer: the loop then leaves it behind, and nothing
it does later can be heard.
"""

import logging
import time
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from threading import RLock, Thread

from familiar.interfaces import (
    PIECE_MS,
    Heard,
    LanguageModel,
    Message,
    Microphone,
    Speaker,
    SpeechDetector,
    SpeechToText,
    TextToSpeech,
)

HUM_AFTER_S = 2.0
GIVE_UP_AFTER_S = 25.0
LISTEN_LIMIT_S = 15.0

log = logging.getLogger(__name__)


class State(Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"


class Line(Enum):
    """What the raven says from a recording, so it needs no other computer."""

    HUM = "Hmm."
    MICROPHONE_OFF = "My microphone is off."
    NOT_HEARD = "I didn't catch a question."
    CANNOT_HEAR = "My hearing is not working."
    CANNOT_UNDERSTAND = "I can't make out speech right now."
    CANNOT_THINK = "I can't get an answer right now."
    CANNOT_SPEAK = "I can't find my voice right now."
    TOO_SLOW = "This is taking too long, so I gave up."


class Clock:
    """Time and threads. Tests replace it, so they do not have to wait."""

    def now(self) -> float:
        return time.monotonic()

    def sleep(self, seconds: float) -> None:
        time.sleep(seconds)

    def start(self, work: Callable[[], None]) -> None:
        Thread(target=work, daemon=True).start()


@dataclass
class _Turn:
    """One answer or recorded line, shared by the loop and the thread making it.

    The loop sets `over` and `hummed`. The thread sets the rest.
    """

    waiting_since: float | None = None  # None while not waiting for a computer
    speaking: bool = False
    failure: Line | None = None
    done: bool = False
    over: bool = False
    hummed: bool = False


class ConversationLoop:
    def __init__(
        self,
        *,
        microphone: Microphone,
        detector: SpeechDetector,
        speaker: Speaker,
        speech_to_text: SpeechToText,
        language_model: LanguageModel,
        text_to_speech: TextToSpeech,
        recordings: Mapping[Line, Sequence[bytes]],
        clock: Clock | None = None,
    ) -> None:
        """`recordings` holds the speaker pieces of every line."""
        if missing := [line.name for line in Line if not recordings.get(line)]:
            raise ValueError(f"no recording for {', '.join(missing)}")
        self._microphone = microphone
        self._detector = detector
        self._speaker = speaker
        self._speech_to_text = speech_to_text
        self._language_model = language_model
        self._text_to_speech = text_to_speech
        self._recordings = recordings
        self._clock = clock or Clock()
        # Held while sound is queued, so a turn that is over can't add any.
        self._queueing = RLock()
        self._recording: list[bytes] | None = None
        self._listening_since = 0.0
        self._turn: _Turn | None = None
        self._said_cannot_hear = False

    @property
    def state(self) -> State:
        if self._turn:
            return State.SPEAKING if self._turn.speaking else State.THINKING
        return State.IDLE if self._recording is None else State.LISTENING

    def run(self) -> None:
        while True:
            self.step()

    def step(self) -> None:
        """Take one microphone piece and do what it and the time call for."""
        try:
            piece = self._microphone.read()
            muted = self._microphone.muted
            heard = self._detector.hear(piece)
            # First, so a wake word heard just as a turn finishes still counts.
            self._drop_finished_turn()
            woken = heard is Heard.WAKE and self.state is State.IDLE
            stopped = heard is Heard.STOP and self._turn is not None
            if woken:
                self._said_cannot_hear = False
            if woken or stopped:
                self._detector.reset()
        except Exception as error:
            _log_failure("hearing", error)
            self._clock.sleep(PIECE_MS / 1000)
            # Say it once, not for as long as it lasts.
            if not self._said_cannot_hear:
                self._said_cannot_hear = True
                self._fail(Line.CANNOT_HEAR)
            else:
                self._drop_finished_turn()
                if self._turn:
                    self._follow(self._turn)
            return

        if stopped:
            self._end_turn()
        elif self._turn:
            self._follow(self._turn)
        elif self._recording is not None:
            self._listen(self._recording, piece, heard, muted)
        elif woken:
            self._recording = []
            self._listening_since = self._clock.now()

    def _listen(
        self, recording: list[bytes], piece: bytes, heard: Heard | None, muted: bool
    ) -> None:
        recording.append(piece)
        now = self._clock.now()
        if muted:
            self._fail(Line.MICROPHONE_OFF)
        elif heard is Heard.END_OF_SPEECH:
            self._recording = None
            self._turn = turn = _Turn(waiting_since=now)
            self._clock.start(lambda: self._answer(turn, recording))
        elif now - self._listening_since >= LISTEN_LIMIT_S:
            self._fail(Line.NOT_HEARD)

    def _follow(self, turn: _Turn) -> None:
        since = turn.waiting_since
        waited = 0.0 if since is None else self._clock.now() - since
        # First, because a service that runs out of time also reports a failure.
        if waited >= GIVE_UP_AFTER_S:
            self._fail(Line.TOO_SLOW)
        elif turn.failure:
            self._fail(turn.failure)
        elif waited >= HUM_AFTER_S and not turn.speaking and not turn.hummed:
            turn.hummed = True
            self._clock.start(lambda: self._hum(turn))

    def _drop_finished_turn(self) -> None:
        if self._turn and self._turn.done:
            self._turn = None

    def _fail(self, line: Line) -> None:
        """Drop whatever was going on and say what went wrong."""
        self._end_turn()
        self._recording = None
        self._turn = turn = _Turn(speaking=True)
        self._clock.start(lambda: self._say(turn, line))

    def _end_turn(self) -> None:
        if not self._turn:
            return
        self._turn.over = True
        self._turn = None
        try:
            # The first stop also frees a thread that waits for room in the queue.
            # The second drops a piece that it may have added just after.
            self._speaker.stop()
            with self._queueing:
                self._speaker.stop()
        except Exception as error:
            _log_failure("stopping the speaker", error)

    # Everything below runs in threads of its own.

    def _answer(self, turn: _Turn, recording: list[bytes]) -> None:
        failure = Line.CANNOT_UNDERSTAND
        try:
            deadline = turn.waiting_since + GIVE_UP_AFTER_S
            question = self._speech_to_text.transcribe(recording).strip()
            if turn.over:
                return
            if not question:
                turn.failure = Line.NOT_HEARD
                return

            failure = Line.CANNOT_THINK
            answer = self._language_model.answer(
                [Message("user", question)], timeout=deadline - self._clock.now()
            ).strip()
            if turn.over:
                return
            if not answer:
                turn.failure = failure
                return

            failure = Line.CANNOT_SPEAK
            for piece in self._text_to_speech.speak(answer):
                turn.waiting_since = None
                with self._queueing:
                    turn.speaking = True
                    self._play(turn, [piece])
                if turn.over:
                    return
                turn.waiting_since = self._clock.now()
            turn.waiting_since = None
            if not turn.speaking:
                turn.failure = failure
                return
            self._speaker.wait()
            turn.done = True
        except Exception as error:
            _log_failure("answering", error)
            turn.failure = failure

    def _hum(self, turn: _Turn) -> None:
        try:
            with self._queueing:
                if not turn.speaking:
                    self._play(turn, self._recordings[Line.HUM])
        except Exception as error:
            _log_failure("humming", error)
            turn.failure = Line.CANNOT_SPEAK

    def _say(self, turn: _Turn, line: Line) -> None:
        try:
            self._play(turn, self._recordings[line])
            self._speaker.wait()
        except Exception as error:
            _log_failure("saying a recorded line", error)
        finally:
            turn.done = True

    def _play(self, turn: _Turn, pieces: Iterable[bytes]) -> None:
        with self._queueing:
            for piece in pieces:
                if turn.over:
                    return
                self._speaker.play(piece)


def _log_failure(doing: str, error: Exception) -> None:
    # Only the kind: the message could hold something that was said.
    log.warning("Failed while %s: %s", doing, type(error).__name__)
