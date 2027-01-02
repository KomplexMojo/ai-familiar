"""The speech detector that runs in the raven. See docs/hearing.md.

It needs no network. Three small ready-made models listen side by side: one for
the wake phrase, one for "stop" and one for any voice at all.

Run `arecord -q -t raw -f S16_LE -r 16000 -c 1 | python -m familiar.hearing` to try
it with a real microphone. It prints what it hears and keeps no sound.
"""

import math
import sys
from array import array
from collections import deque
from pathlib import Path

from familiar.interfaces import (
    LISTEN_PIECE_BYTES,
    LISTEN_RATE,
    Heard,
    SpeechDetector,
    Unavailable,
)

# The stock phrases that come with pymicro-wakeword
WAKE_PHRASES = ("hey_jarvis", "okay_nabu", "hey_mycroft", "alexa")
MODELS = Path(__file__).parent / "models"

END_OF_SPEECH_S = 0.7

# The longest time a phrase takes to say. Anything longer had other words in it.
WAKE_S = 1.3
STOP_S = 1.1
PHRASE_TAIL_S = 0.3  # How much of a phrase can follow after it was recognised
VOICE_LAG_S = 0.5  # How late the voice model notices that a voice has stopped

BLOCK = LISTEN_RATE // 50  # 20 ms
BLOCK_S = BLOCK / LISTEN_RATE
LEVELS_KEPT = round(3 / BLOCK_S)
PAUSE_S = 0.5  # A longer silence than this starts a new stretch of sound.


class LocalSpeechDetector(SpeechDetector):
    def __init__(self, wake_phrase: str = "hey_jarvis") -> None:
        if wake_phrase not in WAKE_PHRASES:
            raise ValueError(f"the wake phrase must be one of {WAKE_PHRASES}")
        try:
            from pymicro_wakeword import MicroWakeWord, MicroWakeWordFeatures, Model

            self._features = MicroWakeWordFeatures()
            self._wake = MicroWakeWord.from_builtin(Model(wake_phrase))
            self._stop = MicroWakeWord.from_config(MODELS / "stop.json")
            self._voice = MicroWakeWord.from_config(MODELS / "vad.json")
        except (ImportError, OSError, RuntimeError) as error:
            raise Unavailable("the speech detector can't start") from error
        self._ready = {self._wake: True, self._stop: True}
        self._now = 0.0  # Seconds of sound heard so far
        self._levels: deque[float] = deque(maxlen=LEVELS_KEPT)
        self._loud_since = self._loud_until = -math.inf
        self.reset()

    def reset(self) -> None:
        self._speaking = False
        self._voice_until = self._now
        # The end of a phrase that was just recognised is not the next question.
        self._ignore_until = self._now + PHRASE_TAIL_S

    def hear(self, piece: bytes) -> Heard | None:
        if len(piece) != LISTEN_PIECE_BYTES:
            raise ValueError(f"a piece must be {LISTEN_PIECE_BYTES} bytes")
        self._measure(piece)
        features = list(self._features.process_streaming(piece))
        # Every model must hear every piece, whatever the others found.
        wake = self._found(self._wake, features)
        stop = self._found(self._stop, features)
        voice = self._chance(self._voice, features) > self._voice.probability_cutoff
        if voice:
            self._voice_until = self._now
            after = self._now > self._ignore_until + VOICE_LAG_S
            if after and self._loud_until > self._ignore_until:
                self._speaking = True
        if wake or stop:
            self._leave_out_phrase(WAKE_S if wake else STOP_S)
            return Heard.WAKE if wake else Heard.STOP
        if self._speaking and not voice and self._is_quiet():
            self.reset()
            return Heard.END_OF_SPEECH
        return None

    def _measure(self, piece: bytes) -> None:
        """Note when there was sound that stands out from the background."""
        samples = array("h", piece)
        for start in range(0, len(samples), BLOCK):
            block = samples[start : start + BLOCK]
            power = sum(sample * sample for sample in block) / BLOCK
            level = 10 * math.log10(power + 1)
            self._levels.append(level)
            self._now += BLOCK_S
            if level > (min(self._levels) + max(self._levels)) / 2:
                if self._now - self._loud_until > PAUSE_S:
                    self._loud_since = self._now
                self._loud_until = self._now

    def _is_quiet(self) -> bool:
        # The voice model is late to notice silence, so the level gives the time. In
        # steady noise the level may never drop. Then the voice model decides alone.
        last = min(self._loud_until, self._voice_until)
        return self._now - last >= END_OF_SPEECH_S - BLOCK_S / 2

    def _leave_out_phrase(self, longest: float) -> None:
        if self._now - self._loud_since <= longest:
            self.reset()

    def _found(self, model, features: list) -> bool:
        """Whether the phrase was just completed. Each one counts only once."""
        over = self._chance(model, features) > model.probability_cutoff
        found = over and self._ready[model]
        self._ready[model] = not over
        return found

    @staticmethod
    def _chance(model, features: list) -> float:
        """Return the highest chance, from 0 to 1, that the model gave this piece."""
        return max(map(model.process_streaming_prob, features), default=0.0)


def main() -> None:
    detector = LocalSpeechDetector()
    print("Listening. Press Ctrl+C to end.", flush=True)
    while len(piece := sys.stdin.buffer.read(LISTEN_PIECE_BYTES)) == LISTEN_PIECE_BYTES:
        if heard := detector.hear(piece):
            print(heard.value, flush=True)
            if heard is not Heard.END_OF_SPEECH:
                detector.reset()


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        pass
