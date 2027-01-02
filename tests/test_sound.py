"""The real drivers with pretend programs. Only the Pi can test real sound."""

import time
from array import array
from threading import Thread

import pytest
from fake_alsa import FakeAlsa

from familiar import sim, sound
from familiar.interfaces import LISTEN_PIECE_BYTES, SPEAK_PIECE_BYTES, Unavailable
from familiar.lines import Line
from familiar.loop import ConversationLoop, State
from familiar.sound import AlsaMicrophone, AlsaSpeaker

LOUD = array("h", [1000, -1000] * (SPEAK_PIECE_BYTES // 4)).tobytes()
SECONDS = 20  # Far more than anything here needs


@pytest.fixture(autouse=True)
def quick_retries(monkeypatch):
    monkeypatch.setattr(sound, "RETRY_S", 0.05)


@pytest.fixture
def alsa():
    with FakeAlsa() as fake:
        yield fake


@pytest.fixture
def microphone(alsa):
    made = AlsaMicrophone("plughw:CARD=Mic")
    yield made
    made.close()


@pytest.fixture
def speaker(alsa):
    made = AlsaSpeaker("plughw:CARD=Speaker", volume=10)
    yield made
    made.stop()


def eventually(check):
    end = time.monotonic() + SECONDS
    while not check():
        assert time.monotonic() < end
        time.sleep(0.01)


def test_the_microphone_loses_nothing_between_pieces(alsa, microphone):
    heard = array("h", b"".join(microphone.read() for _ in range(5)))
    assert list(heard) == list(range(1, len(heard) + 1))
    [call] = alsa.calls
    assert call.startswith("-D plughw:CARD=Mic ")
    assert "-f S16_LE -c 1 -r 16000" in call


def test_muting_silences_sound_that_was_already_on_its_way(alsa):
    answers = iter([False, True])  # Switched off while the piece was recorded
    microphone = AlsaMicrophone(is_muted=lambda: next(answers))
    assert microphone.read() == bytes(LISTEN_PIECE_BYTES)
    microphone.close()


def test_an_unplugged_microphone_comes_back(alsa, microphone, caplog):
    microphone.read()
    alsa.unplug()
    with pytest.raises(Unavailable):
        for _ in range(100):
            microphone.read()
    for _ in range(3):
        time.sleep(0.06)
        with pytest.raises(Unavailable):
            microphone.read()
    alsa.plug_in()
    time.sleep(0.06)
    assert len(microphone.read()) == LISTEN_PIECE_BYTES
    assert [record.message for record in caplog.records] == [
        "The microphone does not work. arecord: audio open error: No such device",
        "The microphone works again.",
    ]


def test_a_missing_microphone_is_not_tried_all_the_time(alsa, microphone, monkeypatch):
    monkeypatch.setattr(sound, "RETRY_S", 60)
    alsa.unplug()
    for _ in range(20):
        with pytest.raises(Unavailable):
            microphone.read()
    assert len(alsa.calls) == 1


def test_a_stuck_microphone_is_given_up(alsa, microphone, monkeypatch):
    monkeypatch.setattr(sound, "STUCK_S", 0.2)
    alsa.stick()
    with pytest.raises(Unavailable, match="stuck"):
        microphone.read()


@pytest.mark.parametrize(
    "use", [lambda: AlsaMicrophone().read(), lambda: AlsaSpeaker().play(LOUD)]
)
def test_without_the_programs_it_is_unavailable(monkeypatch, tmp_path, use):
    monkeypatch.setenv("PATH", str(tmp_path))
    with pytest.raises(Unavailable, match="can't be started"):
        use()


def test_the_speaker_plays_everything_before_wait_ends(alsa, speaker):
    for _ in range(4):
        speaker.play(LOUD)
    speaker.wait()
    assert alsa.played == LOUD * 4
    speaker.play(LOUD)
    speaker.wait()
    assert alsa.played == LOUD * 5
    assert "-D plughw:CARD=Speaker " in alsa.calls[0]
    assert "-f S16_LE -c 1 -r 24000" in alsa.calls[0]


def test_the_volume_changes_the_sound(alsa, speaker):
    for level in (10, 5, 0):
        speaker.set_volume(level)
        speaker.play(LOUD)
    speaker.wait()
    samples = array("h", alsa.played)
    size = len(LOUD) // 2
    assert [max(samples[at : at + size]) for at in (0, size, 2 * size)] == [
        1000,
        250,
        0,
    ]


def test_stop_ends_a_wait_at_once(alsa, speaker):
    for _ in range(12):
        speaker.play(LOUD)
    eventually(lambda: alsa.played)
    waiting = Thread(target=speaker.wait)
    waiting.start()
    speaker.stop()
    played = alsa.played
    waiting.join(0.5)
    assert not waiting.is_alive()
    assert alsa.played == played != LOUD * 12


def test_stop_frees_a_play_that_waits_for_room(alsa, speaker):
    def fill():
        for _ in range(40):  # More than the queue holds
            speaker.play(LOUD)
            if stopped:
                return

    stopped = []
    alsa.stick()
    filling = Thread(target=fill)
    filling.start()
    time.sleep(0.5)
    assert filling.is_alive()
    stopped.append(True)
    speaker.stop()
    filling.join(1)
    assert not filling.is_alive()


def test_an_unplugged_speaker_comes_back(alsa, speaker, caplog):
    speaker.play(LOUD)
    eventually(lambda: alsa.played)
    alsa.unplug()
    for _ in range(2):
        with pytest.raises(Unavailable):
            speaker.play(LOUD)
            speaker.wait()
    alsa.plug_in()
    speaker.play(LOUD)
    speaker.wait()
    assert [record.message for record in caplog.records] == [
        "The speaker does not work. aplay: audio open error: No such device",
        "The speaker works again.",
    ]


def test_a_stuck_speaker_is_given_up(alsa, speaker, monkeypatch):
    monkeypatch.setattr(sound, "STUCK_S", 0.2)
    alsa.stick()
    speaker.play(LOUD)
    with pytest.raises(Unavailable, match="stuck"):
        speaker.wait()


def loop_with(**replacements):
    parts = {
        "microphone": sim.SimMicrophone(),
        "detector": sim.SimSpeechDetector(),
        "speaker": sim.SimSpeaker(),
        "speech_to_text": sim.SimSpeechToText(),
        "language_model": sim.SimLanguageModel(),
        "text_to_speech": sim.SimTextToSpeech(),
    }
    return ConversationLoop(**parts | replacements, recordings=sim.recordings())


def step_until(loop, check):
    end = time.monotonic() + SECONDS
    while not check():
        assert time.monotonic() < end
        loop.step()
        time.sleep(0.001)


def test_the_raven_says_it_when_the_microphone_is_unplugged(alsa, microphone):
    speaker = sim.SimSpeaker()
    loop = loop_with(microphone=microphone, speaker=speaker)
    loop.step()
    alsa.unplug()
    step_until(loop, lambda: speaker.played)
    assert sim.text_in(speaker.played) == Line.CANNOT_HEAR.value
    step_until(loop, lambda: loop.state is State.IDLE)
    alsa.plug_in()
    time.sleep(0.06)
    loop.step()
    assert len(microphone.read()) == LISTEN_PIECE_BYTES


def test_the_raven_goes_on_when_the_speaker_is_unplugged(alsa, speaker, caplog):
    microphone = sim.SimMicrophone()
    loop = loop_with(microphone=microphone, speaker=speaker)
    alsa.unplug()
    microphone.say("raven what are you")
    step_until(loop, lambda: loop.state is State.SPEAKING)
    step_until(loop, lambda: loop.state is State.IDLE)
    assert "The speaker does not work" in caplog.text
    alsa.plug_in()
    microphone.say("raven what are you")
    step_until(loop, lambda: loop.state is State.SPEAKING)
    step_until(loop, lambda: loop.state is State.IDLE)
    assert alsa.played
