"""Simulators for every device and service. No hardware, no network, no AI.

Simulated sound carries its words as text, one word per piece, so the simulated
detector and speech-to-text can "hear" what was said. Set `broken = True` on any
simulator to make it raise Unavailable.

Run `python -m familiar.sim` to see one conversation.
"""

import secrets
from collections import deque
from collections.abc import Iterable, Iterator, Sequence
from threading import Thread

from familiar.interfaces import (
    LISTEN_PIECE_BYTES,
    MAX_VOLUME,
    PIECE_MS,
    SPEAK_PIECE_BYTES,
    Battery,
    BatteryReading,
    Camera,
    Heard,
    LanguageModel,
    Light,
    Lights,
    Message,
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
from familiar.server import SpeechServer

SILENCE = bytes(LISTEN_PIECE_BYTES)
WAKE_WORD = "raven"
STOP_WORD = "stop"
END_OF_SPEECH_MS = 700
_MARK = b"\x7fSIM"


def spoken(text: str, size: int = LISTEN_PIECE_BYTES) -> list[bytes]:
    """Return simulated sound for `text`, as microphone pieces by default."""
    pieces = []
    for word in text.split():
        data = word.encode()
        pieces.append((_MARK + bytes([len(data)]) + data).ljust(size, b"\0"))
    return pieces


def word_in(piece: bytes) -> str:
    """Return the word in a simulated piece, or "" if it holds none."""
    if not piece.startswith(_MARK):
        return ""
    start = len(_MARK) + 1
    return piece[start : start + piece[len(_MARK)]].decode()


def text_in(pieces: Iterable[bytes]) -> str:
    return " ".join(filter(None, map(word_in, pieces)))


class _Breakable:
    broken = False

    def _work(self) -> None:
        if self.broken:
            raise Unavailable(f"{type(self).__name__} is broken")

    def check(self) -> None:
        self._work()


class SimMicrophone(_Breakable, Microphone):
    """Hears what `say` was given, then silence."""

    muted = False

    def __init__(self) -> None:
        self._pieces: deque[bytes] = deque()

    def say(self, text: str) -> None:
        self._pieces.extend(spoken(text))

    def read(self) -> bytes:
        self._work()
        piece = self._pieces.popleft() if self._pieces else SILENCE
        return SILENCE if self.muted else piece


class SimSpeaker(_Breakable, Speaker):
    """Plays its queue only in `wait`, so a test can stop it first."""

    volume = 5

    def __init__(self) -> None:
        self.queue: list[bytes] = []
        self.played: list[bytes] = []

    def set_volume(self, level: int) -> None:
        self._work()
        if not 0 <= level <= MAX_VOLUME:
            raise ValueError(f"the volume goes from 0 to {MAX_VOLUME}")
        self.volume = level

    def play(self, piece: bytes) -> None:
        self._work()
        self.queue.append(piece)

    def wait(self) -> None:
        self._work()
        self.played += self.queue
        self.queue.clear()

    def stop(self) -> None:
        self._work()
        self.queue.clear()


class SimCamera(_Breakable, Camera):
    """Returns bytes with JPEG start and end marks. They hold no picture."""

    def __init__(self) -> None:
        self.photos_taken = 0

    def take_photo(self) -> bytes:
        self._work()
        self.photos_taken += 1
        return b"\xff\xd8 simulated photo \xff\xd9"


class SimLights(_Breakable, Lights):
    def __init__(self) -> None:
        self._on: set[Light] = set()

    def is_on(self, light: Light) -> bool:
        self._work()
        return light in self._on

    def switch(self, light: Light, on: bool) -> None:
        self._work()
        if on:
            self._on.add(light)
        else:
            self._on.discard(light)


class SimBattery(_Breakable, Battery):
    """Reports whatever `reading` is set to."""

    def __init__(self) -> None:
        self.reading = BatteryReading(percent=100, charging=False)

    def read(self) -> BatteryReading:
        self._work()
        return self.reading


class SimSpeechDetector(_Breakable, SpeechDetector):
    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self._speaking = False
        self._quiet_ms = 0

    def hear(self, piece: bytes) -> Heard | None:
        self._work()
        word = word_in(piece).strip(".,!?").lower()
        if word in (WAKE_WORD, STOP_WORD):
            self._quiet_ms = 0
            return Heard.WAKE if word == WAKE_WORD else Heard.STOP
        if word:
            self._speaking = True
            self._quiet_ms = 0
        elif self._speaking:
            self._quiet_ms += PIECE_MS
            if self._quiet_ms >= END_OF_SPEECH_MS:
                self.reset()
                return Heard.END_OF_SPEECH
        return None


class SimSpeechToText(_Breakable, SpeechToText):
    def transcribe(self, pieces: Iterable[bytes]) -> str:
        self._work()
        return text_in(pieces)


class SimTextToSpeech(_Breakable, TextToSpeech):
    def speak(self, text: str) -> Iterator[bytes]:
        self._work()
        yield from spoken(text, SPEAK_PIECE_BYTES)


class SimLanguageModel(_Breakable, LanguageModel):
    """Repeats the question. `delay` is pretended, so tests do not wait for it."""

    delay = 0.0

    def answer(
        self,
        messages: Sequence[Message],
        *,
        timeout: float,
        photo: bytes | None = None,
    ) -> str:
        self._work()
        if self.delay > timeout:
            raise Unavailable("SimLanguageModel took too long")
        seen = " and showed me a photo" if photo else ""
        return f"You said: {messages[-1].text}{seen}"


class SimComputer:
    """A computer with simulated speech engines, on this machine's own loopback.

    Use it in a `with` block. It is reachable only inside the block.
    """

    def __init__(
        self,
        speech_to_text: SpeechToText | None = None,
        text_to_speech: TextToSpeech | None = None,
    ) -> None:
        self.speech_to_text = speech_to_text or SimSpeechToText()
        self.text_to_speech = text_to_speech or SimTextToSpeech()

    def __enter__(self) -> Computer:
        token = secrets.token_urlsafe(32)
        self._server = SpeechServer(
            ("127.0.0.1", 0), token, self.speech_to_text, self.text_to_speech
        )
        Thread(target=self._server.serve_forever, args=(0.02,), daemon=True).start()
        return Computer(f"http://127.0.0.1:{self._server.server_port}", token)

    def __exit__(self, *_: object) -> None:
        self._server.shutdown()
        self._server.server_close()


def recordings() -> dict[Line, list[bytes]]:
    """Return a simulated recording of every line the raven keeps on board."""
    return {line: spoken(line.value, SPEAK_PIECE_BYTES) for line in Line}


def main() -> None:
    """Have one conversation."""
    microphone, speaker = SimMicrophone(), SimSpeaker()
    microphone.say("raven what are you")
    print("Simulated microphone: raven what are you")
    with SimComputer() as computer:
        loop = ConversationLoop(
            microphone=microphone,
            detector=SimSpeechDetector(),
            speaker=speaker,
            speech_to_text=RemoteSpeechToText(computer),
            language_model=SimLanguageModel(),
            text_to_speech=RemoteTextToSpeech(computer),
            recordings=recordings(),
        )
        state = None
        while not (speaker.played and loop.state is State.IDLE):
            if loop.state is not state:
                state = loop.state
                print(f"Raven: {state.value}")
            loop.step()
    print(f"Simulated speaker: {text_in(speaker.played)}")
    print("Raven: idle")


if __name__ == "__main__":
    main()
