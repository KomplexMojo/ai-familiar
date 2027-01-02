"""The speech worker: runs the speech engines on a home computer for the raven.

See docs/worker.md.
"""

import argparse
import hashlib
import logging
import os
import sys
import tarfile
import tempfile
import urllib.request
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from familiar.engines import KokoroTextToSpeech, MoonshineSpeechToText
from familiar.server import SpeechServer

SPEECH_TO_TEXT_SIZE = "medium-streaming"
KOKORO = "kokoro-int8-en-v0_19"
KOKORO_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/tts-models/"
    f"{KOKORO}.tar.bz2"
)
KOKORO_SHA256 = "c9f0dd393615805b0bab050c340834d5e684e732aec91c0e860cd30e982c08bd"
MIN_TOKEN = 32


class SettingsError(Exception):
    """A setting is missing or cannot be right. Never holds the token."""


@dataclass(frozen=True)
class Settings:
    token: str = field(repr=False)
    host: str
    port: int
    threads: int


def settings_from(environment: Mapping[str, str], port: int | None = None) -> Settings:
    """Read the settings. `port` is for tests: 0 picks any free one."""
    token = environment.get("SPEECH_WORKER_TOKEN", "")
    if len(token) < MIN_TOKEN:
        raise SettingsError(
            f"SPEECH_WORKER_TOKEN must have at least {MIN_TOKEN} characters"
        )
    return Settings(
        token=token,
        host=environment.get("SPEECH_WORKER_HOST") or "127.0.0.1",
        port=_number(environment, "SPEECH_WORKER_PORT", 8765, 65535)
        if port is None
        else port,
        threads=_number(environment, "SPEECH_WORKER_THREADS", 4, 64),
    )


def _number(
    environment: Mapping[str, str], name: str, default: int, highest: int
) -> int:
    text = environment.get(name) or str(default)
    if not (text.isascii() and text.isdigit() and 1 <= int(text) <= highest):
        raise SettingsError(f"{name} must be a whole number from 1 to {highest}")
    return int(text)


def models_folder(environment: Mapping[str, str]) -> Path:
    folder = environment.get("SPEECH_WORKER_MODELS") or "~/.cache/ai-familiar/models"
    return Path(folder).expanduser()


def _moonshine() -> dict:
    """What the Moonshine package knows about the model, such as its address."""
    from moonshine_voice import string_to_model_arch
    from moonshine_voice.download import find_model_info

    return find_model_info("en", string_to_model_arch(SPEECH_TO_TEXT_SIZE))


def moonshine_folder(models: Path) -> Path:
    return models / _moonshine()["download_url"].removeprefix("https://")


def download(models: Path) -> None:
    """Fetch the models that are not there yet, and check that they are intact."""
    from moonshine_voice.download import download_model_from_info

    models.mkdir(parents=True, exist_ok=True)
    download_model_from_info(_moonshine(), cache_root=models)
    if not (models / KOKORO).exists():
        fetch_archive(KOKORO_URL, KOKORO_SHA256, models)


def fetch_archive(url: str, sha256: str, folder: Path) -> None:
    """Unpack an archive into `folder`, but only if it is exactly the right one."""
    with tempfile.TemporaryDirectory(dir=folder) as scratch:
        archive = Path(scratch, "archive")
        with urllib.request.urlopen(url, timeout=60) as reply, archive.open("wb") as to:
            while data := reply.read(1024 * 1024):
                to.write(data)
        with archive.open("rb") as file:
            if hashlib.file_digest(file, "sha256").hexdigest() != sha256:
                raise ValueError("the voice model is not the expected file")
        unpacked = Path(scratch, "unpacked")
        with tarfile.open(archive) as tar:
            tar.extractall(unpacked, filter="data")
        for item in unpacked.iterdir():
            item.rename(folder / item.name)  # So a half-unpacked model never shows.


def build(settings: Settings, models: Path) -> SpeechServer:
    """Load both engines, which takes a few seconds, and open the port."""
    folders = (moonshine_folder(models), models / KOKORO)
    if not all(folder.exists() for folder in folders):
        raise SettingsError(
            "the models are not here yet: run `python -m familiar.worker download`"
        )
    return SpeechServer(
        (settings.host, settings.port),
        settings.token,
        MoonshineSpeechToText(folders[0], SPEECH_TO_TEXT_SIZE),
        KokoroTextToSpeech(folders[1], settings.threads),
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="python -m familiar.worker", description="Speech for the raven."
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=["run", "download"],
        default="run",
        help="run the worker (the default), or download the models it needs",
    )
    command = parser.parse_args().command
    logging.basicConfig(format="%(levelname)s: %(message)s")
    try:
        models = models_folder(os.environ)
        if command == "download":
            download(models)
            print("The models are ready.")
            return
        with build(settings_from(os.environ), models) as server:
            print("Ready for the raven.", flush=True)
            server.serve_forever()
    except ModuleNotFoundError as error:
        sys.exit(f'{error.name} is missing: run `pip install -e ".[worker]"`')
    except SettingsError as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
