# Speech protocol, version 1

How the raven sends speech to a home computer and gets speech back. The raven's
end is `src/familiar/protocol.py`; the computer's end is `src/familiar/server.py`.

It is plain HTTP/1.1, so it works on any computer. An address and a token are all
the raven knows about one. Both are settings and never go in this repository.

## Token

Every request below carries `Authorization: Bearer <token>`. Without the right
token the answer is 401 and nothing reaches the speech engines.

The token is a long random text, such as the output of
`python -c "import secrets; print(secrets.token_urlsafe(32))"`. Each computer
should have its own.

Plain `http://` does not hide the token or the speech from others on the network.
Use `https://`, or an encrypted tunnel, for anything but tests on one machine.

## Sound

Raw 16-bit little-endian mono samples with no header, in pieces of 80 ms:

| Direction | Rate | One piece |
|---|---|---|
| Raven to computer | 16 kHz | 2560 bytes |
| Computer to raven | 24 kHz | 3840 bytes |

Each piece is sent as soon as it exists, as one HTTP chunk. The receiver cuts the
stream into pieces again, so it does not matter if something in between joins or
splits chunks. A short last piece is filled up with silence.

## Requests

| Request | Send | Get back |
|---|---|---|
| `GET /v1/health` | nothing | `{"speech_to_text": true, "text_to_speech": true}` |
| `POST /v1/transcribe` | sound, at most one minute | `{"text": "..."}` |
| `POST /v1/speak` | `{"text": "..."}`, at most 64 KB | sound |

In the health answer, `false` means that engine is not ready.

Each request uses its own connection. To cancel one, the raven closes the
connection. Sound that ends without the closing empty chunk was cut off, and
counts as a failure.

## Failures

| Answer | Meaning |
|---|---|
| 400, 411, 413 | The request is malformed, has no length, or is too long |
| 401 | Wrong or missing token |
| 404 | No such request |
| 503 | The speech engine is not working |

After a 401 the computer stops listening within about a second.

In the raven, a 401 becomes `Refused`. Everything else, including no answer at
all, becomes `Unavailable`. It waits 1 second to connect and 8 seconds for an
answer, unless told otherwise.

## Questions to the AI

These are not part of this protocol. They go through the `LanguageModel`
interface, whose driver comes with the router in
[issue #7](https://github.com/KomplexMojo/ai-familiar/issues/7).
