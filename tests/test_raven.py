import subprocess
import sys
import time
from io import BytesIO

import pytest
from fake_ai import KEY, FakeAI
from fake_alsa import FakeAlsa

from familiar import raven, sim
from familiar.interfaces import SPEAK_PIECE_BYTES, Unavailable
from familiar.lines import Line, NoAnswer
from familiar.protocol import cut
from familiar.raven import SettingsError, parts_from, record_lines, run


def start(text, **settings):
    return subprocess.run(
        [sys.executable, "-m", "familiar"],
        input=text,
        env=settings,
        capture_output=True,
        text=True,
        timeout=40,
    )


def said(result):
    return [line for line in result.stdout.splitlines() if line.startswith("Raven: ")]


def test_it_starts_with_no_settings_at_all():
    result = start("what are you\n\nhow are you\n")
    assert said(result) == [
        "Raven: You said: what are you",
        "Raven: You said: how are you",
    ]
    assert result.returncode == 0
    assert result.stdout.count(": simulated") == 6


def test_a_typed_question_goes_through_the_router():
    with FakeAI() as server:
        settings = {
            "SERVER_AI_URL": server.url,
            "SERVER_AI_TOKEN": KEY,
            "SERVER_SMALL_MODEL": "small:3b",
        }
        result = start("what are you\n", **settings)
    assert "language model: real" in result.stdout
    assert said(result) == ["Raven: Nevermore."]


@pytest.mark.parametrize(
    ("status", "line"), [(None, Line.ALL_DOWN), (500, Line.CANNOT_THINK)]
)
def test_a_failed_router_answer_is_spoken_with_its_own_line(status, line, capsys):
    with FakeAI() as server:
        settings = {
            "SERVER_AI_URL": server.url if status else "http://127.0.0.1:1",
            "SERVER_AI_TOKEN": KEY,
            "SERVER_SMALL_MODEL": "small:3b",
        }
        parts = parts_from(settings, ["what are you"])
        # The check must pass, so only the answer fails.
        for route in parts.language_model._quick:
            if status:
                route.model.check = lambda: None
        server.status = status or 200
        run(parts)
    assert capsys.readouterr().out == f"Raven: {line.value}\n"


@pytest.mark.parametrize("line", [Line.PRIVATE, Line.CANT_TELL, Line.ALL_DOWN])
def test_the_line_of_the_router_is_the_one_spoken(line, capsys):
    def fail():
        raise NoAnswer(line)

    parts = parts_from({}, ["what are you"])
    parts.language_model._work = fail
    run(parts)
    assert capsys.readouterr().out == f"Raven: {line.value}\n"


def test_a_real_speaker_without_a_speech_computer_beeps():
    with FakeAlsa() as alsa:
        parts = parts_from({"SPEAKER_DEVICE": "default"}, ["hello"])
        run(parts)
        assert any(alsa.played)
    assert "speaker: real" in str(parts)
    assert "text to speech: simulated" in str(parts)


def test_the_real_voice_reaches_the_real_speaker():
    with FakeAlsa() as alsa, sim.SimComputer() as computer:
        settings = {
            "SPEAKER_DEVICE": "default",
            "SPEAKER_VOLUME": "10",
            "SPEECH_URL": computer.url,
            "SPEECH_TOKEN": computer.token,
        }
        parts = parts_from(settings, ["hello"])
        run(parts)
        size = SPEAK_PIECE_BYTES
        pieces = [
            alsa.played[at : at + size] for at in range(0, len(alsa.played), size)
        ]
    assert sim.text_in(pieces) == "You said: hello"


def test_a_real_microphone_gets_the_real_detector():
    settings = {"MICROPHONE_DEVICE": "default"}
    parts = parts_from(settings, [])
    assert "microphone: real\n  detector: real" in str(parts)
    assert parts.speech_to_text.transcribe([b"sound"])


def test_recordings_wait_for_the_speech_computer():
    class Asleep(sim.SimTextToSpeech):
        tries = 0

        def speak(self, text):
            self.tries += 1
            if self.tries in (1, 4):  # Asleep at first, and lost again halfway
                raise Unavailable("asleep")
            yield from super().speak(text)

    recordings = {line: [raven.BEEP] for line in Line}
    record_lines(Asleep(), recordings, every=0)
    assert recordings == sim.recordings()


def test_stop_can_be_typed_at_any_time():
    def typed():
        yield "what are you"
        time.sleep(1.2)
        yield "stop"
        yield "hello"

    parts = parts_from({}, typed())
    parts.language_model.answer = lambda messages, **_: (
        time.sleep(1.5) or messages[-1].text if "what" in messages[-1].text else "Hi."
    )
    spoken = []
    parts.speaker.wait = lambda: spoken.extend(parts.speaker.queue)
    parts.speaker.stop = parts.speaker.queue.clear
    run(parts)
    assert sim.text_in(spoken) == "Hi."


@pytest.mark.parametrize(
    ("settings", "named"),
    [
        ({"SPEECH_URL": "http://127.0.0.1:1"}, "SPEECH_TOKEN"),
        ({"SPEECH_URL": "nowhere", "SPEECH_TOKEN": "secret"}, "SPEECH_URL"),
        ({"SPEAKER_VOLUME": "11"}, "SPEAKER_VOLUME"),
        (
            {"OPENROUTER_API_KEY": "secret", "OPENROUTER_SMALL_MODEL": "maker/paid"},
            "not a free",
        ),
    ],
)
def test_a_wrong_setting_stops_the_start_and_is_named(settings, named):
    with pytest.raises(SettingsError, match=named) as caught:
        parts_from(settings, [])
    assert "secret" not in str(caught.value)


def test_a_microphone_without_the_detector_is_explained(monkeypatch):
    def missing():
        raise Unavailable("the speech detector can't start")

    monkeypatch.setattr(raven, "LocalSpeechDetector", missing)
    with pytest.raises(SettingsError, match="hearing"):
        parts_from({"MICROPHONE_DEVICE": "default"}, [])
