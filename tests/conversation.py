"""Whole simulated conversations, in simulated time.

Time moves 80 ms with each microphone piece, and only when every other thread is
done or asleep. So 25 seconds pass at once, and always in the same way.
"""

import threading
from math import inf

import pytest

from familiar import sim
from familiar.interfaces import PIECE_MS
from familiar.loop import Clock, ConversationLoop, State

PIECE_S = PIECE_MS / 1000


class SimClock(Clock):
    def __init__(self):
        self._time = 0.0
        self._busy = 0
        self._sleepers = []
        self._changed = threading.Condition()
        self._this_thread = threading.local()

    def now(self):
        return self._time

    def start(self, work):
        def run():
            self._this_thread.is_worker = True
            try:
                work()
            finally:
                self._add_busy(-1)

        self._add_busy(1)
        super().start(run)

    def sleep(self, seconds):
        if not getattr(self._this_thread, "is_worker", False):
            self._advance(seconds)
            return
        with self._changed:
            end = self._time + seconds
            if end <= self._time:
                return
            self._sleepers.append(end)
            self._add_busy(-1)
            self._changed.wait_for(lambda: self._time >= end)

    def _add_busy(self, change):
        with self._changed:
            self._busy += change
            self._changed.notify_all()

    def _advance(self, seconds):
        with self._changed:
            self.settle()
            self._time += seconds
            due = [end for end in self._sleepers if end <= self._time]
            self._sleepers = [end for end in self._sleepers if end > self._time]
            self._add_busy(len(due))
            self.settle()

    def settle(self):
        """Wait until every other thread is done or asleep."""
        with self._changed:
            if not self._changed.wait_for(lambda: self._busy == 0, 20):
                # Not an Exception, because the loop catches those.
                pytest.fail("a thread is stuck")


class TimedMicrophone(sim.SimMicrophone):
    def __init__(self, clock):
        super().__init__()
        self._clock = clock

    def read(self):
        piece = super().read()
        self._clock.sleep(PIECE_S)
        return piece


class TimedSpeaker(sim.SimSpeaker):
    """Plays one piece every 80 ms. `sounds` holds when each one was heard."""

    def __init__(self, clock):
        super().__init__()
        self._clock = clock
        self._free_at = 0.0
        self.sounds = []

    def play(self, piece):
        self._work()
        start = max(self._clock.now(), self._free_at)
        self.sounds.append((start, sim.word_in(piece)))
        self._free_at = start + PIECE_S

    def wait(self):
        self._work()
        while (left := self._free_at - self._clock.now()) > 0:
            self._clock.sleep(left)

    def stop(self):
        self._work()
        now = self._clock.now()
        self.sounds = [sound for sound in self.sounds if sound[0] < now]
        self._free_at = now


class TimedSpeechToText(sim.SimSpeechToText):
    def __init__(self, clock):
        self._clock = clock
        self.delay = 0.2
        self.calls = 0

    def transcribe(self, pieces):
        self.calls += 1
        self._clock.sleep(self.delay)
        return super().transcribe(pieces)


class TimedLanguageModel(sim.SimLanguageModel):
    """Takes `delay` seconds, even when that is longer than it was allowed."""

    def __init__(self, clock):
        self._clock = clock
        self.delay = 0.2
        self.questions = []
        self.timeouts = []
        self.reply = None

    def answer(self, messages, *, timeout, photo=None):
        self.questions.append([message.text for message in messages])
        self.timeouts.append(timeout)
        self._clock.sleep(self.delay)
        answer = super().answer(messages, timeout=inf, photo=photo)
        return answer if self.reply is None else self.reply


class TimedTextToSpeech(sim.SimTextToSpeech):
    """Waits `delay` before the first piece, or after `words` pieces.

    With `fail_after`, it breaks after that many pieces.
    """

    def __init__(self, clock):
        self._clock = clock
        self.delay = 0
        self.words = 0
        self.fail_after = None

    def speak(self, text):
        for count, piece in enumerate(super().speak(text)):
            if count == self.words:
                self._clock.sleep(self.delay)
            if count == self.fail_after:
                raise sim.Unavailable("lost halfway")
            yield piece


class Conversation:
    """A raven made of simulators. Replace any of them by name."""

    def __init__(self, **replacements):
        self.clock = SimClock()
        parts = {
            "microphone": TimedMicrophone(self.clock),
            "detector": sim.SimSpeechDetector(),
            "speaker": TimedSpeaker(self.clock),
            "speech_to_text": TimedSpeechToText(self.clock),
            "language_model": TimedLanguageModel(self.clock),
            "text_to_speech": TimedTextToSpeech(self.clock),
        } | replacements
        for name, part in parts.items():
            setattr(self, name, part)
        self.loop = ConversationLoop(
            **parts, recordings=sim.recordings(), clock=self.clock
        )
        self.changes = [(0.0, State.IDLE)]

    @property
    def states(self):
        return [state for _, state in self.changes]

    @property
    def said(self):
        return " ".join(word for _, word in self.speaker.sounds)

    def when(self, state):
        """Return the last time it went to `state`."""
        return next(t for t, found in reversed(self.changes) if found is state)

    def step(self):
        self.loop.step()
        self.clock.settle()
        if self.loop.state is not self.changes[-1][1]:
            self.changes.append((self.clock.now(), self.loop.state))

    def run(self, seconds):
        end = self.clock.now() + seconds
        while self.clock.now() < end:
            self.step()

    def run_until(self, state, limit=60):
        end = self.clock.now() + limit
        while self.loop.state is not state:
            assert self.clock.now() < end, f"never got to {state}"
            self.step()

    def ask(self, question="what are you"):
        """Say the wake word and a question, and wait until it is idle again."""
        self.microphone.say(f"raven {question}")
        self.run_until(State.LISTENING)
        self.run_until(State.IDLE)
