"""Stubs for the real drivers. Nothing here works yet.

The other drivers are built: the microphone and the speaker in `sound.py`, the speech
detector in `hearing.py`, the speech engines in `engines.py` and the AI models in
`chat.py`.

To build one, fill in its methods and add it next to its simulator in
`tests/test_contract.py`, so the tests the simulator passes also run on it.
"""

from familiar.interfaces import (
    Battery,
    BatteryReading,
    Camera,
    Light,
    Lights,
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
