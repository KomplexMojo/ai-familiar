import logging
import time
from math import inf
from pathlib import Path
from threading import Event

import pytest
from conversation import PIECE_S, Conversation

from familiar import sim
from familiar.interfaces import SPEAK_PIECE_BYTES, Unavailable
from familiar.lines import Line
from familiar.loop import ConversationLoop, State
from familiar.protocol import Computer, RemoteSpeechToText, RemoteTextToSpeech

IDLE, LISTENING, THINKING, SPEAKING = State
ANSWER = "You said: what are you"
SERVICES = {
    "speech_to_text": Line.CANNOT_UNDERSTAND,
    "language_model": Line.CANNOT_THINK,
    "text_to_speech": Line.CANNOT_SPEAK,
}


@pytest.fixture
def raven():
    return Conversation()


def works_again(raven):
    """Check that the next conversation goes well."""
    raven.speaker.sounds.clear()
    raven.changes = [(raven.clock.now(), raven.loop.state)]
    raven.ask()
    assert raven.said == ANSWER
    assert raven.states == [IDLE, LISTENING, THINKING, SPEAKING, IDLE]
    return True


# When all goes well


def test_a_whole_conversation(raven):
    raven.ask()
    assert raven.states == [IDLE, LISTENING, THINKING, SPEAKING, IDLE]
    assert raven.said == ANSWER
    assert raven.language_model.questions == [["what are you"]]


def test_twenty_conversations_in_a_row(raven):
    for number in range(20):
        raven.speaker.sounds.clear()
        raven.ask(f"what is {number}")
        assert raven.said == f"You said: what is {number}"
        raven.run(1)
    assert raven.states == [IDLE] + [LISTENING, THINKING, SPEAKING, IDLE] * 20
    assert raven.language_model.questions[-1] == ["what is 19"]


def test_it_ignores_talk_without_the_wake_word(raven):
    raven.microphone.say("what a nice day stop it")
    raven.run(60)
    assert raven.states == [IDLE]
    assert raven.speech_to_text.calls == 0


def test_talk_before_the_wake_word_is_left_out(raven):
    raven.microphone.say("what a nice day")
    raven.ask()
    assert raven.language_model.questions == [["what are you"]]


def test_talk_before_the_wake_word_does_not_end_the_question(raven):
    raven.microphone.say("what a nice day raven")
    raven.run_until(LISTENING)
    raven.run(3)
    assert raven.loop.state is LISTENING
    raven.microphone.say("what are you")
    raven.run_until(IDLE)
    assert raven.said == ANSWER


@pytest.mark.parametrize("broken", [False, True])
def test_the_wake_word_counts_just_as_it_finishes(broken):
    first, second = Conversation(), Conversation()
    first.language_model.broken = second.language_model.broken = broken
    first.ask()
    second.microphone.say("raven what are you")
    while second.clock.now() < first.when(IDLE) - PIECE_S * 1.5:
        second.step()
    assert second.loop.state is SPEAKING
    second.microphone.say("raven")
    second.step()
    assert second.loop.state is LISTENING


@pytest.mark.parametrize("question", ["what is a raven", "where is the bus stop"])
def test_a_question_may_hold_the_wake_word_or_stop(raven, question):
    raven.ask(question)
    assert raven.said == f"You said: {question}"


# Waiting


def test_no_thinking_sound_before_2_seconds(raven):
    raven.language_model.delay = 1.6
    raven.ask()
    assert raven.said == ANSWER


@pytest.mark.parametrize("slow", SERVICES)
def test_one_thinking_sound_after_2_seconds(raven, slow):
    getattr(raven, slow).delay = 20
    raven.ask()
    assert raven.said == f"Hmm. {ANSWER}"
    hummed_at = raven.speaker.sounds[0][0]
    assert 2 <= hummed_at - raven.when(THINKING) <= 2 + PIECE_S
    assert raven.when(SPEAKING) - raven.when(THINKING) >= 20


@pytest.mark.parametrize("delay", [26, 40, inf])
@pytest.mark.parametrize("slow", SERVICES)
def test_it_gives_up_at_25_seconds(raven, slow, delay):
    getattr(raven, slow).delay = delay
    raven.ask()
    assert raven.said == f"Hmm. {Line.TOO_SLOW.value}"
    assert 25 <= raven.when(SPEAKING) - raven.when(THINKING) <= 25 + PIECE_S
    assert raven.states == [IDLE, LISTENING, THINKING, SPEAKING, IDLE]
    raven.run(60)
    assert raven.said == f"Hmm. {Line.TOO_SLOW.value}"  # No late answer.
    getattr(raven, slow).delay = 0
    assert works_again(raven)


def test_the_25_seconds_cover_all_services_together(raven):
    for service in SERVICES:
        getattr(raven, service).delay = 10
    raven.ask()
    assert raven.said.endswith(Line.TOO_SLOW.value)
    assert raven.language_model.timeouts == [pytest.approx(15, abs=PIECE_S)]


def model_that_keeps_its_timeout(raven):
    def answer(messages, *, timeout, photo=None):
        if timeout <= 0:
            raise ValueError("the timeout must be positive")
        raven.clock.sleep(timeout)
        raise Unavailable("out of time")

    raven.language_model.answer = answer


@pytest.mark.parametrize("used_before", [0.2, 24.99, 25, 25.05])
def test_a_model_that_runs_out_of_time_was_too_slow(raven, used_before):
    model_that_keeps_its_timeout(raven)
    raven.speech_to_text.delay = used_before
    raven.ask()
    assert raven.said == f"Hmm. {Line.TOO_SLOW.value}"
    assert 25 <= raven.when(SPEAKING) - raven.when(THINKING) <= 25 + PIECE_S


def test_a_model_that_fails_before_the_deadline_was_not_too_slow(raven):
    raven.language_model.broken = True
    raven.language_model.delay = 24
    raven.ask()
    assert raven.said == f"Hmm. {Line.CANNOT_THINK.value}"


def test_a_late_answer_does_not_disturb_the_next_conversation(raven):
    raven.language_model.delay = 30
    raven.ask("first")
    raven.language_model.delay = 10
    raven.speaker.sounds.clear()
    raven.ask("second")
    assert raven.said == "Hmm. You said: second"


# Failures


@pytest.mark.parametrize(("service", "line"), SERVICES.items())
@pytest.mark.parametrize("error", [Unavailable("secret"), ValueError("secret")])
def test_a_failed_service_is_spoken(raven, service, line, error, caplog):
    def fail():
        raise error

    getattr(raven, service)._work = fail
    raven.ask()
    assert raven.said == line.value
    assert raven.states[-2:] == [SPEAKING, IDLE]
    assert type(error).__name__ in caplog.text
    del getattr(raven, service)._work
    assert works_again(raven)


def test_a_voice_lost_halfway_is_spoken(raven):
    raven.language_model.reply = "one two three four"
    raven.text_to_speech.words = raven.text_to_speech.fail_after = 2
    raven.text_to_speech.delay = 1
    raven.ask()
    assert raven.said == f"one two {Line.CANNOT_SPEAK.value}"


def test_a_voice_stuck_halfway_is_given_up(raven):
    raven.language_model.reply = "one two three four"
    raven.text_to_speech.words = 2
    raven.text_to_speech.delay = inf
    raven.ask()
    assert raven.said == f"one two {Line.TOO_SLOW.value}"
    assert raven.states[-1] is IDLE


def test_a_long_answer_is_not_cut_off(raven):
    raven.language_model.reply = "word " * 1000  # 80 seconds
    raven.microphone.say("raven go on")
    raven.run_until(SPEAKING)
    raven.run_until(IDLE, limit=90)
    assert raven.said.split() == ["word"] * 1000


@pytest.mark.parametrize("reply", ["", "  \n"])
def test_an_empty_answer_is_a_failure(raven, reply):
    raven.language_model.reply = reply
    raven.ask()
    assert raven.said == Line.CANNOT_THINK.value


def test_an_answer_without_sound_is_a_failure(raven):
    raven.text_to_speech.speak = lambda text: iter([])
    raven.ask()
    assert raven.said == Line.CANNOT_SPEAK.value


def test_a_question_without_words_is_a_failure(raven):
    raven.speech_to_text.transcribe = lambda pieces: " "
    raven.ask()
    assert raven.said == Line.NOT_HEARD.value
    assert raven.language_model.questions == []


@pytest.mark.parametrize("words", ["raven", "raven " + "word " * 1000])
def test_it_stops_listening_after_15_seconds(raven, words):
    raven.microphone.say(words)
    raven.run_until(LISTENING)
    raven.run_until(SPEAKING)
    assert 15 <= raven.when(SPEAKING) - raven.when(LISTENING) <= 15 + PIECE_S
    raven.run_until(IDLE)
    assert raven.said == Line.NOT_HEARD.value
    assert raven.speech_to_text.calls == 0


def test_a_broken_speaker_still_returns_to_idle(raven):
    raven.speaker.broken = True
    raven.ask()
    assert raven.said == ""
    raven.speaker.broken = False
    assert works_again(raven)


def test_a_speaker_that_breaks_on_the_thinking_sound(raven):
    raven.language_model.delay = 10
    raven.microphone.say("raven what are you")
    raven.run_until(THINKING)
    raven.speaker.broken = True
    raven.run_until(IDLE, limit=5)
    raven.speaker.broken = False
    raven.language_model.delay = 0
    assert works_again(raven)


@pytest.mark.parametrize("part", ["microphone", "detector"])
@pytest.mark.parametrize("state", State)
def test_broken_hearing_is_spoken_once(raven, part, state):
    raven.language_model.delay = 1
    if state is not IDLE:
        raven.microphone.say("raven what are you")
        raven.run_until(state)
    raven.speaker.sounds.clear()
    getattr(raven, part).broken = True
    raven.run(60)
    assert raven.said == Line.CANNOT_HEAR.value
    assert raven.loop.state is IDLE

    getattr(raven, part).broken = False
    raven.microphone._pieces.clear()
    raven.detector.reset()
    assert works_again(raven)
    getattr(raven, part).broken = True
    raven.run(5)
    assert raven.said == f"{ANSWER} {Line.CANNOT_HEAR.value}"


def test_hearing_that_comes_and_goes_is_spoken_once(raven):
    for _ in range(20):
        raven.microphone.broken = not raven.microphone.broken
        raven.run(0.5)
    assert raven.said == Line.CANNOT_HEAR.value


def test_what_was_said_is_not_logged(raven, caplog):
    caplog.set_level(logging.DEBUG)
    for service in (raven.text_to_speech, raven.language_model, raven.speech_to_text):
        service.broken = True
        raven.ask("my secret")
    assert "Unavailable" in caplog.text
    assert "secret" not in caplog.text


# Mute


def test_a_muted_microphone_does_not_wake_it(raven):
    raven.microphone.muted = True
    raven.microphone.say("raven what are you")
    raven.run(60)
    assert raven.states == [IDLE]
    assert raven.said == ""
    raven.microphone.muted = False
    assert works_again(raven)


def test_muting_during_a_question_drops_it(raven):
    raven.microphone.say("raven what are you")
    raven.run_until(LISTENING)
    raven.step()
    raven.microphone.muted = True
    raven.step()
    assert raven.loop.state is SPEAKING
    raven.run_until(IDLE)
    assert raven.said == Line.MICROPHONE_OFF.value
    assert raven.speech_to_text.calls == 0
    raven.microphone.muted = False
    assert works_again(raven)


@pytest.mark.parametrize("state", [THINKING, SPEAKING])
def test_muting_after_a_question_lets_it_answer(raven, state):
    raven.microphone.say("raven what are you")
    raven.run_until(state)
    raven.microphone.muted = True
    raven.run_until(IDLE)
    assert raven.said == ANSWER


# Stop


def test_stop_while_speaking_goes_quiet_at_once(raven):
    raven.language_model.reply = "word " * 100
    raven.microphone.say("raven go on")
    raven.run_until(SPEAKING)
    raven.run(1)
    raven.microphone.say("stop")
    raven.step()
    assert raven.loop.state is IDLE
    stopped_at = raven.clock.now()
    raven.run(30)
    assert raven.speaker.sounds[-1][0] < stopped_at
    raven.language_model.reply = None
    assert works_again(raven)


def test_stop_while_it_says_what_went_wrong(raven):
    raven.language_model.broken = True
    raven.microphone.say("raven what are you")
    raven.run_until(SPEAKING)
    raven.microphone.say("stop")
    raven.step()
    assert raven.loop.state is IDLE
    raven.run(5)
    assert raven.said != Line.CANNOT_THINK.value


@pytest.mark.parametrize("slow", SERVICES)
def test_stop_while_thinking_drops_the_question(raven, slow):
    getattr(raven, slow).delay = 5
    raven.microphone.say("raven what are you")
    raven.run_until(THINKING)
    raven.microphone.say("stop")
    raven.step()
    assert raven.loop.state is IDLE
    raven.run(30)
    assert raven.said == ""
    if slow == "speech_to_text":
        assert raven.language_model.questions == []


def test_stop_frees_a_full_speaker():
    """In real time, with a speaker that has no room until it is stopped."""

    class FullSpeaker(sim.SimSpeaker):
        def __init__(self):
            super().__init__()
            self.full, self.stopped = Event(), Event()

        def play(self, piece):
            self.full.set()
            assert self.stopped.wait(10)
            super().play(piece)

        def stop(self):
            super().stop()
            self.stopped.set()

    microphone, speaker = sim.SimMicrophone(), FullSpeaker()
    loop = ConversationLoop(
        microphone=microphone,
        detector=sim.SimSpeechDetector(),
        speaker=speaker,
        speech_to_text=sim.SimSpeechToText(),
        language_model=sim.SimLanguageModel(),
        text_to_speech=sim.SimTextToSpeech(),
        recordings=sim.recordings(),
    )
    microphone.say("raven what are you")
    end = time.monotonic() + 10
    while not speaker.full.is_set():
        assert time.monotonic() < end
        loop.step()
    microphone.say("stop")
    loop.step()
    assert loop.state is IDLE
    time.sleep(0.1)
    assert speaker.queue == speaker.played == []


# Over the network


def remote(computer):
    return Conversation(
        speech_to_text=RemoteSpeechToText(computer),
        text_to_speech=RemoteTextToSpeech(computer),
    )


def test_a_conversation_over_the_network():
    with sim.SimComputer() as computer:
        assert works_again(remote(computer))


def test_the_network_goes_and_comes_back():
    with sim.SimComputer() as computer:
        raven = remote(computer)
        raven.ask()
    raven.speaker.sounds.clear()
    raven.ask()
    assert raven.said == Line.CANNOT_UNDERSTAND.value
    with sim.SimComputer() as computer:
        raven.speech_to_text.computer = raven.text_to_speech.computer = computer
        assert works_again(raven)


def test_the_network_goes_while_it_thinks():
    with sim.SimComputer() as computer:
        raven = remote(computer)
        raven.language_model.delay = 1
        raven.microphone.say("raven what are you")
        raven.run_until(THINKING)
        raven.run(0.5)
    raven.run_until(IDLE)
    assert raven.said == Line.CANNOT_SPEAK.value


def test_the_network_goes_while_it_speaks():
    class Cut(sim.SimTextToSpeech):
        def speak(self, text):
            yield from list(super().speak(text))[:2]
            raise Unavailable

    with sim.SimComputer(text_to_speech=Cut()) as computer:
        raven = remote(computer)
        raven.ask()
    assert raven.said.endswith(Line.CANNOT_SPEAK.value)
    assert raven.states[-2:] == [SPEAKING, IDLE]


def test_a_computer_that_does_not_answer():
    """The network gives up by itself, before the loop does."""
    done = Event()

    class Stuck(sim.SimSpeechToText):
        def transcribe(self, pieces):
            done.wait(10)
            return super().transcribe(pieces)

    with sim.SimComputer(speech_to_text=Stuck()) as computer:
        raven = remote(Computer(computer.url, computer.token, reply_timeout=0.1))
        raven.ask()
        done.set()
    assert raven.said == Line.CANNOT_UNDERSTAND.value


def test_a_computer_that_does_not_know_the_raven():
    with sim.SimComputer() as computer:
        raven = remote(Computer(computer.url, "wrong"))
        raven.ask()
    assert raven.said == Line.CANNOT_UNDERSTAND.value


# Recorded lines


@pytest.mark.parametrize("line", Line)
def test_every_line_needs_a_recording(line):
    parts = dict.fromkeys(
        (
            "microphone",
            "detector",
            "speaker",
            "speech_to_text",
            "language_model",
            "text_to_speech",
        )
    )
    with pytest.raises(ValueError, match=line.name):
        ConversationLoop(**parts, recordings=sim.recordings() | {line: []})


def test_simulated_recordings_fit_the_speaker():
    for pieces in sim.recordings().values():
        assert {len(piece) for piece in pieces} == {SPEAK_PIECE_BYTES}


def test_every_failure_is_written_down():
    text = (Path(__file__).parents[1] / "docs" / "conversation.md").read_text()
    for line in set(Line) - {Line.HUM}:
        assert f"| {line.value} |" in text
