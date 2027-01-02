import hashlib
import io
import os
import subprocess
import sys
import tarfile
import time
from dataclasses import replace
from importlib.util import find_spec

import pytest
from speech_samples import SAMPLES, as_microphone, mistakes, real_worker, words

from familiar import worker
from familiar.engines import MAX_SENTENCE, sentences
from familiar.interfaces import LISTEN_PIECE_BYTES, SPEAK_PIECE_BYTES, Refused
from familiar.protocol import RemoteSpeechToText, RemoteTextToSpeech

TOKEN = "t" * worker.MIN_TOKEN

# CI sets this where the real engines must run, so they can't be skipped unseen.
REAL = os.environ.get("TEST_REAL_SPEECH") == "1"
needs_engines = pytest.mark.skipif(
    not REAL, reason="set TEST_REAL_SPEECH=1 once the models are downloaded"
)


# Sentences


def test_text_is_cut_into_sentences():
    text = 'Yes. It costs 3.50 today! "Really?" Ask Dr. Crow\nor me\u2026 Bye'
    assert list(sentences(text)) == [
        "Yes.",
        "It costs 3.50 today!",
        '"Really?',
        "Ask Dr Crow",
        "or me\u2026",
        "Bye",
    ]


@pytest.mark.parametrize("text", ["", "  \n ", "... !", "\u2014"])
def test_text_without_words_gives_nothing(text):
    assert list(sentences(text)) == []


@pytest.mark.parametrize("gap", [", ", " ", ""])
def test_a_long_sentence_is_cut_without_losing_anything(gap):
    text = gap.join(["nevermore"] * 60)
    parts = list(sentences(text))
    assert all(len(part) <= MAX_SENTENCE for part in parts)
    assert "".join(parts).replace(" ", "") == text.replace(" ", "")
    if gap:
        words = {word.strip(",") for part in parts for word in part.split()}
        assert words == {"nevermore"}


# Settings


def test_the_worker_is_private_to_this_computer_unless_told_otherwise():
    settings = worker.settings_from({"SPEECH_WORKER_TOKEN": TOKEN})
    assert settings.host == "127.0.0.1"
    assert TOKEN not in repr(settings)


@pytest.mark.parametrize(
    "wrong",
    [
        {"SPEECH_WORKER_TOKEN": ""},
        {"SPEECH_WORKER_TOKEN": "short"},
        {"SPEECH_WORKER_PORT": "0"},
        {"SPEECH_WORKER_PORT": "65536"},
        {"SPEECH_WORKER_PORT": "http"},
        {"SPEECH_WORKER_THREADS": "-1"},
    ],
)
def test_wrong_settings_stop_the_worker(wrong):
    with pytest.raises(worker.SettingsError, match=next(iter(wrong))):
        worker.settings_from({"SPEECH_WORKER_TOKEN": TOKEN} | wrong)


def test_the_command_says_what_is_missing(tmp_path):
    environment = os.environ | {
        "SPEECH_WORKER_TOKEN": "",
        "SPEECH_WORKER_MODELS": str(tmp_path),
    }
    result = subprocess.run(
        [sys.executable, "-m", "familiar.worker"],
        env=environment,
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 1
    assert "SPEECH_WORKER_TOKEN must have" in result.stderr


@pytest.mark.skipif(not find_spec("moonshine_voice"), reason="needs the worker extra")
def test_missing_models_stop_the_worker(tmp_path):
    settings = worker.settings_from({"SPEECH_WORKER_TOKEN": TOKEN})
    with pytest.raises(worker.SettingsError, match="download"):
        worker.build(settings, tmp_path)


# Downloads


@pytest.fixture
def archive(tmp_path):
    path = tmp_path / "voice.tar.bz2"
    with tarfile.open(path, "w:bz2") as tar:
        item = tarfile.TarInfo("voice/model")
        item.size = 5
        tar.addfile(item, io.BytesIO(b"model"))
    return path


def test_the_right_archive_is_unpacked(archive, tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    sha256 = hashlib.sha256(archive.read_bytes()).hexdigest()
    worker.fetch_archive(archive.as_uri(), sha256, models)
    assert (models / "voice" / "model").read_bytes() == b"model"
    assert [item.name for item in models.iterdir()] == ["voice"]


def test_a_changed_archive_is_not_unpacked(archive, tmp_path):
    models = tmp_path / "models"
    models.mkdir()
    with pytest.raises(ValueError, match="not the expected file"):
        worker.fetch_archive(archive.as_uri(), "0" * 64, models)
    assert list(models.iterdir()) == []


def test_mistakes_are_counted_by_word():
    assert (
        mistakes("Set a timer for twelve minutes.", "set a timer for 12 minutes") == 0
    )
    assert mistakes("a raven and a crow", "a raven or a crow now") == 2


# The real engines, over the protocol


@pytest.fixture(scope="module")
def computer():
    with real_worker() as computer:
        yield computer


@needs_engines
def test_sample_sentences_survive_the_round_trip(computer):
    wrong = 0
    for said in SAMPLES:
        pieces = list(RemoteTextToSpeech(computer).speak(said))
        assert {len(piece) for piece in pieces} == {SPEAK_PIECE_BYTES}
        sound = as_microphone(b"".join(pieces))
        wrong += mistakes(said, RemoteSpeechToText(computer).transcribe(sound))
    assert wrong <= sum(len(words(said)) for said in SAMPLES) * 0.05


@needs_engines
def test_a_stranger_gets_nothing_from_the_real_engines(computer):
    stranger = replace(computer, token="wrong")
    for use in (
        lambda: RemoteSpeechToText(stranger).check(),
        lambda: RemoteSpeechToText(stranger).transcribe([bytes(LISTEN_PIECE_BYTES)]),
        lambda: list(RemoteTextToSpeech(stranger).speak("Hello")),
    ):
        with pytest.raises(Refused):
            use()


@needs_engines
def test_silence_has_no_words(computer):
    RemoteSpeechToText(computer).check()
    silence = [bytes(LISTEN_PIECE_BYTES)] * 25
    assert RemoteSpeechToText(computer).transcribe(silence) == ""


@needs_engines
def test_speech_starts_before_all_of_it_is_made(computer):
    start = time.monotonic()
    pieces = RemoteTextToSpeech(computer).speak(" ".join(SAMPLES))
    next(pieces)
    first = time.monotonic() - start
    for _ in pieces:
        pass
    assert first < (time.monotonic() - start) / 2


@needs_engines
def test_a_new_request_works_after_the_raven_hangs_up(computer):
    speech = RemoteTextToSpeech(computer).speak(" ".join(SAMPLES))
    next(speech)
    speech.close()
    assert list(RemoteTextToSpeech(computer).speak("Hello."))
