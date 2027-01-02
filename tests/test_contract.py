"""One set of tests for every version of a device or service.

To test a real driver, add it to the list of versions below. Each version is a
function that returns a `with` block holding a working device or service.
"""

import shutil
from contextlib import contextmanager, nullcontext

import pytest
from fake_ai import KEY, FakeAI
from fake_alsa import FakeAlsa

from familiar import chat, sim
from familiar.interfaces import (
    LISTEN_PIECE_BYTES,
    MAX_VOLUME,
    SPEAK_PIECE_BYTES,
    Heard,
    Light,
    Message,
)
from familiar.protocol import Computer, RemoteSpeechToText, RemoteTextToSpeech
from familiar.router import Place, Router
from familiar.sound import AlsaMicrophone, AlsaSpeaker

SILENCE = bytes(LISTEN_PIECE_BYTES)


def versions(**makers):
    @pytest.fixture(params=makers.values(), ids=makers.keys())
    def fixture(request):
        with request.param() as made:
            yield made

    return fixture


def over_protocol(remote):
    @contextmanager
    def make():
        with sim.SimComputer() as computer:
            yield remote(computer)

    return make


def sim_muted_microphone():
    microphone = sim.SimMicrophone()
    microphone.say("this must not be heard")
    microphone.muted = True
    return nullcontext(microphone)


@contextmanager
def home_model():
    with FakeAI() as server:
        yield chat.HomeModel(Computer(server.url, KEY), "small:3b")


@contextmanager
def openrouter_model():
    with FakeAI() as server, pytest.MonkeyPatch.context() as patch:
        patch.setattr(chat, "OPENROUTER_URL", server.url)
        yield chat.FreeOpenRouterModel(KEY, "maker/model:free")


def router():
    server = Place("server", small=sim.SimLanguageModel())
    return Router(server, Place("laptop"), Place("openrouter"))


@contextmanager
def alsa_microphone(**options):
    with FakeAlsa():
        made = AlsaMicrophone(**options)
        yield made
        made.close()


@contextmanager
def alsa_speaker():
    with FakeAlsa():
        made = AlsaSpeaker()
        yield made
        made.stop()


@contextmanager
def null_device(kind):
    """The real `arecord` and `aplay`, with the device that has no hardware."""
    if not shutil.which("arecord"):
        pytest.skip("alsa-utils is not installed")
    made = kind("null")
    yield made
    made.close() if kind is AlsaMicrophone else made.stop()


microphone = versions(
    sim=lambda: nullcontext(sim.SimMicrophone()),
    alsa=alsa_microphone,
    alsa_null=lambda: null_device(AlsaMicrophone),
)
muted_microphone = versions(
    sim=sim_muted_microphone,
    alsa=lambda: alsa_microphone(is_muted=lambda: True),
)
speaker = versions(
    sim=lambda: nullcontext(sim.SimSpeaker()),
    alsa=alsa_speaker,
    alsa_null=lambda: null_device(AlsaSpeaker),
)
camera = versions(sim=lambda: nullcontext(sim.SimCamera()))
lights = versions(sim=lambda: nullcontext(sim.SimLights()))
battery = versions(sim=lambda: nullcontext(sim.SimBattery()))
detector = versions(sim=lambda: nullcontext(sim.SimSpeechDetector()))
speech_to_text = versions(
    sim=lambda: nullcontext(sim.SimSpeechToText()),
    sim_over_protocol=over_protocol(RemoteSpeechToText),
)
text_to_speech = versions(
    sim=lambda: nullcontext(sim.SimTextToSpeech()),
    sim_over_protocol=over_protocol(RemoteTextToSpeech),
)
language_model = versions(
    sim=lambda: nullcontext(sim.SimLanguageModel()),
    home=home_model,
    openrouter=openrouter_model,
    router=router,
)


@pytest.fixture
def sound():
    """Turns words into microphone pieces. Real drivers will need recorded clips."""
    return sim.spoken


def heard(detector, pieces):
    return [event for piece in pieces if (event := detector.hear(piece))]


def test_microphone_gives_pieces_of_one_size(microphone):
    assert not microphone.muted
    assert [len(microphone.read()) for _ in range(3)] == [LISTEN_PIECE_BYTES] * 3


def test_muted_microphone_gives_only_silence(muted_microphone):
    assert muted_microphone.muted
    assert [muted_microphone.read() for _ in range(3)] == [SILENCE] * 3


def test_speaker_plays_and_stops(speaker):
    speaker.play(bytes(SPEAK_PIECE_BYTES))
    speaker.wait()
    speaker.play(bytes(SPEAK_PIECE_BYTES))
    speaker.stop()
    speaker.stop()
    speaker.wait()


def test_speaker_volume(speaker):
    for level in (0, MAX_VOLUME):
        speaker.set_volume(level)
        assert speaker.volume == level
    for level in (-1, MAX_VOLUME + 1):
        with pytest.raises(ValueError):
            speaker.set_volume(level)
    assert speaker.volume == MAX_VOLUME


def test_camera_returns_a_jpeg(camera):
    photo = camera.take_photo()
    assert photo.startswith(b"\xff\xd8")
    assert photo.endswith(b"\xff\xd9")


def test_lights_switch_separately(lights):
    lights.switch(Light.CAMERA, True)
    lights.switch(Light.MICROPHONE, False)
    assert lights.is_on(Light.CAMERA)
    assert not lights.is_on(Light.MICROPHONE)
    lights.switch(Light.CAMERA, False)
    assert not lights.is_on(Light.CAMERA)


def test_battery_reading_makes_sense(battery):
    reading = battery.read()
    assert 0 <= reading.percent <= 100
    assert isinstance(reading.charging, bool)


def test_detector_finds_the_wake_word_and_stop(detector, sound):
    assert heard(detector, sound("raven")) == [Heard.WAKE]
    assert heard(detector, sound("stop")) == [Heard.STOP]


def test_detector_finds_the_end_of_speech_once(detector, sound):
    assert heard(detector, sound("what is this") + [SILENCE] * 7) == []
    assert heard(detector, [SILENCE] * 30) == [Heard.END_OF_SPEECH]


def test_detector_ignores_silence_even_after_the_wake_word(detector, sound):
    assert heard(detector, [SILENCE] * 30) == []
    assert heard(detector, sound("raven") + [SILENCE] * 30) == [Heard.WAKE]


@pytest.mark.parametrize(
    ("question", "event"),
    [("what is a raven", Heard.WAKE), ("where is the bus stop", Heard.STOP)],
)
def test_detector_finds_the_end_of_speech_after_any_last_word(
    detector, sound, question, event
):
    pieces = sound(question) + [SILENCE] * 30
    assert heard(detector, pieces) == [event, Heard.END_OF_SPEECH]


def test_detector_reset_forgets_speech(detector, sound):
    heard(detector, sound("what is this"))
    detector.reset()
    assert heard(detector, [SILENCE] * 30) == []


def test_speech_to_text(speech_to_text, sound):
    speech_to_text.check()
    assert "what is this" in speech_to_text.transcribe(iter(sound("what is this")))


def test_speech_to_text_hears_nothing_in_silence(speech_to_text):
    assert speech_to_text.transcribe([SILENCE] * 10) == ""


def test_text_to_speech_gives_pieces_of_one_size(text_to_speech):
    text_to_speech.check()
    pieces = list(text_to_speech.speak("Nevermore, said the raven."))
    assert pieces
    assert {len(piece) for piece in pieces} == {SPEAK_PIECE_BYTES}


def test_language_model_answers(language_model):
    language_model.check()
    question = [Message("system", "Be brief."), Message("user", "What is a raven?")]
    assert language_model.answer(question, timeout=30)
