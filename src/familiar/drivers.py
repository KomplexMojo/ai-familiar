"""Stubs for the real drivers. Nothing here works yet.

The microphone and the speaker are built, in `sound.py`. So are the speech detector, in
`hearing.py`, and the AI models, in `chat.py`.

To build one, fill in its methods and add it next to its simulator in
`tests/test_contract.py`, so the tests the simulator passes also run on it.
"""

from collections.abc import Iterable, Iterator

from familiar.interfaces import (
    Battery,
    BatteryReading,
    Camera,
    Light,
    Lights,
    SpeechToText,
    TextToSpeech,
)

NOT_BUILT = "this driver is not built yet"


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
