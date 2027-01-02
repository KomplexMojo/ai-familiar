"""Sample sentences for the speech worker, and how well they come back.

With the models downloaded, `python tests/speech_samples.py` starts a worker and
measures its memory, speed and accuracy on this computer.
"""

import os
import re
import resource
import secrets
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from threading import Thread

from familiar import worker
from familiar.interfaces import LISTEN_PIECE_BYTES, LISTEN_RATE, SPEAK_RATE
from familiar.protocol import Computer, RemoteSpeechToText, RemoteTextToSpeech

SAMPLES = [
    "What is this thing in my hand?",
    "How do I get candle wax out of a wool blanket?",
    "Set a timer for twelve minutes, please.",
    "What is the difference between a raven and a crow?",
    "Can you explain how a heat pump works in one sentence?",
    "Should I take an umbrella to the market tomorrow?",
]
SAME = {"12": "twelve"}


def words(text: str) -> list[str]:
    return [SAME.get(word, word) for word in re.findall(r"[a-z0-9']+", text.lower())]


def mistakes(said: str, heard: str) -> int:
    """Count the words that were missed, added or changed."""
    wanted, got = words(said), words(heard)
    row = list(range(len(got) + 1))
    for i, want in enumerate(wanted, 1):
        corner, row[0] = row[0], i
        for j, have in enumerate(got, 1):
            change = corner + (want != have)
            corner, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, change)
    return row[-1]


def as_microphone(sound: bytes) -> list[bytes]:
    """Turn speaker sound into microphone pieces."""
    import numpy

    samples = numpy.frombuffer(sound, "<i2")
    step = SPEAK_RATE / LISTEN_RATE
    places = numpy.arange(int(len(samples) / step)) * step
    slower = numpy.interp(places, numpy.arange(len(samples)), samples)
    data = slower.astype("<i2").tobytes()
    return [
        data[start : start + LISTEN_PIECE_BYTES].ljust(LISTEN_PIECE_BYTES, b"\0")
        for start in range(0, len(data), LISTEN_PIECE_BYTES)
    ]


@contextmanager
def real_worker() -> Iterator[Computer]:
    """A worker with the real engines, on this machine's own loopback."""
    token = secrets.token_urlsafe(32)
    threads = os.environ.get("SPEECH_WORKER_THREADS", "")
    settings = worker.settings_from(
        {"SPEECH_WORKER_TOKEN": token, "SPEECH_WORKER_THREADS": threads}, port=0
    )
    with worker.build(settings, worker.models_folder(os.environ)) as server:
        Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
        try:
            yield Computer(f"http://127.0.0.1:{server.server_port}", token)
        finally:
            server.shutdown()


def megabytes() -> int:
    """The most memory this process has used so far."""
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak // (1024 * 1024 if sys.platform == "darwin" else 1024)


def main() -> None:
    print(f"Before the engines load: {megabytes()} MB")
    with real_worker() as computer:
        print(f"Engines loaded: {megabytes()} MB")
        wrong = total = 0
        spoken = speaking = first = listening = 0.0
        for said in SAMPLES:
            start = time.monotonic()
            pieces = []
            for piece in RemoteTextToSpeech(computer).speak(said):
                if not pieces:
                    first += time.monotonic() - start
                pieces.append(piece)
            speaking += time.monotonic() - start
            sound = b"".join(pieces)
            spoken += len(sound) / 2 / SPEAK_RATE
            start = time.monotonic()
            heard = RemoteSpeechToText(computer).transcribe(as_microphone(sound))
            listening += time.monotonic() - start
            wrong += mistakes(said, heard)
            total += len(words(said))
            print(f"  {said}\n    -> {heard}")
        print(f"Peak: {megabytes()} MB")
        print(f"Words wrong: {wrong} of {total}")
        print(f"Wait for a sentence to start: {first / len(SAMPLES):.1f} s")
        print(f"Work for 1 s of speech: {speaking / spoken:.2f} s to say it, ", end="")
        print(f"{listening / spoken:.2f} s to understand it")


if __name__ == "__main__":
    main()
