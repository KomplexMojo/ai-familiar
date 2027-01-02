"""The AI models the raven can ask, at home or through OpenRouter.

Both speak the "chat completions" format that most model servers share. See
docs/router.md.
"""

import base64
import json
import re
from collections.abc import Sequence
from dataclasses import replace
from socket import create_connection
from urllib.parse import urlsplit

from familiar.interfaces import LanguageModel, Message, Unavailable
from familiar.protocol import Computer

OPENROUTER_HOST = "openrouter.ai"
OPENROUTER_URL = f"https://{OPENROUTER_HOST}/api/v1"
FREE_MODEL = re.compile(r"[\w.-]+/[\w.-]+:free", re.ASCII)
# OpenRouter must refuse the request itself if it would cost more than this.
NOTHING = {"prompt": 0, "completion": 0, "request": 0, "image": 0}
CONNECT_SECONDS = 1.0
MAX_TOKENS = 150  # About 110 words, or 45 seconds of speech
# Model lists and hidden reasoning can be long. This only protects the memory.
MAX_REPLY_BYTES = 1024 * 1024


class _ChatModel(LanguageModel):
    """One model on one server. The router enforces the exact time limit."""

    def __init__(self, server: Computer, model: str) -> None:
        self._server = server
        self._model = model

    def _request(self, messages: Sequence[Message], photo: bytes | None) -> dict:
        sent = [{"role": it.role, "content": it.text} for it in messages]
        if photo is not None:
            url = "data:image/jpeg;base64," + base64.b64encode(photo).decode()
            sent[-1]["content"] = [
                {"type": "text", "text": messages[-1].text},
                {"type": "image_url", "image_url": {"url": url}},
            ]
        return {
            "model": self._model,
            "messages": sent,
            "stream": False,
            "max_tokens": MAX_TOKENS,
        }

    def answer(
        self,
        messages: Sequence[Message],
        *,
        timeout: float,
        photo: bytes | None = None,
    ) -> str:
        server = replace(
            self._server,
            connect_timeout=min(CONNECT_SECONDS, timeout),
            reply_timeout=timeout,
        )
        body = json.dumps(self._request(messages, photo)).encode()
        choices = server.ask(
            "POST", "/chat/completions", "choices", list, body, MAX_REPLY_BYTES
        )
        try:
            text = choices[0]["message"]["content"]
            failed = choices[0].get("finish_reason") == "error"
        except (LookupError, TypeError, AttributeError) as error:
            raise Unavailable("the model's answer made no sense") from error
        if failed or not isinstance(text, str) or not text.strip():
            raise Unavailable("the model gave no answer")
        return text.strip()


class HomeModel(_ChatModel):
    """A model on a home computer. The address includes any path, such as /v1."""

    def __init__(self, computer: Computer, model: str) -> None:
        host = (urlsplit(computer.url).hostname or "").rstrip(".")
        if host == OPENROUTER_HOST or host.endswith("." + OPENROUTER_HOST):
            raise ValueError("OpenRouter is not a home computer")
        super().__init__(computer, model)

    def check(self) -> None:
        self._server.ask("GET", "/models", "data", list, limit=MAX_REPLY_BYTES)


class FreeOpenRouterModel(_ChatModel):
    """A free model on OpenRouter. Any other model is refused here."""

    def __init__(self, key: str, model: str) -> None:
        if not FREE_MODEL.fullmatch(model):
            raise ValueError(f"not a free OpenRouter model: {model!r}")
        super().__init__(Computer(OPENROUTER_URL, key), model)

    def _request(self, messages: Sequence[Message], photo: bytes | None) -> dict:
        request = super()._request(messages, photo)
        return request | {"provider": {"max_price": NOTHING}}

    def check(self) -> None:
        """See if OpenRouter can be reached. Sends nothing, not even the key."""
        parts = urlsplit(self._server.url)
        try:
            create_connection(
                (parts.hostname, parts.port or 443), CONNECT_SECONDS
            ).close()
        except OSError as error:
            raise Unavailable("OpenRouter can't be reached") from error
