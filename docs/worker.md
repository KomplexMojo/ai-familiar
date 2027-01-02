# The speech worker

The Pi in the raven is too small for speech to text, so a program on each home
computer does it, along with text to speech. It is the same program on macOS and
Linux. It is the computer's end of the [speech protocol](protocol.md).

| Job | Engine | Licence |
|---|---|---|
| Speech to text | [Moonshine](https://github.com/moonshine-ai/moonshine), English, medium streaming | MIT |
| Text to speech | [Kokoro](https://huggingface.co/hexgrad/Kokoro-82M) v0.19 int8, voice 10, run by [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) | Apache 2.0 |

sherpa-onnx contains [espeak-ng](https://github.com/espeak-ng/espeak-ng), which is
GPL-3.0. It turns words into sounds for Kokoro.

## What it needs

- Linux on an x86 or ARM processor, or a Mac with Apple silicon and macOS 15 or
  newer. Moonshine has no version for Intel Macs.
- Python 3.11 to 3.14.
- About 450 MB of disk space for the models, and 1.2 GB of free memory.

## Set up

From a copy of this repository:

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[worker]"
python -m familiar.worker download   # once: fetches the models and checks them
export SPEECH_WORKER_TOKEN=...       # see the protocol for how to make one
python -m familiar.worker
```

It says "Ready for the raven." when it is. Only the download uses the internet.

To remove it, delete the copy and the models folder.

## Settings

They come from environment variables, never from this repository.

| Setting | What it is | If not set |
|---|---|---|
| `SPEECH_WORKER_TOKEN` | The token it knows the raven by, at least 32 characters | It does not start |
| `SPEECH_WORKER_HOST` | The address it listens on | `127.0.0.1`, this computer only |
| `SPEECH_WORKER_PORT` | The port | 8765 |
| `SPEECH_WORKER_THREADS` | Processor threads for text to speech | 4 |
| `SPEECH_WORKER_MODELS` | The models folder | `~/.cache/ai-familiar/models` |

## Who can use it

Only someone with the token. Any other request gets a 401 and reaches no engine.

The worker speaks plain `http://`, which hides neither the token nor the speech. So
by default it can't be reached from outside the computer. To let the raven in, give
it the address of an encrypted tunnel, or put an `https://` proxy in front of it.

It saves no sound and no text, and keeps no record of requests.

## How it keeps the wait short

- Speech becomes text while the raven is still recording, so the text is ready
  almost as soon as the recording ends.
- An answer becomes sound sentence by sentence, so the first can play while the
  rest is made. A sentence over 120 characters is cut further.

## Measured

| Computer | Engines loaded | Most memory used | 1 s of speech: to say | to understand |
|---|---|---|---|---|
| Cloud Linux machine, 4 threads at 2.1 GHz | 804 MB | 1006 MB | 0.96 s | 0.52 s |
| GitHub's Linux machine | 818 MB | 997 MB | 0.77 s | 0.46 s |
| GitHub's Mac (macOS 26, Apple silicon) | 970 MB | 1127 MB | 0.77 s | 0.26 s |

A computer that needs more than 1 second to say 1 second of speech leaves gaps
between sentences.

To measure another computer, with the models downloaded:

```sh
pip install -e ".[dev,worker]"
python tests/speech_samples.py
```

### Which Moonshine model

36 clips, 12 sentences in three Kokoro voices, with hiss added. The share of words
that came back wrong, and the memory the model took:

| Model | No hiss | Some hiss (10 dB) | Loud hiss (3 dB) | Memory |
|---|---|---|---|---|
| Base | 0.6% | 4.8% | 20.3% | 395 MB |
| Small streaming | 0.0% | 2.9% | 11.4% | 384 MB |
| **Medium streaming** | 0.3% | 2.2% | 13.0% | 672 MB |

Both streaming models beat Base in noise. Between those two, this test is too small
to tell. Medium was chosen because its makers report fewer errors for it (6.65%
against 7.84%). If memory is short, small is the one to try.

These are computer voices. Real rooms, people and the raven's own microphone still
have to be tested, in
[issue #22](https://github.com/KomplexMojo/ai-familiar/issues/22).
