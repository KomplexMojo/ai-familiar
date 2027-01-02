# The router

It runs in the raven and chooses which AI answers. The code is
`src/familiar/router.py`; the models it asks are in `src/familiar/chat.py`.

## Order and time limits

| Need | First | Then | Then | Last |
|---|---|---|---|---|
| Quick question | Home server, small, 3 s | Laptop, small, 3 s | OpenRouter, small, 6 s | An apology |
| Harder question | Stronger computer, large, 6 s | The other, large, 4 s | OpenRouter, large, 4 s | Claude plan if given, 5 s, then an apology |
| Photo | Stronger computer, vision, 7 s | The other, vision, 6 s | OpenRouter, vision, 6 s, only after a spoken yes | "I can't tell from here" |
| Private | Stronger computer, large or vision, 8 s | The other, large or vision, 8 s | – | Refuses |

These are starting values, to tune in the bench tests
([issue #22](https://github.com/KomplexMojo/ai-familiar/issues/22)). The steps of
one need, with the checks below, take at most about 20 seconds. The conversation
gives up after 25, and turning speech into text and back needs some of that.

A route without a model is left out. The caller's own time limit covers all routes
together, and cuts a route short if needed.

An answer is at most 150 tokens, about 45 seconds of speech. A longer one is cut
off. Models that reason before they answer may use that up and say nothing, so
choose ones that don't, or switch it off in the model server.

The caller says what kind of question it is. Without that, it is quick and not
private:

```python
with router_from(os.environ) as router:
    router.answer(messages, timeout=25)  # quick
    router.answer(messages, timeout=25, hard=True)
    router.answer(messages, timeout=25, private=True)  # large models, home only
    router.answer(messages, timeout=25, photo=jpeg)
```

## Skipping what does not work

- Both home computers are checked every 15 seconds. One that fails is not asked
  until it passes again.
- Each question also starts a check of every place it may go to, all at once. A
  place that does not pass within 0.8 seconds is not asked. So a computer that
  just fell asleep, or everything being down, costs less than a second.
- A route that was asked and failed is skipped for 60 seconds, unless it only ran
  out of time because the caller had little left.

Checking OpenRouter only opens a connection. It sends no question and no key. It
happens when a question comes in, unless the question is private.

## When nothing answers

`answer` raises `NoAnswer`, a kind of `Unavailable`. Its `line` is what to say.
The lines are fixed, in `src/familiar/lines.py`, so they can be recorded: text to
speech may be down too.

`Line.MAY_PHOTO_LEAVE` is a question. After a spoken yes, call `answer` again with
the same photo and `photo_may_leave_home=True`. That covers one call only.

## No paid models

- An OpenRouter name must look like `maker/model:free`. Any other name stops the
  raven from starting, with an error that gives the name.
- Each request names one model and tells OpenRouter to charge nothing
  (`max_price` of 0), so OpenRouter should refuse it if the model is not free.
- An OpenRouter address is not accepted as a home computer.

As an extra safeguard, keep no credit on the OpenRouter account the key is from.

## How questions travel

As `POST <address>/chat/completions`, the format that OpenRouter and most home
model servers share. A photo goes inside the request as base64. The answer comes
back whole. A home computer must also answer `GET <address>/models`, which is the
health check.

As with speech, plain `http://` hides neither the token nor the question. Use
`https://` or an encrypted tunnel.

## Settings

They come from environment variables, never from this repository.
[`.env.example`](../.env.example) lists them all. The program does not read `.env`
by itself.

| Setting | What it is |
|---|---|
| `SERVER_AI_URL`, `LAPTOP_AI_URL` | The address of the model server, with any path such as `/v1` |
| `SERVER_AI_TOKEN`, `LAPTOP_AI_TOKEN` | The token it knows the raven by. Needed with an address |
| `..._SMALL_MODEL`, `..._LARGE_MODEL`, `..._VISION_MODEL` | Model names. Leave out what a place does not have |
| `STRONGER_COMPUTER` | `server` (if not set) or `laptop` |
| `OPENROUTER_API_KEY` | Without it, OpenRouter is not used |

The Claude plan has no setting. Its adapter is
[issue #30](https://github.com/KomplexMojo/ai-familiar/issues/30).
