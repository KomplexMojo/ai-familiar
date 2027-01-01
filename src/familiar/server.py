"""The computer's end of the speech protocol. See docs/protocol.md.

It works with any speech engines that follow the interfaces, on any computer.
"""

import hmac
import json
import logging
import re
import time
from collections.abc import Iterator
from contextlib import suppress
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from familiar.interfaces import (
    LISTEN_PIECE_BYTES,
    LISTEN_RATE,
    Service,
    SpeechToText,
    TextToSpeech,
    Unavailable,
)
from familiar.protocol import (
    HEALTH,
    MAX_JSON_BYTES,
    SPEAK,
    TRANSCRIBE,
    authorization,
    cut,
)

MAX_SPEECH_BYTES = 60 * LISTEN_RATE * 2  # One minute

# How much more to read from a raven, or from a stranger, after the answer
ANSWERED_SECONDS = 10.0
REFUSED_SECONDS = 1.0
REFUSED_BYTES = 64 * 1024

log = logging.getLogger(__name__)


class SpeechServer(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(
        self,
        address: tuple[str, int],
        token: str,
        speech_to_text: SpeechToText,
        text_to_speech: TextToSpeech,
    ) -> None:
        self.authorization = authorization(token).encode()
        self.speech_to_text = speech_to_text
        self.text_to_speech = text_to_speech
        super().__init__(address, _Handler)


class _BadRequest(Exception):
    def __init__(self, status: int) -> None:
        super().__init__(status)
        self.status = status


class _Body:
    """A request body, read as it arrives. Fails if it is cut short or too long."""

    def __init__(self, handler: BaseHTTPRequestHandler, limit: int) -> None:
        self._file = handler.rfile
        self._allowed = limit
        self._left = 0  # Bytes left in this chunk
        self._chunked = handler.headers.get("Transfer-Encoding", "") == "chunked"
        self._ended = False
        self._error: Exception | None = None
        if not self._chunked:
            length = handler.headers.get("Content-Length", "")
            if not re.fullmatch("[0-9]{1,12}", length):
                raise _BadRequest(411)
            self._start(int(length))

    def _start(self, size: int) -> None:
        self._allowed -= size
        if self._allowed < 0:
            raise _BadRequest(413)
        self._left = size
        self._ended = size == 0

    def _next_chunk(self) -> None:
        line = self._file.readline(1024)
        if not line:
            raise ConnectionError("the raven hung up")
        if not (size := re.match(rb"([0-9a-fA-F]{1,8})[;\r]", line)):
            raise _BadRequest(400)
        self._start(int(size[1], 16))

    def check(self) -> None:
        """Raise the error that reading ran into, in case an engine hid it."""
        if self._error:
            raise self._error

    def read(self, size: int) -> bytes:
        self.check()
        try:
            return self._read(size)
        except (_BadRequest, OSError) as error:
            self._error = error
            raise

    def _read(self, size: int) -> bytes:
        data = b""
        while len(data) < size:
            if not self._left:
                if self._chunked and not self._ended:
                    self._next_chunk()
                if not self._left:
                    break
            part = self._file.read(min(self._left, size - len(data)))
            if not part:
                raise ConnectionError("the raven hung up")
            data += part
            self._left -= len(part)
            if self._chunked and not self._left:
                self._file.readline(1024)  # The line end after each chunk
        return data


class _Handler(BaseHTTPRequestHandler):
    server: SpeechServer
    protocol_version = "HTTP/1.1"
    timeout = 10  # Seconds without any progress
    disable_nagle_algorithm = True

    def log_message(self, format: str, *args: object) -> None:
        """Keep no record of requests."""

    def do_GET(self) -> None:
        self._handle({HEALTH: self._health})

    def do_POST(self) -> None:
        self._handle({TRANSCRIBE: self._transcribe, SPEAK: self._speak})

    def _handle(self, routes: dict) -> None:
        self.close_connection = True
        # Errors from the engines never get here as OSError, so this is the
        # connection: the raven hung up, which is how it cancels.
        with suppress(OSError):
            try:
                given = self.headers.get("Authorization", "").encode()
                if not hmac.compare_digest(given, self.server.authorization):
                    raise _BadRequest(401)
                if self.path not in routes:
                    raise _BadRequest(404)
                routes[self.path]()
            except _BadRequest as error:
                self._reply(error.status, {})
            except Unavailable:
                self._reply(503, {})

    def _start_reply(self, status: int, headers: dict[str, str]) -> None:
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("Connection", "close")
        self.end_headers()

    def _reply(self, status: int, answer: dict) -> None:
        data = json.dumps(answer).encode()
        self._start_reply(
            status,
            {"Content-Type": "application/json", "Content-Length": str(len(data))},
        )
        self.wfile.write(data)
        if self.command == "POST":
            # Closing while the raven still sends could destroy the answer.
            if status == 401:
                self._read_rest(REFUSED_BYTES, REFUSED_SECONDS)
            else:
                self._read_rest(MAX_SPEECH_BYTES, ANSWERED_SECONDS)

    def _read_rest(self, size: int, seconds: float) -> None:
        end = time.monotonic() + seconds
        while size > 0 and (left := end - time.monotonic()) > 0:
            self.connection.settimeout(left)
            extra = self.rfile.read1(size)
            if not extra:
                return
            size -= len(extra)

    def _health(self) -> None:
        self._reply(
            200,
            {
                "speech_to_text": _ready(self.server.speech_to_text),
                "text_to_speech": _ready(self.server.text_to_speech),
            },
        )

    def _transcribe(self) -> None:
        body = _Body(self, MAX_SPEECH_BYTES)
        pieces = cut(body.read, LISTEN_PIECE_BYTES)
        try:
            text = self.server.speech_to_text.transcribe(pieces)
        except Exception as error:
            body.check()
            raise _unavailable(error) from error
        body.check()
        self._reply(200, {"text": text})

    def _speak(self) -> None:
        try:
            text = json.loads(_Body(self, MAX_JSON_BYTES).read(MAX_JSON_BYTES))["text"]
        except (ValueError, KeyError, TypeError):
            raise _BadRequest(400) from None
        if not isinstance(text, str):
            raise _BadRequest(400)
        pieces = self._pieces(text)
        first = next(pieces, b"")  # An engine that fails here still gets a 503.
        self._start_reply(
            200,
            {
                "Content-Type": "application/octet-stream",
                "Transfer-Encoding": "chunked",
            },
        )
        with suppress(Unavailable):  # No last chunk tells the raven it was cut off.
            self._send_pieces(first, pieces)

    def _pieces(self, text: str) -> Iterator[bytes]:
        try:
            # An empty piece would look like the end of the speech.
            yield from filter(None, self.server.text_to_speech.speak(text))
        except Exception as error:
            raise _unavailable(error) from error

    def _send_pieces(self, first: bytes, rest: Iterator[bytes]) -> None:
        if first:
            self._send_chunk(first)
            for piece in rest:
                self._send_chunk(piece)
        self._send_chunk(b"")

    def _send_chunk(self, data: bytes) -> None:
        self.wfile.write(b"%x\r\n%b\r\n" % (len(data), data))


def _unavailable(error: Exception) -> Unavailable:
    """Turn any error from an engine into Unavailable."""
    if isinstance(error, Unavailable):
        return error
    # Only the kind of error: its text could hold what was said.
    log.error("a speech engine failed with %s", type(error).__name__)
    return Unavailable("the speech engine failed")


def _ready(service: Service) -> bool:
    try:
        service.check()
    except Exception as error:
        _unavailable(error)
        return False
    return True
