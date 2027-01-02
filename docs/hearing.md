# The speech detector

It tells the raven when it was called, when to stop, and when a question is over.
The code is `src/familiar/hearing.py`. It runs in the raven and uses no network.

## How it works

Three small ready-made models listen side by side, each to the same sound:

| Model | Finds | Comes from |
|---|---|---|
| `hey_jarvis` | The wake phrase, "Hey Jarvis" | [pymicro-wakeword](https://github.com/OHF-Voice/pymicro-wakeword) 2.5.0 |
| `stop` | "Stop" | [linux-voice-assistant](https://github.com/OHF-Voice/linux-voice-assistant) |
| `vad` | Any voice | [micro-wake-word-models](https://github.com/esphome/micro-wake-word-models) |

All are [microWakeWord](https://github.com/kahrendt/microWakeWord) models under the
Apache License 2.0. The last two are in `src/familiar/models`. `stop.json` is changed:
the model must be surer (0.7, not 0.5) and for longer (14 looks, not 5).

**Wake phrase.** "Okay Nabu", "Hey Mycroft" and "Alexa" are also available:
`LocalSpeechDetector("okay_nabu")`. In noise, "Hey Jarvis" was found most often. The
raven's own name needs a model trained for it, once
[the name is chosen](https://github.com/KomplexMojo/ai-familiar/issues/16).

**End of speech.** The voice model decides whether someone spoke, but notices
silence about half a second late. So the loudness of the sound gives the time of the
last word. In steady noise that fails, and the voice model decides alone.

## Measured

On a cloud computer, with the sound straight from files. Nothing here was measured on
the Pi, in a room, or while the raven speaks. The settings for "stop" were chosen on
part of these same clips.

| Clips | Found | Should be |
|---|---|---|
| 100 computer voices saying "Hey Jarvis" | 100 wake | 100 |
| 411 recordings of people saying "stop" | 399 stop (97%) | 411 |
| 4,071 recordings of people saying one other short word | 472 stop (12%), 0 wake | 0 |
| 320 sentences by computer voices | 0 stop, 2 wake | 0 |

- Both false wakes were "Hey, Travis".
- One short word alone, such as "go" or "down", can pass for "stop". The loop only
  acts on "stop" while the raven thinks or speaks.
- "Stop" inside a sentence, as in "Where is the bus stop?", is often not reported.
  That is harmless, because the loop ignores it while listening.
- "Stop" is reported about 0.4 s after the word, and "Hey Jarvis" about 0.1 s after.
- Recording ends 0.7 to 0.9 s after the last word in quiet. In noise it is usually
  about 0.8 to 1.3 s, and at times 1.5 s.
- It took about 1% of one processor core there, and 22 MB of memory.

`tests/test_hearing.py` counts hits and false alarms on 55 of these clips.

## Try it on the Pi

This needs 64-bit Raspberry Pi OS 12 or newer and a microphone. In a copy of this
repository, in a virtual environment:

```sh
pip install -e ".[hearing]"
arecord -q -t raw -f S16_LE -r 16000 -c 1 | python -m familiar.hearing
```

It prints `wake`, `stop` and `end of speech` as it hears them. It keeps no sound.
