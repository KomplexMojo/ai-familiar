"""Pretend `arecord` and `aplay`, for devices that can be unplugged or get stuck.

Use it in a `with` block. Inside, they are found before the real programs. The pretend
microphone hears the numbers 1, 2, 3 and so on, one for each sample. What the pretend
speaker played is in `played`. Both work in real time.
"""

import os
import sys
import tempfile
from pathlib import Path

import pytest

PROGRAM = """#!{python} -IS
import os, sys, time
from pathlib import Path

folder = Path({folder!r})
recording = sys.argv[0].endswith("arecord")
with (folder / "calls").open("a") as calls:
    print(*sys.argv[1:], file=calls)

def work_or_fail():
    if (folder / "unplugged").exists():
        sys.exit("audio open error: No such device")
    while (folder / "stuck").exists():
        time.sleep(0.01)

work_or_fail()
if recording:
    count = 0
    while True:
        work_or_fail()
        # Uneven portions of 20 to 40 ms, as no real device keeps to our pieces.
        size = 320 + count % 7 * 50
        time.sleep(size / 16000)
        numbers = (n % 30000 + 1 for n in range(count, count + size))
        os.write(1, b"".join(n.to_bytes(2, "little") for n in numbers))
        count += size
else:
    with (folder / "played").open("ab", buffering=0) as played:
        while data := os.read(0, 960):
            work_or_fail()
            played.write(data)
            time.sleep(len(data) / 48000)
"""


class FakeAlsa:
    def __enter__(self) -> "FakeAlsa":
        self._scratch = tempfile.TemporaryDirectory()
        self._folder = Path(self._scratch.name)
        for name in ("arecord", "aplay"):
            program = self._folder / name
            text = PROGRAM.format(python=sys.executable, folder=str(self._folder))
            program.write_text(text)
            program.chmod(0o755)
        self._patch = pytest.MonkeyPatch()
        self._patch.setenv("PATH", str(self._folder), prepend=os.pathsep)
        return self

    def __exit__(self, *_: object) -> None:
        self._patch.undo()
        self._scratch.cleanup()

    def _set(self, name: str, on: bool) -> None:
        if on:
            (self._folder / name).touch()
        else:
            (self._folder / name).unlink(missing_ok=True)

    def unplug(self) -> None:
        self._set("unplugged", True)

    def plug_in(self) -> None:
        self._set("unplugged", False)

    def stick(self) -> None:
        self._set("stuck", True)

    @property
    def calls(self) -> list[str]:
        file = self._folder / "calls"
        return file.read_text().splitlines() if file.exists() else []

    @property
    def played(self) -> bytes:
        file = self._folder / "played"
        return file.read_bytes() if file.exists() else b""
