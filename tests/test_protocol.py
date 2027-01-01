import socket
import time
from contextlib import suppress
from dataclasses import replace
from threading import Event

import pytest

from familiar import server, sim
from familiar.interfaces import (
    LISTEN_PIECE_BYTES,
    SPEAK_PIECE_BYTES,
    Refused,
    SpeechToText,
    TextToSpeech,
    Unavailable,
)
from familiar.protocol import Computer, RemoteSpeechToText, RemoteTextToSpeech
from familiar.server import MAX_SPEECH_BYTES, SpeechServer

SILENCE = bytes(LISTEN_PIECE_BYTES)


def send_raw(computer, request):
    """Send bytes as they are and return the first line of the answer."""
    port = int(computer.url.rsplit(":", 1)[1])
    with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
        connection.sendall(request)
        connection.shutdown(socket.SHUT_WR)
        return connection.makefile("rb").readline().decode().strip()


class CountingSpeechToText(sim.SimSpeechToText):
    calls = 0

    def transcribe(self, pieces):
        self.calls += 1
        return super().transcribe(pieces)


def test_the_wrong_token_is_refused_everywhere():
    engine = CountingSpeechToText()
    with sim.SimComputer(speech_to_text=engine) as computer:
        stranger = replace(computer, token="wrong")
        for use in (
            lambda: RemoteSpeechToText(stranger).check(),
            lambda: RemoteSpeechToText(stranger).transcribe([SILENCE] * 500),
            lambda: RemoteTextToSpeech(stranger).check(),
            lambda: list(RemoteTextToSpeech(stranger).speak("Hello")),
        ):
            with pytest.raises(Refused):
                use()
    assert engine.calls == 0


def test_no_token_is_refused():
    with sim.SimComputer() as computer:
        for request in (b"GET /v1/health", b"POST /v1/speak", b"GET /unknown"):
            answer = send_raw(computer, request + b" HTTP/1.1\r\n\r\n")
            assert answer.startswith("HTTP/1.1 401")


@pytest.mark.parametrize("token", ["", "two words", "line\nbreak", "caf\u00e9"])
def test_a_bad_token_cannot_be_set_on_either_end(token):
    with pytest.raises(ValueError):
        Computer("http://computer.invalid", token)
    with pytest.raises(ValueError):
        SpeechServer(
            ("127.0.0.1", 0), token, sim.SimSpeechToText(), sim.SimTextToSpeech()
        )


@pytest.mark.parametrize(
    "url",
    [
        "",
        "computer.invalid",
        "ftp://computer.invalid",
        "http://computer..invalid",
        "http://computer invalid",
        "http://computer.invalid\n",
        "http://computer.invalid/caf\u00e9",
        "http://computer.invalid:port",
        f"http://{'a' * 64}.invalid",
    ],
)
def test_a_bad_address_cannot_be_set(url):
    with pytest.raises(ValueError):
        Computer(url, "token")


def test_the_token_is_not_shown_when_printed():
    assert "hidden" not in repr(Computer("http://computer.invalid", "hidden"))


def test_speech_is_sent_while_it_is_being_recorded():
    first_arrived = Event()

    class Engine(sim.SimSpeechToText):
        def transcribe(self, pieces):
            pieces = iter(pieces)
            first = next(pieces)
            first_arrived.set()
            return sim.text_in([first, *pieces])

    def recording():
        yield from sim.spoken("hello")
        assert first_arrived.wait(5), "the first piece was held back"
        yield from sim.spoken("there")

    with sim.SimComputer(speech_to_text=Engine()) as computer:
        assert RemoteSpeechToText(computer).transcribe(recording()) == "hello there"


def test_speech_is_played_while_it_is_being_made():
    first_arrived = Event()
    waited = []

    class Engine(sim.SimTextToSpeech):
        def speak(self, text):
            first, second = sim.spoken(text, SPEAK_PIECE_BYTES)
            yield first
            waited.append(first_arrived.wait(5))
            yield second

    with sim.SimComputer(text_to_speech=Engine()) as computer:
        pieces = RemoteTextToSpeech(computer).speak("hello there")
        first = next(pieces)
        first_arrived.set()
        assert sim.text_in([first, *pieces]) == "hello there"
    assert waited == [True]


def test_odd_sized_sound_is_cut_into_whole_pieces():
    sizes = []

    class Listener(sim.SimSpeechToText):
        def transcribe(self, pieces):
            sizes.extend(map(len, pieces))
            return ""

    class Talker(sim.SimTextToSpeech):
        def speak(self, text):
            yield b"\1" * 10
            yield b"\1" * SPEAK_PIECE_BYTES

    with sim.SimComputer(Listener(), Talker()) as computer:
        RemoteSpeechToText(computer).transcribe([b"\1" * 10, SILENCE])
        spoken = list(RemoteTextToSpeech(computer).speak("Hello"))
    assert sizes == [LISTEN_PIECE_BYTES] * 2
    assert [len(piece) for piece in spoken] == [SPEAK_PIECE_BYTES] * 2


def test_speech_with_a_known_length_is_accepted():
    with sim.SimComputer() as computer:
        request = (
            f"POST /v1/transcribe HTTP/1.1\r\nAuthorization: Bearer {computer.token}"
            f"\r\nContent-Length: {LISTEN_PIECE_BYTES}\r\n\r\n"
        )
        assert send_raw(computer, request.encode() + SILENCE) == "HTTP/1.1 200 OK"


def test_speech_that_is_too_long_is_turned_away():
    too_long = [SILENCE] * (MAX_SPEECH_BYTES // LISTEN_PIECE_BYTES + 1)
    with sim.SimComputer() as computer:
        with pytest.raises(Unavailable, match="413"):
            RemoteSpeechToText(computer).transcribe(too_long)


def test_speech_that_is_cut_off_is_not_answered():
    with sim.SimComputer() as computer:
        request = (
            f"POST /v1/transcribe HTTP/1.1\r\nAuthorization: Bearer {computer.token}"
            f"\r\nTransfer-Encoding: chunked\r\n\r\n{LISTEN_PIECE_BYTES:x}\r\n"
        )
        assert send_raw(computer, request.encode() + SILENCE + b"\r\n") == ""


def test_a_microphone_that_fails_ends_the_request():
    def recording():
        yield SILENCE
        raise Unavailable("no microphone")

    with sim.SimComputer() as computer:
        with pytest.raises(Unavailable, match="no microphone"):
            RemoteSpeechToText(computer).transcribe(recording())
        RemoteSpeechToText(computer).check()


def test_a_broken_engine_is_unavailable_and_the_other_still_works():
    speech_to_text = sim.SimSpeechToText()
    speech_to_text.broken = True
    with sim.SimComputer(speech_to_text=speech_to_text) as computer:
        with pytest.raises(Unavailable):
            RemoteSpeechToText(computer).check()
        with pytest.raises(Unavailable, match="503"):
            RemoteSpeechToText(computer).transcribe([SILENCE])
        RemoteTextToSpeech(computer).check()


def test_an_engine_that_fails_halfway_is_noticed():
    class Engine(sim.SimTextToSpeech):
        def speak(self, text):
            yield bytes(SPEAK_PIECE_BYTES)
            raise Unavailable("broke halfway")

    with sim.SimComputer(text_to_speech=Engine()) as computer:
        pieces = RemoteTextToSpeech(computer).speak("Hello")
        next(pieces)
        with pytest.raises(Unavailable):
            next(pieces)


def test_the_raven_can_stop_listening_halfway():
    with sim.SimComputer() as computer:
        pieces = RemoteTextToSpeech(computer).speak("one two three " * 1000)
        next(pieces)
        pieces.close()
        RemoteTextToSpeech(computer).check()


def test_a_computer_that_is_gone_is_unavailable():
    with sim.SimComputer() as computer:
        pass
    with pytest.raises(Unavailable):
        RemoteSpeechToText(computer).check()


def test_a_computer_that_never_answers_is_given_up_on():
    with socket.create_server(("127.0.0.1", 0)) as silent:
        url = f"http://127.0.0.1:{silent.getsockname()[1]}"
        computer = Computer(url, "token", reply_timeout=0.1)
        with pytest.raises(Unavailable):
            RemoteSpeechToText(computer).check()


def test_the_raven_can_use_any_number_of_computers():
    """The same code talks to each one. Only the address and token differ."""
    with sim.SimComputer() as first, sim.SimComputer() as second:
        assert first.token != second.token
        for computer in (first, second):
            sound = sim.spoken("hello")
            assert RemoteSpeechToText(computer).transcribe(sound) == "hello"
        with pytest.raises(Refused):
            RemoteSpeechToText(replace(first, token=second.token)).check()


def test_the_engines_are_only_used_through_the_interfaces():
    """A computer needs nothing but these two, whatever engine is behind them."""

    class OtherSpeechToText(SpeechToText):
        def check(self):
            pass

        def transcribe(self, pieces):
            return f"{len(list(pieces))} pieces"

    class OtherTextToSpeech(TextToSpeech):
        def check(self):
            pass

        def speak(self, text):
            yield bytes(SPEAK_PIECE_BYTES)

    with sim.SimComputer(OtherSpeechToText(), OtherTextToSpeech()) as computer:
        assert RemoteSpeechToText(computer).transcribe([SILENCE]) == "1 pieces"
        assert len(list(RemoteTextToSpeech(computer).speak("Hello"))) == 1


@pytest.mark.parametrize(
    ("url", "address"),
    [
        ("http://[2001:db8::1]", ("2001:db8::1", 80)),
        ("https://[2001:db8::1]", ("2001:db8::1", 443)),
        ("http://[2001:db8::abcd]", ("2001:db8::abcd", 80)),
        ("http://[2001:db8::1]:8080", ("2001:db8::1", 8080)),
        ("http://computer.invalid", ("computer.invalid", 80)),
    ],
)
def test_the_right_address_and_port_are_used(monkeypatch, url, address):
    tried = []

    def connect(to, *_):
        tried.append(to)
        raise OSError("no network in this test")

    monkeypatch.setattr(socket, "create_connection", connect)
    with pytest.raises(Unavailable):
        RemoteSpeechToText(Computer(url, "token")).check()
    assert tried == [address]


@pytest.mark.parametrize("empty_at", [0, 1, 2])
def test_an_empty_piece_of_speech_loses_nothing(empty_at):
    class Engine(sim.SimTextToSpeech):
        def speak(self, text):
            pieces = sim.spoken(text, SPEAK_PIECE_BYTES)
            pieces.insert(empty_at, b"")
            yield from pieces

    with sim.SimComputer(text_to_speech=Engine()) as computer:
        pieces = RemoteTextToSpeech(computer).speak("hello there")
        assert sim.text_in(pieces) == "hello there"


def keep_sending(computer, data, pause, times):
    """Send as a stranger until cut off. Returns whether that happened."""
    port = int(computer.url.rsplit(":", 1)[1])
    with socket.create_connection(("127.0.0.1", port), timeout=5) as connection:
        connection.sendall(b"POST /v1/transcribe HTTP/1.1\r\n\r\n")
        try:
            for _ in range(times):
                connection.sendall(data)
                time.sleep(pause)
        except (BrokenPipeError, ConnectionResetError):
            return True
    return False


def test_a_stranger_that_sends_slowly_is_cut_off(monkeypatch):
    monkeypatch.setattr(server, "REFUSED_SECONDS", 0.2, raising=False)
    with sim.SimComputer() as computer:
        assert keep_sending(computer, b"x", pause=0.02, times=100)


def test_a_stranger_that_sends_a_lot_is_cut_off(monkeypatch):
    monkeypatch.setattr(server, "REFUSED_SECONDS", 60, raising=False)
    with sim.SimComputer() as computer:
        assert keep_sending(computer, bytes(16 * 1024), pause=0.01, times=50)


class FailingSpeechToText(sim.SimSpeechToText):
    def check(self):
        raise FileNotFoundError("private words")

    def transcribe(self, pieces):
        raise FileNotFoundError("private words")


class FailingTextToSpeech(sim.SimTextToSpeech):
    def speak(self, text):
        raise ConnectionResetError("private words")


def test_an_engine_with_an_error_of_its_own_is_unavailable(caplog):
    with sim.SimComputer(FailingSpeechToText(), FailingTextToSpeech()) as computer:
        with pytest.raises(Unavailable, match="503"):
            RemoteSpeechToText(computer).transcribe([SILENCE])
        with pytest.raises(Unavailable, match="503"):
            list(RemoteTextToSpeech(computer).speak("Hello"))
        with pytest.raises(Unavailable, match="not ready"):
            RemoteSpeechToText(computer).check()
        RemoteTextToSpeech(computer).check()
    assert "FileNotFoundError" in caplog.text
    assert "ConnectionResetError" in caplog.text
    assert "private words" not in caplog.text


@pytest.mark.parametrize("kind", [BrokenPipeError, ConnectionResetError, OSError])
def test_an_error_in_the_recording_is_not_blamed_on_the_computer(kind):
    def recording():
        yield SILENCE
        raise kind("the recording failed")

    with sim.SimComputer() as computer:
        with pytest.raises(kind, match="the recording failed"):
            RemoteSpeechToText(computer).transcribe(recording())


class WrappingSpeechToText(sim.SimSpeechToText):
    """Hides what went wrong, as an engine may."""

    def transcribe(self, pieces):
        try:
            return super().transcribe(pieces)
        except Exception as error:
            raise Unavailable("something went wrong") from error


class ForgivingSpeechToText(sim.SimSpeechToText):
    """Makes do with the sound that did arrive."""

    def transcribe(self, pieces):
        with suppress(Exception):
            list(pieces)
        return "half a question"


@pytest.mark.parametrize("engine", [WrappingSpeechToText, ForgivingSpeechToText])
def test_an_engine_cannot_hide_that_the_request_was_bad(engine):
    too_long = [SILENCE] * (MAX_SPEECH_BYTES // LISTEN_PIECE_BYTES + 1)
    with sim.SimComputer(speech_to_text=engine()) as computer:
        with pytest.raises(Unavailable, match="413"):
            RemoteSpeechToText(computer).transcribe(too_long)
        request = (
            f"POST /v1/transcribe HTTP/1.1\r\nAuthorization: Bearer {computer.token}"
            "\r\nTransfer-Encoding: chunked\r\n\r\n"
        ).encode()
        answer = send_raw(computer, request + b"not a size\r\n")
        assert answer.startswith("HTTP/1.1 400")
        cut_off = send_raw(computer, request + b"a00\r\n" + SILENCE + b"\r\n")
        assert cut_off == ""
