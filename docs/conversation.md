# The conversation loop

How one conversation goes, and what happens when something fails. The code is
`src/familiar/loop.py`.

## States

| State | What it does | Goes to |
|---|---|---|
| Idle | Waits for the wake word. Keeps and sends no sound. | Listening, at the wake word |
| Listening | Records the question, in memory only. | Thinking, when the speaker goes quiet |
| Thinking | Sends the question off and waits for the first sound of the answer. | Speaking, when that sound arrives |
| Speaking | Says the answer, or says what went wrong. | Idle, at the end |

"Stop" goes straight to idle while thinking or speaking. While listening it is
part of the question, as in "Where is the bus stop?". The wake word only counts
while idle.

Each question stands alone. The raven does not remember earlier ones yet.

## Times

| After | What happens |
|---|---|
| 15 s of listening with no end to the question | It gives up |
| 2 s of thinking | One short thinking sound |
| 25 s of thinking | It gives up |
| 25 s without the next piece of an answer it has begun | It gives up |

These are the loop's own limits. A service may give up sooner, and then the raven
says what that service could not do. Over the network, speech to text and text to
speech give up after 1 second without a connection or 8 seconds without an answer
or the next sound (see [the speech protocol](protocol.md)). So "This is taking too
long" is for an AI that is slow, or for steps that are slow together.

Thinking starts when the detector reports the end of the question, about 0.7 s
after the last word.

## Failures

Any failure ends the conversation: the raven drops what it was doing, says one of
these lines, and goes to idle. The lines are recordings kept in the raven, so they
work with no network and no other computer. They are all in `src/familiar/lines.py`.
The [router](router.md) chooses which one fits when no AI answered. The loop can't ask
about photos or private questions yet, so those three are not said yet.

| What happened | What it says |
|---|---|
| The microphone was switched off during the question. The recording is dropped, not sent. | My microphone is off. |
| The question had no end, or no words in it | I didn't catch a question. |
| The microphone or the detector failed | My hearing is not working. |
| Speech to text failed or could not be reached | I can't make out speech right now. |
| An AI was reached, but none gave an answer | I can't get an answer right now. |
| No computer with an AI could be reached | I can't reach any of my computers right now. |
| No home computer could answer a private question | My home computers can't answer that, and I won't ask anyone else. |
| No AI could answer about a photo | I can't tell from here. |
| The same, but an outside service might | I can't tell from here. May I send the photo to a service outside your home? |
| Text to speech failed, even halfway through | I can't find my voice right now. |
| The 25 seconds ran out, whatever it was waiting for | This is taking too long, so I gave up. |

Three cases are special:

- **Hearing stays broken.** The raven says so once, keeps trying quietly, and
  says it again only if it fails after the next wake word.
- **The speaker is broken.** Nothing can be said, so the failure is only logged.
- **The microphone is off while idle, thinking or speaking.** That is not a
  failure. An answer that has begun is finished, but "stop" can't be heard.

The log holds the kind of a failure, never anything that was said.
