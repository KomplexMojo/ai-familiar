"""Stubs for the real drivers. Nothing here works yet.

To build one, fill in its methods and add it next to its simulator in
`tests/test_contract.py`, so the tests the simulator passes also run on it.
"""

from collections.abc import Iterable, Iterator, Sequence

from familiar.interfaces import (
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
)

NOT_BUILT = "this driver is not built yet"


class MicrophoneDriver(Microphone):
    @property
    def muted(self) -> bool:
        raise NotImplementedError(NOT_BUILT)

    def read(self) -> bytes:
        raise NotImplementedError(NOT_BUILT)


class SpeakerDriver(Speaker):
    @property
    def volume(self) -> int:
        raise NotImplementedError(NOT_BUILT)

    def set_volume(self, level: int) -> None:
        raise NotImplementedError(NOT_BUILT)

    def play(self, piece: bytes) -> None:
        raise NotImplementedError(NOT_BUILT)

    def wait(self) -> None:
        raise NotImplementedError(NOT_BUILT)

    def stop(self) -> None:
        raise NotImplementedError(NOT_BUILT)


class CameraDriver(Camera):
    def take_photo(self) -> bytes:
        raise NotImplementedError(NOT_BUILT)


class LightsDriver(Lights):
    def is_on(self, light: Light) -> bool:
        raise NotImplementedError(NOT_BUILT)

    def switch(self, light: Light, on: bool) -> None:
        raise NotImplementedError(NOT_BUILT)


class BatteryDriver(Battery):
    def read(self) -> BatteryReading:
        raise NotImplementedError(NOT_BUILT)


class SpeechDetectorDriver(SpeechDetector):
    def hear(self, piece: bytes) -> Heard | None:
        raise NotImplementedError(NOT_BUILT)

    def reset(self) -> None:
        raise NotImplementedError(NOT_BUILT)


class SpeechToTextDriver(SpeechToText):
    """The speech-to-text engine, which runs on the computer, not in the raven."""

    def check(self) -> None:
        raise NotImplementedError(NOT_BUILT)

    def transcribe(self, pieces: Iterable[bytes]) -> str:
        raise NotImplementedError(NOT_BUILT)


class TextToSpeechDriver(TextToSpeech):
    """The text-to-speech engine, which runs on the computer, not in the raven."""

    def check(self) -> None:
        raise NotImplementedError(NOT_BUILT)

    def speak(self, text: str) -> Iterator[bytes]:
        raise NotImplementedError(NOT_BUILT)


class LanguageModelDriver(LanguageModel):
    def check(self) -> None:
        raise NotImplementedError(NOT_BUILT)

    def answer(
        self,
        messages: Sequence[Message],
        *,
        timeout: float,
        photo: bytes | None = None,
    ) -> str:
        raise NotImplementedError(NOT_BUILT)
