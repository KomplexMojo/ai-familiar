# ai-familiar

A raven you talk to. You say a wake phrase, ask a question, and it answers in a
raven voice with a steady personality. Hold something up and ask what it is, and
it takes one photo and tells you. Everything works by voice.

In phase 1 a Raspberry Pi 3 with 1 GB of memory is the only computer inside the
raven. Speech and AI run on other computers. The plan is in
[issue #1](https://github.com/KomplexMojo/ai-familiar/issues/1).

**Status:** the conversation loop works with simulators only, and the AI router is
built but not connected to it. The speech detector works on recorded clips. The raven
does not listen or speak yet.

## Run the simulator

You need Python 3.11 or newer. No hardware is needed.

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
python -m familiar.sim
```

It has one pretend conversation, from the wake word to the end of the answer.
There is no real sound or AI in it.

## How it fits together

| File in `src/familiar` | What it holds |
|---|---|
| `interfaces.py` | What the raven needs from each device and service |
| `loop.py` | The [conversation loop](docs/conversation.md): wake, listen, think, speak |
| `hearing.py` | The [speech detector](docs/hearing.md): wake phrase, "stop" and end of speech |
| `sim.py` | A simulator for each one |
| `drivers.py` | A stub for each real driver, to be filled in later |
| `protocol.py`, `server.py` | The two ends of the [speech protocol](docs/protocol.md) |
| `worker.py`, `engines.py` | The [speech worker](docs/worker.md), which runs on a home computer |
| `chat.py` | The AI models on the home computers and on OpenRouter |
| `router.py` | The [router](docs/router.md), which chooses the AI that answers |

`tests/test_contract.py` checks that a device or service behaves as its interface
says. It runs on the simulators and on the drivers that are built.

## Checks

CI runs these on every pull request:

```sh
ruff check .
ruff format --check .
pytest
scripts/scan-secrets.sh          # scan the git history for secrets
scripts/test-secret-scan.sh      # check that the scan catches a fake key
```

CI also runs the real speech engines on Linux and macOS. To do that here, set up the
[speech worker](docs/worker.md), then run `TEST_REAL_SPEECH=1 pytest`.

The two scan scripts need Go, which builds the pinned scanner
([gitleaks](https://github.com/gitleaks/gitleaks)).

## Settings and secrets

This repository is public. Never commit keys, passwords, network addresses,
machine details or recordings. Local settings go in `.env`, which git ignores.
Only [`.env.example`](.env.example) is tracked.

## Licence

[MIT](LICENSE). The models in `src/familiar/models` are under the
[Apache License 2.0](src/familiar/models/LICENSE), and the test clips have
[their own terms](tests/clips/README.md). The speech worker uses
[espeak-ng](https://github.com/espeak-ng/espeak-ng) (GPL-3.0), which comes inside
sherpa-onnx. It runs only on the home computers and is not included here.
