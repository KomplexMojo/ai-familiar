"""Stubs for the real drivers. Nothing here works yet.

The other drivers are built: the speech engines in `engines.py`, the AI models in
`chat.py` and the speech detector in `hearing.py`.

To build one, fill in its methods and add it next to its simulator in
`tests/test_contract.py`, so the tests the simulator passes also run on it.
"""

from familiar.interfaces import (
    Battery,
    BatteryReading,
    Camera,
    Light,
    Lights,
    Microphone,
    Speaker,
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
