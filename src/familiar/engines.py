"""The speech engines. They run on a home computer, never in the raven.

They need the `worker` extra (`pip install "ai-familiar[worker]"`) and the models
that `python -m familiar.worker download` fetches. Once loaded, they use no network.
"""

import re
from collections.abc import Iterable, Iterator
from itertools import chain
from pathlib import Path
from threading import Lock

from familiar.interfaces import (
    LISTEN_RATE,
    SPEAK_PIECE_BYTES,
    SPEAK_RATE,
    SpeechToText,
    TextToSpeech,
)

VOICE = 10  # Counted from 0 in voices.bin. Voice K (issue #15) is built on it.
MAX_SENTENCE = 120  # Characters. About 8 seconds of speech.

# Half a second of silence. Without it, Moonshine often gets the last word wrong.
ENDING = bytes(LISTEN_RATE)


def sentences(text: str) -> Iterator[str]:
    """Cut text into parts that are quick to turn into speech.

    A part is a sentence. One over MAX_SENTENCE characters is cut further, after a
    comma or the like if it has one, or else between words.
    """
    # These dots end no sentence, and the words sound the same without them.
    text = re.sub(r"\b(Mr|Mrs|Ms|Dr|St)\.", r"\1", text)
    for sentence in re.split(r"(?<=[.!?\u2026])[\"'\u201d\u2019)]*\s+|\n+", text):
        rest = sentence.strip()
        while len(rest) > MAX_SENTENCE:
            start = rest[:MAX_SENTENCE]
            marks = [mark.end() for mark in re.finditer(r"[,;:\u2014](?=\s)", start)]
            end = marks[-1] if marks else start.rfind(" ")
            if end <= 0:
                end = MAX_SENTENCE
            yield rest[:end]
            rest = rest[end:].strip()
        if re.search(r"\w", rest):
            yield rest


class MoonshineSpeechToText(SpeechToText):
    def __init__(self, folder: Path, size: str) -> None:
        from moonshine_voice import string_to_model_arch
        from moonshine_voice.transcriber import Transcriber

        self._engine = Transcriber(
            folder,
            string_to_model_arch(size),
            options={"return_audio_data": "false"},
        )
        self._lock = Lock()

    def check(self) -> None:
        """It is ready as soon as it exists."""

    def transcribe(self, pieces: Iterable[bytes]) -> str:
        import numpy

        # It works while the raven still records, so the text is ready at the end.
        # Locked piece by piece: a raven that went silent cannot block the next.
        with self._engine.create_stream() as stream:
            stream.start()
            for piece in chain(pieces, [ENDING]):
                sound = numpy.frombuffer(piece, "<i2") / 32768
                with self._lock:
                    stream.add_audio(sound.tolist(), LISTEN_RATE)
            with self._lock:
                lines = stream.stop().lines
        return " ".join(filter(None, (line.text.strip() for line in lines)))


class KokoroTextToSpeech(TextToSpeech):
    def __init__(self, folder: Path, threads: int) -> None:
        import sherpa_onnx

        kokoro = sherpa_onnx.OfflineTtsKokoroModelConfig(
            model=str(folder / "model.int8.onnx"),
            voices=str(folder / "voices.bin"),
            tokens=str(folder / "tokens.txt"),
            data_dir=str(folder / "espeak-ng-data"),
        )
        model = sherpa_onnx.OfflineTtsModelConfig(kokoro=kokoro, num_threads=threads)
        self._engine = sherpa_onnx.OfflineTts(sherpa_onnx.OfflineTtsConfig(model=model))
        if self._engine.sample_rate != SPEAK_RATE:
            raise ValueError("this voice model has the wrong sample rate")
        self._lock = Lock()

    def check(self) -> None:
        """It is ready as soon as it exists."""

    def speak(self, text: str) -> Iterator[bytes]:
        import numpy

        for sentence in sentences(text):
            # Not held while sending, so a raven that hung up cannot block the next.
            with self._lock:
                samples = self._engine.generate(sentence, sid=VOICE).samples
            loud = numpy.clip(numpy.array(samples) * 32767, -32768, 32767)
            sound = loud.astype("<i2").tobytes()
            for start in range(0, len(sound), SPEAK_PIECE_BYTES):
                piece = sound[start : start + SPEAK_PIECE_BYTES]
                yield piece.ljust(SPEAK_PIECE_BYTES, b"\0")
