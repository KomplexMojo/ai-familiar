"""The real microphone and speaker. See docs/raven.md.

They run `arecord` and `aplay`, the sound programs that come with Raspberry Pi OS. So
a device that is unplugged, stuck or broken can only break a program, which is then
started again. A device is named as in `arecord -L`, such as `plughw:CARD=Microphone`.
"""

import logging
import select
import subprocess
from array import array
from collections.abc import Callable
from threading import Lock, Thread
from time import monotonic

from familiar.interfaces import (
    LISTEN_PIECE_BYTES,
    LISTEN_RATE,
    MAX_VOLUME,
    PIECE_MS,
    SPEAK_PIECE_BYTES,
    SPEAK_RATE,
    Microphone,
    Speaker,
    Unavailable,
)

STUCK_S = 3.0  # A working device never takes this long over one piece.
RETRY_S = 1.0  # Starting a program often would keep a Pi busy.
GONE_S = 1.0  # How long a program gets to disappear once it is killed

log = logging.getLogger(__name__)


def _command(program: str, device: str, rate: int, *more: str) -> list[str]:
    sound = ["-q", "-t", "raw", "-f", "S16_LE", "-c", "1", "-r", str(rate)]
    # Half a second of buffer, so a busy Pi leaves no gaps.
    return [program, "-D", device, *sound, "-B", "500000", *more]


class _Program:
    """A running `arecord` or `aplay`, and the last thing it complained about."""

    def __init__(self, command: list[str]) -> None:
        self._name = command[0]
        try:
            self._process = subprocess.Popen(
                command,
                bufsize=0,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,  # Ctrl+C is for the raven to handle.
            )
        except OSError as error:
            raise Unavailable(f"{self._name} can't be started") from error
        self.input = self._process.stdin
        self.output = self._process.stdout
        self._complaint = "it stopped"
        self._listener = Thread(target=self._listen, daemon=True)
        self._listener.start()

    def _listen(self) -> None:
        for line in self._process.stderr:
            self._complaint = line.decode(errors="replace").strip()
            if self._complaint.startswith("overrun"):
                log.warning("Some sound was missed: the raven was too busy.")

    def finish(self, seconds: float) -> None:
        """Wait until it ends by itself. Raises Unavailable if it failed."""
        try:
            failed = self._process.wait(seconds)
        except subprocess.TimeoutExpired:
            raise Unavailable(f"{self._name} is stuck") from None
        if failed:
            raise self.failure()

    def failure(self) -> Unavailable:
        self._listener.join(GONE_S)
        return Unavailable(f"{self._name}: {self._complaint}")

    def kill(self) -> None:
        self._process.kill()
        try:
            self._process.wait(GONE_S)
        except subprocess.TimeoutExpired:
            log.warning("%s can't be stopped", self._name)


class _Health:
    """Logs when a device breaks and when it works again, not every try between."""

    def __init__(self, device: str) -> None:
        self._device = device
        self._broken = False

    def failed(self, error: Unavailable) -> None:
        if not self._broken:
            self._broken = True
            log.warning("The %s does not work. %s", self._device, error)

    def worked(self) -> None:
        if self._broken:
            self._broken = False
            log.warning("The %s works again.", self._device)


class AlsaMicrophone(Microphone):
    """Starts to listen at the first `read`, and again after a failure.

    `is_muted` tells whether the physical switch is off. None is wired up yet.
    """

    def __init__(
        self, device: str = "default", is_muted: Callable[[], bool] = lambda: False
    ) -> None:
        # Small portions, so a piece arrives soon after it was heard.
        self._command = _command("arecord", device, LISTEN_RATE, "-F", "40000")
        self._is_muted = is_muted
        self._program: _Program | None = None
        self._retry_at = 0.0
        self._health = _Health("microphone")

    @property
    def muted(self) -> bool:
        return self._is_muted()

    def read(self) -> bytes:
        # Asked before and after, so nothing heard while muted gets through.
        muted = self.muted
        if monotonic() < self._retry_at:
            raise Unavailable("the microphone does not work")
        try:
            if not self._program:
                self._program = _Program(self._command)
            piece = self._next_piece(self._program)
        except Unavailable as error:
            self.close()
            self._retry_at = monotonic() + RETRY_S
            self._health.failed(error)
            raise
        self._health.worked()
        return bytes(LISTEN_PIECE_BYTES) if muted or self.muted else piece

    @staticmethod
    def _next_piece(program: _Program) -> bytes:
        piece = b""
        end = monotonic() + STUCK_S
        while (missing := LISTEN_PIECE_BYTES - len(piece)) > 0:
            left = max(0.0, end - monotonic())
            if not select.select([program.output], [], [], left)[0]:
                raise Unavailable("the microphone is stuck")
            part = program.output.read(missing)
            if not part:
                raise program.failure()
            piece += part
        return piece

    def close(self) -> None:
        """Let go of the microphone. The next `read` starts it again."""
        if self._program:
            self._program.kill()
            self._program = None


class AlsaSpeaker(Speaker):
    """Runs `aplay` from the first `play` until `wait` or `stop`.

    The volume is set in the sound itself, because each sound card has other controls.
    A change counts for what is queued after it.
    """

    def __init__(self, device: str = "default", volume: int = 7) -> None:
        # Starts at 60 ms of sound. By default it would wait for a full buffer, and
        # a short sound such as the hum would not be heard until more came.
        self._command = _command(
            "aplay", device, SPEAK_RATE, "-F", "20000", "-R", "60000"
        )
        self.set_volume(volume)
        self._using = Lock()  # Held by `play` and `wait`, but never by `stop`
        self._changing = Lock()  # Held while a program is started or killed
        self._program: _Program | None = None
        self._ends_at = 0.0  # When everything queued should have been played
        self._health = _Health("speaker")

    @property
    def volume(self) -> int:
        return self._volume

    def set_volume(self, level: int) -> None:
        if not 0 <= level <= MAX_VOLUME:
            raise ValueError(f"the volume goes from 0 to {MAX_VOLUME}")
        self._volume = level

    def _at_volume(self, piece: bytes) -> bytes:
        if self._volume == MAX_VOLUME:
            return piece
        # Squared, because ears hear loudness in ratios.
        factor = (self._volume / MAX_VOLUME) ** 2
        samples = array("h", piece)
        return array("h", [round(it * factor) for it in samples]).tobytes()

    def play(self, piece: bytes) -> None:
        if len(piece) != SPEAK_PIECE_BYTES:
            raise ValueError(f"a piece must be {SPEAK_PIECE_BYTES} bytes")
        piece = self._at_volume(piece)
        with self._using:
            with self._changing:
                try:
                    if not self._program:
                        self._program = _Program(self._command)
                        self._ends_at = 0.0
                except Unavailable as error:
                    self._health.failed(error)
                    raise
                program = self._program
            try:
                # There is room once a whole piece fits, so the write can't block.
                if not select.select([], [program.input], [], STUCK_S)[1]:
                    raise Unavailable("the speaker is stuck")
                program.input.write(piece)
            except BrokenPipeError:
                self._failed(program, program.failure())
            except Unavailable as error:
                self._failed(program, error)
            else:
                now = monotonic()
                self._ends_at = max(self._ends_at, now) + PIECE_MS / 1000

    def wait(self) -> None:
        with self._using:
            if not (program := self._program):
                return
            program.input.close()  # It plays what it has, then ends.
            try:
                program.finish(max(0.0, self._ends_at - monotonic()) + STUCK_S)
            except Unavailable as error:
                self._failed(program, error)
            else:
                self._drop(program)
                self._health.worked()

    def stop(self) -> None:
        with self._changing:
            if self._program:
                self._program.kill()
                self._program = None

    def _drop(self, program: _Program) -> bool:
        """Kill a program if it is still the one in use, and say if it was."""
        with self._changing:
            if self._program is not program:
                return False
            program.kill()
            self._program = None
            return True

    def _failed(self, program: _Program, error: Unavailable) -> None:
        # If `stop` ended the program, nothing is wrong.
        if self._drop(program):
            self._health.failed(error)
            raise error
