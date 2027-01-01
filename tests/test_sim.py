import subprocess
import sys

import pytest

from familiar import sim
from familiar.interfaces import Message, Unavailable


def test_simulator_command_runs():
    result = subprocess.run(
        [sys.executable, "-m", "familiar.sim"],
        capture_output=True,
        text=True,
        check=True,
        timeout=30,
    )
    assert "Simulated speaker: You said: what are you" in result.stdout


def test_microphone_hears_what_was_said():
    microphone = sim.SimMicrophone()
    microphone.say("what is this")
    assert sim.text_in(microphone.read() for _ in range(5)) == "what is this"


def test_speaker_stop_drops_the_queue():
    speaker = sim.SimSpeaker()
    speaker.play(b"first")
    speaker.wait()
    speaker.play(b"second")
    speaker.stop()
    speaker.wait()
    assert speaker.played == [b"first"]


def test_camera_counts_photos():
    camera = sim.SimCamera()
    camera.take_photo()
    assert camera.photos_taken == 1


def test_slow_language_model_gives_up_without_waiting():
    model = sim.SimLanguageModel()
    model.delay = 60
    with pytest.raises(Unavailable):
        model.answer([Message("user", "Hello")], timeout=3)


@pytest.mark.parametrize(
    ("kind", "use"),
    [
        (sim.SimMicrophone, lambda it: it.read()),
        (sim.SimSpeaker, lambda it: it.play(b"")),
        (sim.SimCamera, lambda it: it.take_photo()),
        (sim.SimLights, lambda it: it.is_on(sim.Light.CAMERA)),
        (sim.SimBattery, lambda it: it.read()),
        (sim.SimSpeechDetector, lambda it: it.hear(b"")),
        (sim.SimSpeechToText, lambda it: it.transcribe([])),
        (sim.SimTextToSpeech, lambda it: list(it.speak("Hello"))),
        (sim.SimLanguageModel, lambda it: it.answer([], timeout=1)),
    ],
)
def test_a_broken_simulator_is_unavailable(kind, use):
    simulator = kind()
    simulator.broken = True
    with pytest.raises(Unavailable):
        use(simulator)
