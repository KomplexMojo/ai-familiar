import time
from threading import Event

import pytest
from fake_ai import KEY, FakeAI

from familiar import chat, router
from familiar.interfaces import Message, Unavailable
from familiar.lines import Line, NoAnswer
from familiar.router import Place, Router, router_from
from familiar.sim import SimLanguageModel

QUESTION = [Message("user", "What is a raven?")]
PHOTO = b"\xff\xd8 pretend \xff\xd9"
SIZES = ("small", "large", "vision")
HOME = ("server", "laptop")


class Model(SimLanguageModel):
    """Notes each call. `asleep` makes it hang, as a sleeping computer does."""

    def __init__(self, name, calls, delay=0.0):
        self.name = name
        self.delay = delay
        self.calls = calls
        self.asleep = False
        self.checks = 0
        self.awake = Event()

    def _work(self):
        if self.asleep:
            self.awake.wait(30)
        super()._work()

    def check(self):
        self.checks += 1
        super().check()

    def answer(self, messages, *, timeout, photo=None):
        self.calls.append((self.name, timeout))
        super().answer(messages, timeout=timeout, photo=photo)
        return self.name


class World:
    """Two computers, OpenRouter and the Claude plan, all pretend."""

    def __init__(self, **options):
        self.calls = []
        self.models = {
            f"{place} {size}": Model(f"{place} {size}", self.calls)
            for place in (*HOME, "openrouter")
            for size in SIZES
        }
        self.places = [
            Place(place, **{size: self[f"{place} {size}"] for size in SIZES})
            for place in (*HOME, "openrouter")
        ]
        self.router = Router(*self.places, **options)

    def __getitem__(self, name):
        return self.models[name]

    def set(self, what, value, *places):
        for name, model in self.models.items():
            if name.split()[0] in places:
                setattr(model, what, value)

    def ask(self, **options):
        options.setdefault("timeout", 100)
        return self.router.answer(QUESTION, **options)

    def fails(self, **options):
        with pytest.raises(NoAnswer) as caught:
            self.ask(**options)
        return caught.value.line


@pytest.fixture
def world():
    made = World()
    with made.router:
        yield made
    for model in made.models.values():
        model.awake.set()


@pytest.fixture
def clock(monkeypatch):
    """Lets a test move the router's clock forward."""

    class Clock:
        ahead = 0.0

        def __call__(self):
            return time.monotonic() + self.ahead

    made = Clock()
    monkeypatch.setattr(router, "monotonic", made)
    return made


# The table


@pytest.mark.parametrize(
    ("options", "calls", "line"),
    [
        (
            {},
            [("server small", 3), ("laptop small", 3), ("openrouter small", 6)],
            Line.CANNOT_THINK,
        ),
        (
            {"hard": True},
            [("server large", 6), ("laptop large", 4), ("openrouter large", 4)],
            Line.CANNOT_THINK,
        ),
        (
            {"photo": PHOTO, "photo_may_leave_home": True},
            [("server vision", 7), ("laptop vision", 6), ("openrouter vision", 6)],
            Line.CANT_TELL,
        ),
        (
            {"photo": PHOTO},
            [("server vision", 7), ("laptop vision", 6)],
            Line.MAY_PHOTO_LEAVE,
        ),
        ({"private": True}, [("server large", 8), ("laptop large", 8)], Line.PRIVATE),
        (
            {"private": True, "photo": PHOTO, "photo_may_leave_home": True},
            [("server vision", 8), ("laptop vision", 8)],
            Line.PRIVATE,
        ),
    ],
)
def test_slow_replies_follow_the_table_to_its_end(world, options, calls, line):
    world.set("delay", 60, *HOME, "openrouter")
    assert world.fails(**options) is line
    assert world.calls == calls


def test_the_first_route_that_answers_is_the_last_one_asked(world):
    assert world.ask() == "server small"
    assert world.calls == [("server small", 3)]


def test_the_stronger_computer_goes_first_except_for_quick_questions():
    world = World(laptop_is_stronger=True)
    with world.router:
        assert world.ask() == "server small"
        assert world.ask(hard=True) == "laptop large"
        assert world.ask(photo=PHOTO) == "laptop vision"
        assert world.ask(private=True) == "laptop large"


def test_the_claude_plan_comes_last_and_only_for_harder_questions():
    calls = []
    world = World(claude_plan=Model("claude", calls))
    world.set("broken", True, *HOME, "openrouter")
    with world.router:
        assert world.fails() is Line.ALL_DOWN
        assert world.fails(private=True) is Line.PRIVATE
        assert world.fails(photo=PHOTO, photo_may_leave_home=True) is Line.CANT_TELL
        assert calls == []
        assert world.ask(hard=True) == "claude"
        assert calls == [("claude", 5)]


@pytest.mark.parametrize(
    "options",
    [
        {},
        {"hard": True},
        {"photo": PHOTO, "photo_may_leave_home": True},
        {"private": True},
        {"private": True, "photo": PHOTO},
    ],
)
def test_every_step_fits_in_what_the_loop_can_give(options):
    world = World()
    world.router = Router(
        *world.places, claude_plan=Model("claude plan", world.calls, delay=60)
    )
    world.set("delay", 60, *HOME, "openrouter")
    with world.router:
        world.fails(**options)
    # The loop gives up after 25 s. Turning speech into text and the answer into
    # its first sound needs some of that.
    assert sum(it[1] for it in world.calls) + router.CHECK_SECONDS <= 20


def test_the_callers_time_limit_covers_all_routes(world):
    world["server small"].delay = 60
    world.ask(timeout=5)
    assert world.calls[0] == ("server small", 3)
    assert world.calls[1][1] == 3
    world.calls.clear()
    world.ask(timeout=2)
    assert world.calls[0][1] <= 2


def test_a_model_that_ignores_its_time_limit_is_left_behind(world):
    stuck = Event()
    world["server small"].answer = lambda *_, **__: stuck.wait(30)
    started = time.monotonic()
    assert world.fails(timeout=0.3) is Line.CANNOT_THINK
    assert time.monotonic() - started < 1
    stuck.set()


def test_a_route_cut_short_by_the_caller_is_not_skipped(world):
    answer = world["server small"].answer
    stuck = Event()
    world["server small"].answer = lambda *_, **__: stuck.wait(30)
    world.fails(timeout=0.2)
    world["server small"].answer = answer
    assert world.ask() == "server small"
    stuck.set()


def test_a_route_that_breaks_while_time_is_short_is_still_skipped(world):
    def fail(*_, **__):
        raise Unavailable("broken")

    world["server small"].answer = fail
    assert world.ask(timeout=2) == "laptop small"
    del world["server small"].answer
    assert world.ask() == "laptop small"


def test_a_check_cut_short_by_the_caller_says_nothing_about_the_computer(world):
    world.set("asleep", True, *HOME, "openrouter")
    assert world.fails(timeout=0.05) is Line.CANNOT_THINK
    world.set("asleep", False, *HOME, "openrouter")
    assert world.ask() == "server small"


# Sleep and health checks


def test_a_computer_known_to_sleep_is_not_waited_for(monkeypatch):
    world = World()
    world.set("asleep", True, "server")
    monkeypatch.setattr(router, "CHECK_SECONDS", 0.1)
    with world.router:
        monkeypatch.setattr(router, "CHECK_SECONDS", 20)
        started = time.monotonic()
        assert world.ask() == "laptop small"
        assert time.monotonic() - started < 1
    for model in world.models.values():
        model.awake.set()


def test_a_computer_that_just_fell_asleep_is_never_asked(world):
    world.set("asleep", True, "server")
    started = time.monotonic()
    assert world.ask() == "laptop small"
    assert time.monotonic() - started < 1
    assert world.calls == [("laptop small", 3)]


@pytest.mark.parametrize("how", ["asleep", "broken"])
@pytest.mark.parametrize(
    ("options", "line"),
    [
        ({}, Line.ALL_DOWN),
        ({"hard": True}, Line.ALL_DOWN),
        ({"photo": PHOTO}, Line.CANT_TELL),
        ({"private": True}, Line.PRIVATE),
    ],
)
def test_everything_down_is_reported_within_a_second(world, how, options, line):
    world.set(how, True, *HOME, "openrouter")
    started = time.monotonic()
    assert world.fails(**options) is line
    assert time.monotonic() - started < 1
    assert world.calls == []


def test_home_computers_are_checked_again_and_again(monkeypatch):
    assert router.CHECK_EVERY == 15
    monkeypatch.setattr(router, "CHECK_EVERY", 0.02)
    world = World()
    world.set("broken", True, *HOME)
    with world.router:
        assert world.ask() == "openrouter small"
        outside_checks = world["openrouter small"].checks
        world.set("broken", False, *HOME)
        before = world["laptop small"].checks
        deadline = time.monotonic() + 5
        while world["laptop small"].checks < before + 3:
            assert time.monotonic() < deadline
            time.sleep(0.01)
        assert world.ask() == "server small"
        # Only questions make the raven look for OpenRouter.
        assert world["openrouter small"].checks == outside_checks + 1
    after = world["laptop small"].checks
    time.sleep(0.1)
    assert world["laptop small"].checks == after


def test_a_computer_that_is_never_ready_is_logged_once(monkeypatch, caplog):
    monkeypatch.setattr(router, "CHECK_EVERY", 0.02)
    calls = []
    server = Place("server", small=Model("server small", calls))
    server.small.broken = True
    with Router(server, Place("laptop"), Place("openrouter")):
        deadline = time.monotonic() + 5
        while server.small.checks < 4:
            assert time.monotonic() < deadline
            time.sleep(0.01)
    assert caplog.text.count("server is not ready") == 1
    assert "laptop" not in caplog.text  # It has no models, so there is none.


def test_routes_skipped_for_a_recent_failure_are_not_called_unreachable(world):
    world.set("delay", 60, *HOME, "openrouter")
    assert world.fails() is Line.CANNOT_THINK
    world.calls.clear()
    assert world.fails() is Line.CANNOT_THINK
    assert world.calls == []


def test_a_failed_route_is_skipped_for_60_seconds(world, clock):
    world["server small"].delay = 60
    assert world.ask() == "laptop small"
    world["server small"].delay = 0
    world.calls.clear()
    clock.ahead = 59
    assert world.ask() == "laptop small"
    assert world.ask(hard=True) == "server large"  # Another route
    assert world.calls == [("laptop small", 3), ("server large", 6)]
    clock.ahead = 61
    assert world.ask() == "server small"


def test_an_unexpected_error_moves_on_and_its_text_is_not_logged(world, caplog):
    def fail(*_, **__):
        raise RuntimeError("what was said")

    world["server small"].answer = fail
    assert world.ask() == "laptop small"
    assert "RuntimeError" in caplog.text
    assert "what was said" not in caplog.text


def test_check(world):
    world.router.check()
    world.set("asleep", True, *HOME)
    world.router.check()
    world.set("asleep", True, "openrouter")
    started = time.monotonic()
    with pytest.raises(Unavailable):
        world.router.check()
    assert time.monotonic() - started < 1


def test_check_counts_places_with_only_a_large_model():
    server = Place("server", large=Model("server large", []))
    with Router(server, Place("laptop"), Place("openrouter")) as made:
        made.check()


# Photos and private questions


def test_a_yes_lets_this_photo_leave_but_not_the_next(world):
    world.set("broken", True, *HOME)
    assert world.fails(photo=PHOTO) is Line.MAY_PHOTO_LEAVE
    assert world.calls == []
    assert world.ask(photo=PHOTO, photo_may_leave_home=True) == "openrouter vision"
    world.calls.clear()
    assert world.fails(photo=PHOTO) is Line.MAY_PHOTO_LEAVE
    assert world.calls == []


def test_it_does_not_ask_for_a_yes_when_openrouter_cannot_help(world):
    world.set("broken", True, *HOME, "openrouter")
    assert world.fails(photo=PHOTO) is Line.CANT_TELL


@pytest.mark.parametrize("photo", [None, PHOTO])
def test_a_private_question_does_not_even_look_for_openrouter(world, photo):
    world.set("broken", True, *HOME)
    line = world.fails(private=True, photo=photo, photo_may_leave_home=True)
    assert line is Line.PRIVATE
    assert sum(world[f"openrouter {size}"].checks for size in SIZES) == 0


# Settings


def settings(server, laptop):
    return {
        "SERVER_AI_URL": server.url,
        "SERVER_AI_TOKEN": "server-token",
        "SERVER_SMALL_MODEL": "small:3b",
        "LAPTOP_AI_URL": laptop.url,
        "LAPTOP_AI_TOKEN": "laptop-token",
        "LAPTOP_SMALL_MODEL": "small:1b",
        "LAPTOP_LARGE_MODEL": "large:8b",
        "OPENROUTER_API_KEY": KEY,
        "OPENROUTER_SMALL_MODEL": "maker/small:free",
        "OPENROUTER_LARGE_MODEL": "maker/large:free",
        "OPENROUTER_VISION_MODEL": "maker/vision:free",
        "STRONGER_COMPUTER": "laptop",
    }


def asked(fake):
    return [body["model"] for _, _, body in fake.requests if body]


def test_the_whole_chain_over_real_connections(monkeypatch):
    with FakeAI() as server, FakeAI() as laptop, FakeAI() as openrouter:
        monkeypatch.setattr(chat, "OPENROUTER_URL", openrouter.url)
        with router_from(settings(server, laptop)) as made:
            server.status = 500
            assert made.answer(QUESTION, timeout=20) == "Nevermore."
            assert (asked(server), asked(laptop)) == (["small:3b"], ["small:1b"])
            assert openrouter.requests == []
            laptop.status = 500
            assert made.answer(QUESTION, timeout=20, hard=True) == "Nevermore."
            assert asked(laptop) == ["small:1b", "large:8b"]
            assert asked(openrouter) == ["maker/large:free"]
            keys = {it[1]["Authorization"] for it in openrouter.requests}
            assert keys == {f"Bearer {KEY}"}
            # The free limit is reached, and both computers are being skipped.
            openrouter.status = 429
            with pytest.raises(NoAnswer) as caught:
                made.answer(QUESTION, timeout=20)
            assert caught.value.line is Line.CANNOT_THINK


def test_a_photo_stays_home_over_real_connections(monkeypatch):
    with FakeAI() as server, FakeAI() as laptop, FakeAI() as openrouter:
        monkeypatch.setattr(chat, "OPENROUTER_URL", openrouter.url)
        with router_from(settings(server, laptop)) as made:
            with pytest.raises(NoAnswer) as caught:
                made.answer(QUESTION, timeout=20, photo=PHOTO)
            assert caught.value.line is Line.MAY_PHOTO_LEAVE
            assert openrouter.requests == []
            made.answer(QUESTION, timeout=20, photo=PHOTO, photo_may_leave_home=True)
            assert asked(openrouter) == ["maker/vision:free"]


@pytest.mark.parametrize("size", ["SMALL", "LARGE", "VISION"])
def test_a_paid_model_in_the_settings_stops_the_raven_from_starting(size):
    with pytest.raises(ValueError, match="not a free"):
        router_from({"OPENROUTER_API_KEY": KEY, f"OPENROUTER_{size}_MODEL": "a/paid"})


def test_a_missing_token_is_named():
    with pytest.raises(ValueError, match="LAPTOP_AI_TOKEN"):
        router_from({"LAPTOP_AI_URL": "http://127.0.0.1"})


def test_a_wrong_address_is_named():
    with pytest.raises(ValueError, match="SERVER_AI_URL"):
        router_from({"SERVER_AI_URL": "nonsense", "SERVER_AI_TOKEN": KEY})


def test_without_a_key_openrouter_is_not_used(monkeypatch):
    with FakeAI() as openrouter:
        monkeypatch.setattr(chat, "OPENROUTER_URL", openrouter.url)
        with router_from({"OPENROUTER_SMALL_MODEL": "maker/small:free"}) as made:
            with pytest.raises(NoAnswer) as caught:
                made.answer(QUESTION, timeout=20)
    assert caught.value.line is Line.ALL_DOWN


def test_the_stronger_computer_must_be_one_of_the_two():
    with pytest.raises(ValueError, match="STRONGER_COMPUTER"):
        router_from({"STRONGER_COMPUTER": "desktop"})
