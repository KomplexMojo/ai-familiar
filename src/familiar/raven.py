"""Starts the whole raven: `python -m familiar`. See docs/raven.md.

Every part that has no setting is simulated, so it also runs without any hardware.
"""

import logging
import math
import os
import sys
import time
from array import array
from collections.abc import Iterable, Iterator, Mapping
from contextlib import nullcontext
from dataclasses import dataclass
from queue import Empty, SimpleQueue
from threading import Thread

from familiar import sim
from familiar.hearing import LocalSpeechDetector
from familiar.interfaces import (
    MAX_VOLUME,
    PIECE_MS,
    SPEAK_PIECE_BYTES,
    SPEAK_RATE,
    LanguageModel,
    Microphone,
    Speaker,
    SpeechDetector,
    SpeechToText,
    TextToSpeech,
    Unavailable,
)
from familiar.lines import Line
from familiar.loop import ConversationLoop, State
from familiar.protocol import Computer, RemoteSpeechToText, RemoteTextToSpeech
from familiar.router import Router, router_from
from familiar.sound import AlsaMicrophone, AlsaSpeaker

RECORD_AGAIN_S = 30.0

log = logging.getLogger(__name__)


class SettingsError(Exception):
    """A setting is missing or can't be right. Never holds a token or a key."""


def _beep() -> bytes:
    """Return a soft tone that fades in and out."""
    count = SPEAK_PIECE_BYTES // 2
    return array(
        "h",
        [
            round(
                6000
                * math.sin(math.pi * at / count)
                * math.sin(2 * math.pi * 440 * at / SPEAK_RATE)
            )
            for at in range(count)
        ],
    ).tobytes()


BEEP = _beep()


class TypedMicrophone(sim.SimMicrophone):
    """Hears what is typed, one line for each question, in real time."""

    def __init__(self, typed: Iterable[str]) -> None:
        super().__init__()
        self._typed = typed
        self._lines: SimpleQueue[str] = SimpleQueue()
        self._ended = False
        Thread(target=self._collect, daemon=True).start()

    def _collect(self) -> None:
        for line in self._typed:
            if line.strip().lower() == sim.STOP_WORD:
                self.say(line)
            elif line.strip():
                self._lines.put(line)
        self._ended = True

    def hear_next(self) -> bool:
        """Start on the next line, or return False if there will be none."""
        ended = self._ended  # First: a line may come between these two.
        if self._pieces:
            return True
        try:
            self.say(f"{sim.WAKE_WORD} {self._lines.get_nowait()}")
        except Empty:
            return not ended
        return True

    def read(self) -> bytes:
        time.sleep(PIECE_MS / 1000)
        return super().read()


class PrintingSpeaker(sim.SimSpeaker):
    """Prints what it would say."""

    def wait(self) -> None:
        super().wait()
        if self.played:
            print(f"Raven: {sim.text_in(self.played)}", flush=True)
            self.played.clear()


class PretendSpeechToText(SpeechToText):
    """Stands in for the speech computer when there is a real microphone."""

    def check(self) -> None:
        """It always works."""

    def transcribe(self, pieces: Iterable[bytes]) -> str:
        for _ in pieces:
            pass
        return "Hello, can you hear me?"


class BeepingTextToSpeech(TextToSpeech):
    """Stands in for the speech computer when there is a real speaker."""

    def check(self) -> None:
        """It always works."""

    def speak(self, text: str) -> Iterator[bytes]:
        for _ in text.split():
            yield from (BEEP, bytes(SPEAK_PIECE_BYTES))


@dataclass
class Parts:
    microphone: Microphone
    detector: SpeechDetector
    speaker: Speaker
    speech_to_text: SpeechToText
    language_model: LanguageModel
    text_to_speech: TextToSpeech

    def __str__(self) -> str:
        rows = []
        for name, part in vars(self).items():
            simulated = type(part).__module__ in (sim.__name__, __name__)
            kind = "simulated" if simulated else "real"
            rows.append(f"  {name.replace('_', ' ')}: {kind}")
        return "\n".join(rows)


def parts_from(settings: Mapping[str, str], typed: Iterable[str]) -> Parts:
    """Build each part that has settings, and simulate the others.

    `typed` is what a simulated microphone hears, line by line.
    """
    computer = None
    if url := settings.get("SPEECH_URL"):
        try:
            computer = Computer(url, settings.get("SPEECH_TOKEN", ""))
        except ValueError as error:
            raise SettingsError(f"SPEECH_URL or SPEECH_TOKEN: {error}") from error
    try:
        router = router_from(settings)
    except ValueError as error:
        raise SettingsError(str(error)) from error
    volume = settings.get("SPEAKER_VOLUME") or "7"
    if volume not in map(str, range(MAX_VOLUME + 1)):
        raise SettingsError(f"SPEAKER_VOLUME must be from 0 to {MAX_VOLUME}")

    # Simulated sound holds words as text, which only simulators understand. So each
    # side of the speech computer is used only along with the real device.
    microphone: Microphone
    if device := settings.get("MICROPHONE_DEVICE"):
        microphone = AlsaMicrophone(device)
        try:
            detector = LocalSpeechDetector()
        except Unavailable as error:
            raise SettingsError(
                f'{error}: run `pip install -e ".[hearing]"`'
            ) from error
        to_text = RemoteSpeechToText(computer) if computer else PretendSpeechToText()
    else:
        microphone = TypedMicrophone(typed)
        detector = sim.SimSpeechDetector()
        to_text = sim.SimSpeechToText()
    if device := settings.get("SPEAKER_DEVICE"):
        speaker = AlsaSpeaker(device, int(volume))
        to_speech = RemoteTextToSpeech(computer) if computer else BeepingTextToSpeech()
    else:
        speaker = PrintingSpeaker()
        to_speech = sim.SimTextToSpeech()
    model = router if router.has_models else sim.SimLanguageModel()
    return Parts(microphone, detector, speaker, to_text, model, to_speech)


def record_lines(
    voice: TextToSpeech, recordings: dict[Line, list[bytes]], every: float
) -> None:
    """Replace each recording by the real voice, trying until all are done."""
    left = list(recordings)
    told = False
    while True:
        try:
            while left:
                if pieces := list(voice.speak(left[0].value)):
                    recordings[left[0]] = pieces
                left.pop(0)
            return
        except Unavailable as error:
            if not told:
                told = True
                log.warning("Beeps for now: the speech computer fails. %s", error)
            time.sleep(every)


def recordings_for(parts: Parts) -> dict[Line, list[bytes]]:
    """Return sounds for all fixed lines. The real voice follows when it can.

    The lines are recorded for good in issue #20. Until then, the speech computer says
    each one once after every start, and they are kept in memory only.
    """
    voice = parts.text_to_speech
    if not isinstance(voice, RemoteTextToSpeech):
        return {line: list(voice.speak(line.value)) for line in Line}
    beeps = BeepingTextToSpeech()
    recordings = {line: list(beeps.speak(line.value)) for line in Line}
    Thread(
        target=record_lines, args=(voice, recordings, RECORD_AGAIN_S), daemon=True
    ).start()
    return recordings


def run(parts: Parts) -> None:
    """Hold conversations. Ends only when a simulated microphone has no more to hear."""
    model, microphone = parts.language_model, parts.microphone
    with model if isinstance(model, Router) else nullcontext():
        loop = ConversationLoop(**vars(parts), recordings=recordings_for(parts))
        try:
            while True:
                if isinstance(microphone, TypedMicrophone) and loop.state is State.IDLE:
                    if not microphone.hear_next():
                        return
                loop.step()
        finally:
            if isinstance(microphone, AlsaMicrophone):
                microphone.close()
            parts.speaker.stop()


def main() -> None:
    logging.basicConfig(format="%(levelname)s: %(message)s")
    try:
        parts = parts_from(os.environ, sys.stdin)
        print(f"The raven is awake.\n{parts}", flush=True)
        if isinstance(parts.microphone, TypedMicrophone):
            print("Type a question and press Enter. Ctrl+C ends it.", flush=True)
        else:
            print('Say "Hey Jarvis", then a question. Ctrl+C ends it.', flush=True)
        run(parts)
    except SettingsError as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        pass
