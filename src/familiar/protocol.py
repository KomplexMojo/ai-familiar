"""The raven's end of the speech protocol. See docs/protocol.md.

The computer's end is in `server.py`.
"""

import json
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.client import (
    HTTPConnection,
    HTTPException,
    HTTPResponse,
    HTTPSConnection,
)
from urllib.parse import urlsplit

from familiar.interfaces import (
    SPEAK_PIECE_BYTES,
    Refused,
    SpeechToText,
    TextToSpeech,
    Unavailable,
)

HEALTH = "/v1/health"
TRANSCRIBE = "/v1/transcribe"
SPEAK = "/v1/speak"
MAX_JSON_BYTES = 64 * 1024


def authorization(token: str) -> str:
    """Return the header value that identifies the raven."""
    if not (token.isascii() and token.isprintable()) or " " in token or not token:
        raise ValueError("the token must be printable ASCII with no spaces")
    return f"Bearer {token}"


def cut(read: Callable[[int], bytes], size: int) -> Iterator[bytes]:
    """Cut a stream into pieces of exactly `size` bytes, with silence at the end."""
    while piece := read(size):
        yield piece.ljust(size, b"\0")


@dataclass(frozen=True)
class Computer:
    """Where a computer is, and the token it knows the raven by.

    Both are settings. Never write real ones in the code.
    """

    url: str
    token: str = field(repr=False)
    connect_timeout: float = 1.0
    reply_timeout: float = 8.0

    def __post_init__(self) -> None:
        authorization(self.token)
        parts = urlsplit(self.url)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("the address must start with http:// or https://")
        _ = parts.port  # Raises ValueError if it is not a port number

    @contextmanager
    def request(
        self,
        method: str,
        path: str,
        body: bytes | Iterable[bytes] | None = None,
    ) -> Iterator[HTTPResponse]:
        """Send one request. Raises Unavailable unless the answer is 200."""
        parts = urlsplit(self.url)
        kind = HTTPSConnection if parts.scheme == "https" else HTTPConnection
        connection = kind(parts.hostname, parts.port, timeout=self.connect_timeout)
        try:
            connection.connect()
            connection.sock.settimeout(self.reply_timeout)
            try:
                connection.request(
                    method,
                    parts.path.rstrip("/") + path,
                    body,
                    {"Authorization": authorization(self.token)},
                )
            except (BrokenPipeError, ConnectionResetError):
                pass  # The computer may have answered before the end: read it.
            with connection.getresponse() as reply:
                if reply.status == 401:
                    raise Refused("the computer did not accept the token")
                if reply.status != 200:
                    raise Unavailable(f"the computer answered {reply.status}")
                yield reply
        except (OSError, HTTPException) as error:
            raise Unavailable("the computer did not answer") from error
        finally:
            connection.close()

    def ask(
        self,
        method: str,
        path: str,
        key: str,
        kind: type,
        body: Iterable[bytes] | None = None,
    ) -> object:
        """Send one request and return the value of `key` in its JSON answer."""
        with self.request(method, path, body) as reply:
            data = reply.read(MAX_JSON_BYTES)
        try:
            value = json.loads(data)[key]
        except (ValueError, KeyError, TypeError) as error:
            raise Unavailable("the computer's answer made no sense") from error
        if not isinstance(value, kind):
            raise Unavailable("the computer's answer made no sense")
        return value

    def check(self, service: str) -> None:
        if not self.ask("GET", HEALTH, service, bool):
            raise Unavailable(f"{service} is not ready on this computer")


class RemoteSpeechToText(SpeechToText):
    def __init__(self, computer: Computer) -> None:
        self.computer = computer

    def check(self) -> None:
        self.computer.check("speech_to_text")

    def transcribe(self, pieces: Iterable[bytes]) -> str:
        # iter() makes http.client send each piece by itself, as soon as it comes.
        return self.computer.ask("POST", TRANSCRIBE, "text", str, iter(pieces))


class RemoteTextToSpeech(TextToSpeech):
    def __init__(self, computer: Computer) -> None:
        self.computer = computer

    def check(self) -> None:
        self.computer.check("text_to_speech")

    def speak(self, text: str) -> Iterator[bytes]:
        body = json.dumps({"text": text}).encode()
        with self.computer.request("POST", SPEAK, body) as reply:
            yield from cut(reply.read, SPEAK_PIECE_BYTES)
