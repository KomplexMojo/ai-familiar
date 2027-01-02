"""Recorded clips through the real detector. tests/clips/README.md says whose."""

import io
import socket
import sys
import wave
from pathlib import Path

import pytest
from conversation import Conversation

from familiar import hearing
from familiar.hearing import LocalSpeechDetector
from familiar.interfaces import LISTEN_PIECE_BYTES, LISTEN_RATE, PIECE_MS, Heard
from familiar.loop import State
from familiar.sim import SimSpeechToText

CLIPS = Path(__file__).parent / "clips"
SILENCE = bytes(LISTEN_PIECE_BYTES)
SECOND = [SILENCE] * (1000 // PIECE_MS)


def clip(path):
    with wave.open(str(path)) as file:
        assert file.getparams()[:3] == (1, 2, LISTEN_RATE)
        sound = file.readframes(file.getnframes())
    size = LISTEN_PIECE_BYTES
    return [sound[i : i + size].ljust(size, b"\0") for i in range(0, len(sound), size)]


def last_sound(pieces):
    """Return when the last loud sample ends, in seconds."""
    samples = memoryview(b"".join(pieces)).cast("h")
    loud = [i for i, sample in enumerate(samples) if abs(sample) > 800]
    return loud[-1] / LISTEN_RATE


def events(pieces, detector=None):
    """Return each event and the number of seconds after which it came."""
    detector = detector or LocalSpeechDetector()
    found = []
    for count, piece in enumerate(pieces, 1):
        if event := detector.hear(piece):
            found.append((event, count * PIECE_MS / 1000))
    return found


def clips_with(event, folder):
    """Return how many clips have the event, and how many clips there are."""
    paths = sorted((CLIPS / folder).glob("*.wav"))
    hits = sum(event in dict(events(SECOND + clip(path) + SECOND)) for path in paths)
    print(f"{event.value}: {hits} of {len(paths)} clips in {folder}")
    return hits, len(paths)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*_):
        raise AssertionError("the detector used the network")

    monkeypatch.setattr(socket, "socket", refuse)


def test_hits():
    assert clips_with(Heard.WAKE, "wake") == (10, 10)
    hits, count = clips_with(Heard.STOP, "stop")
    assert count == 20
    assert hits >= 19


def test_false_alarms():
    assert clips_with(Heard.WAKE, "other") == (0, 20)
    assert clips_with(Heard.WAKE, "stop") == (0, 20)
    assert clips_with(Heard.STOP, "wake") == (0, 10)
    assert clips_with(Heard.STOP, "questions") == (0, 5)
    # A single short word can pass for "stop". docs/hearing.md has the count.
    assert clips_with(Heard.STOP, "other")[0] <= 2


@pytest.mark.parametrize("name", ["time", "raven", "bus_stop", "story"])
def test_recording_ends_about_0_7_s_after_speech(name):
    pieces = SECOND + clip(CLIPS / "questions" / f"{name}.wav")
    [(event, when)] = events(pieces + SECOND * 3)
    assert event is Heard.END_OF_SPEECH
    assert 0.6 <= when - last_sound(pieces) <= 0.95


def test_a_question_in_the_same_breath_as_the_wake_phrase():
    pieces = SECOND + clip(CLIPS / "questions" / "hey_jarvis_time.wav") + SECOND * 3
    assert [event for event, _ in events(pieces)] == [Heard.WAKE, Heard.END_OF_SPEECH]


def test_a_pause_after_the_wake_phrase_is_not_the_end_of_a_question():
    for path in (CLIPS / "wake").glob("*.wav"):
        detector = LocalSpeechDetector()
        woken = False
        for piece in SECOND + clip(path) + SECOND * 4:
            event = detector.hear(piece)
            assert event is not Heard.END_OF_SPEECH, path.name
            if event is Heard.WAKE:
                woken = True
                detector.reset()
        assert woken


def test_the_conversation_loop_works_with_it():
    class SpeechToText(SimSpeechToText):
        seconds = 0

        def transcribe(self, pieces):
            self.seconds = len(pieces) * PIECE_MS / 1000
            return "what time is it"

    talk = Conversation(detector=LocalSpeechDetector(), speech_to_text=SpeechToText())
    sound = SECOND + clip(CLIPS / "questions" / "hey_jarvis_time.wav")
    talk.microphone._pieces.extend(sound)
    talk.run_until(State.LISTENING)
    talk.run_until(State.IDLE)
    assert talk.said == "You said: what time is it"
    assert 1 < talk.speech_to_text.seconds < len(sound) * PIECE_MS / 1000


def test_wrong_settings_and_pieces_are_refused():
    with pytest.raises(ValueError, match="wake phrase"):
        LocalSpeechDetector("hey_raven")
    with pytest.raises(ValueError, match="bytes"):
        LocalSpeechDetector().hear(b"\0")


def test_it_is_unavailable_without_its_library(monkeypatch):
    monkeypatch.setitem(sys.modules, "pymicro_wakeword", None)
    with pytest.raises(hearing.Unavailable):
        LocalSpeechDetector()


def test_the_bench_command_prints_what_it_hears(monkeypatch, capsys):
    sound = SECOND + clip(CLIPS / "questions" / "hey_jarvis_time.wav") + SECOND * 2
    stdin = io.TextIOWrapper(io.BytesIO(b"".join(sound)))
    monkeypatch.setattr(sys, "stdin", stdin)
    hearing.main()
    assert capsys.readouterr().out.splitlines()[1:] == ["wake", "end of speech"]
