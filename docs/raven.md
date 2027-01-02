# Running the raven

One command starts all of it:

```sh
python -m familiar
```

It reads its settings from environment variables. Each part without a setting is
simulated, and the start says which ones are. So you can add real parts one by one. The
code is `src/familiar/raven.py`; the microphone and the speaker are in
`src/familiar/sound.py`.

## Settings

Copy [`.env.example`](../.env.example) to `.env`, fill in what you have, and load it
before the start with `set -a; . ./.env; set +a`.

| Setting | What it is | If not set |
|---|---|---|
| `MICROPHONE_DEVICE` | A device that `arecord -L` lists | You type the questions |
| `SPEAKER_DEVICE` | A device that `aplay -L` lists | The answers are printed |
| `SPEAKER_VOLUME` | 0 to 10 | 7 |
| `SPEECH_URL`, `SPEECH_TOKEN` | The address and token of the [speech worker](worker.md) | See below |

The AI models have their own settings: see [the router](router.md). Without any, a
simulated AI repeats the question.

Choose a device whose name starts with `plughw:CARD=`. It changes the sound to what
the device needs, and the name stays the same when the device is plugged in again.

A real microphone also needs the [speech detector](hearing.md):
`pip install -e ".[hearing]"`. Both devices need `arecord` and `aplay`, which come with
Raspberry Pi OS in the package `alsa-utils`.

Without a speech computer, a real speaker gives one beep for each word, and every
question to a real microphone counts as "Hello, can you hear me?". Typed questions are
already text, so they never go through the speech computer. Type `stop` to interrupt.

## When something is unplugged

| What | What happens |
|---|---|
| Microphone | The raven says "My hearing is not working." once, and tries again every second |
| Speaker | Nothing can be said, so it is only logged. It is tried again at the next sound |

The log says when a device breaks and when it works again. A device that gives no sound
or takes none for 3 seconds counts as broken too.

## Not done yet

- **Nothing here has run on the Pi or with a real device.** The tests use pretend
  versions of `arecord` and `aplay`, and the real ones with a device that does nothing.
- **Recorded lines.** The speech computer says each [fixed line](conversation.md#failures)
  once after a start, and the raven keeps them in memory. If that computer is off, the
  lines are beeps until it answers. Issue #20 stores them on the Pi.
- **Every question counts as quick and not private.** "Keep this private" does nothing
  yet, so a question may go to OpenRouter if that is set up. Issue #12 adds the phrase.
- **The microphone switch.** The driver can follow one, but none is connected. See
  issue #17.
- **Camera, lights and battery** are not used by the conversation yet.
