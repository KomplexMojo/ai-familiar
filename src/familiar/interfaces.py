"""What the raven needs from its devices and services.

Every interface here has a simulator in `sim.py`. The drivers for the microphone and
the speaker are in `sound.py`, the speech detector is in `hearing.py`, the speech
engines are in `engines.py`, the AI models are in `chat.py`, and all others are in
`drivers.py`. Calls block until
they are done. They raise `Unavailable` when something does not work, never an error
that belongs to one device or library.

All sound is 16-bit little-endian mono, cut into pieces of 80 ms. The microphone
side is 16 kHz and the speaker side is 24 kHz.
"""

from abc import ABC, abstractmethod
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from enum import Enum
from typing import Literal

PIECE_MS = 80
LISTEN_RATE = 16_000
SPEAK_RATE = 24_000
LISTEN_PIECE_BYTES = LISTEN_RATE * PIECE_MS // 1000 * 2
SPEAK_PIECE_BYTES = SPEAK_RATE * PIECE_MS // 1000 * 2
MAX_VOLUME = 10


class Unavailable(Exception):
    """A device or service is missing, asleep, too slow or broken."""


class Refused(Unavailable):
    """A computer answered, but did not accept the raven's token."""


# Devices inside the raven


class Microphone(ABC):
    @property
    @abstractmethod
    def muted(self) -> bool:
        """Whether the physical microphone switch is off."""

    @abstractmethod
    def read(self) -> bytes:
        """Wait for the next LISTEN_PIECE_BYTES of sound. All zeros while muted."""


class Speaker(ABC):
    @property
    @abstractmethod
    def volume(self) -> int:
        """The volume, from 0 (silent) to MAX_VOLUME."""

    @abstractmethod
    def set_volume(self, level: int) -> None:
        """Set the volume. Raises ValueError outside 0 to MAX_VOLUME."""

    @abstractmethod
    def play(self, piece: bytes) -> None:
        """Queue SPEAK_PIECE_BYTES of sound. May wait for room in the queue."""

    @abstractmethod
    def wait(self) -> None:
        """Wait until everything queued has been played or stopped."""

    @abstractmethod
    def stop(self) -> None:
        """Go quiet at once and drop the queue. Safe to call from another thread."""


class Camera(ABC):
    @abstractmethod
    def take_photo(self) -> bytes:
        """Take exactly one photo and return it as a JPEG. Never saves it."""


class Light(Enum):
    MICROPHONE = "microphone"
    CAMERA = "camera"


class Lights(ABC):
    """The lights that show when the microphone and the camera are in use."""

    @abstractmethod
    def is_on(self, light: Light) -> bool: ...

    @abstractmethod
    def switch(self, light: Light, on: bool) -> None: ...


@dataclass(frozen=True)
class BatteryReading:
    percent: int
    charging: bool


class Battery(ABC):
    @abstractmethod
    def read(self) -> BatteryReading:
        """Return the reading right now, with no smoothing."""


# Services. The detector runs in the raven; the others run on any computer.


class Heard(Enum):
    WAKE = "wake"
    STOP = "stop"
    END_OF_SPEECH = "end of speech"


class SpeechDetector(ABC):
    @abstractmethod
    def hear(self, piece: bytes) -> Heard | None:
        """Take the next microphone piece and report what it completed, if anything.

        END_OF_SPEECH comes once, about 0.7 s after someone who spoke goes quiet.
        The wake phrase and "stop" do not count as speech here, and do not end it
        either. Call `reset` after them to leave out what was said before.
        """

    @abstractmethod
    def reset(self) -> None:
        """Forget the sound heard so far."""


class Service(ABC):
    """A service that can run on another computer, so it may be unreachable."""

    @abstractmethod
    def check(self) -> None:
        """Return quickly if the service is ready, or raise Unavailable."""


class SpeechToText(Service):
    @abstractmethod
    def transcribe(self, pieces: Iterable[bytes]) -> str:
        """Turn microphone pieces into text. They may still be being recorded."""


class TextToSpeech(Service):
    @abstractmethod
    def speak(self, text: str) -> Iterator[bytes]:
        """Yield speaker pieces as they are ready. Errors come while iterating."""


@dataclass(frozen=True)
class Message:
    role: Literal["system", "user", "assistant"]
    text: str


class LanguageModel(Service):
    @abstractmethod
    def answer(
        self,
        messages: Sequence[Message],
        *,
        timeout: float,
        photo: bytes | None = None,
    ) -> str:
        """Answer the last message, or raise Unavailable after `timeout` seconds.

        `photo` is a JPEG that belongs to the last message.
        """
