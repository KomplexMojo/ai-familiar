# ai-familiar

A raven you talk to. You say a wake phrase, ask a question, and it answers in a
raven voice with a steady personality. Hold something up and ask what it is, and
it takes one photo and tells you. Everything works by voice.

In phase 1 a Raspberry Pi 3 with 1 GB of memory is the only computer inside the
raven. Speech and AI run on other computers. The plan is in
[issue #1](https://github.com/KomplexMojo/ai-familiar/issues/1).

**Status:** project skeleton only. The raven does not listen or speak yet.

## Run the simulator

You need Python 3.11 or newer. No hardware is needed.

```sh
python3 -m venv .venv
. .venv/bin/activate
pip install -e ".[dev]"
python -m familiar.sim
```

The simulator is a placeholder for now: it says so and exits. It gets built in
[issue #5](https://github.com/KomplexMojo/ai-familiar/issues/5).

## Checks

CI runs these on every pull request:

```sh
ruff check .
ruff format --check .
pytest
scripts/scan-secrets.sh          # scan the git history for secrets
scripts/test-secret-scan.sh      # check that the scan catches a fake key
```

The two scan scripts need Go, which builds the pinned scanner
([gitleaks](https://github.com/gitleaks/gitleaks)).

## Settings and secrets

This repository is public. Never commit keys, passwords, network addresses,
machine details or recordings. Local settings go in `.env`, which git ignores.
Only [`.env.example`](.env.example) is tracked.

## Licence

[MIT](LICENSE). Speech output is planned to use
[espeak-ng](https://github.com/espeak-ng/espeak-ng) (GPL-3.0), run as a separate
program. It is not included here.
