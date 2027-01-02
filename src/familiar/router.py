"""Chooses which AI answers, and what the raven says when none can.

The order, the time limits and the settings are explained in docs/router.md.
"""

import logging
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import Enum
from functools import partial
from threading import Event, Thread
from time import monotonic

from familiar.chat import FreeOpenRouterModel, HomeModel
from familiar.interfaces import LanguageModel, Message, Unavailable
from familiar.protocol import Computer

CHECK_EVERY = 15.0
CHECK_SECONDS = 0.8  # Leaves room to say that everything is down within 1 s
SKIP_SECONDS = 60.0

log = logging.getLogger(__name__)


class Line(Enum):
    """What to say without an answer. Fixed texts, so they can be recorded."""

    SORRY = "Sorry, I can't answer that just now."
    ALL_DOWN = "I can't reach any of my computers right now."
    CANT_TELL = "I can't tell from here."
    MAY_PHOTO_LEAVE = (
        "I can't tell from here. May I send the photo to a service outside your home?"
    )
    PRIVATE = "My home computers can't answer that, and I won't ask anyone else."


class NoAnswer(Unavailable):
    """No route gave an answer. Say `line`."""

    def __init__(self, line: Line) -> None:
        super().__init__(line.value)
        self.line = line


@dataclass(frozen=True, eq=False)
class Place:
    """Somewhere models run. Leave out a model that the place does not have."""

    name: str
    small: LanguageModel | None = None
    large: LanguageModel | None = None
    vision: LanguageModel | None = None

    def check(self) -> None:
        """Check the place through any one of its models."""
        for model in (self.small, self.large, self.vision):
            if model:
                return model.check()
        raise Unavailable(f"{self.name} has no models")


@dataclass(frozen=True)
class _Route:
    place: Place
    size: str  # small, large or vision
    seconds: float

    @property
    def model(self) -> LanguageModel | None:
        return getattr(self.place, self.size)

    @property
    def name(self) -> str:
        return f"{self.place.name}, {self.size} model"


class _Job(Thread):
    """Runs a call on its own thread, so nobody has to wait for a stuck one."""

    def __init__(self, call: Callable[[], object]) -> None:
        super().__init__(daemon=True)
        self._call = call
        self._value: object = None
        self._error: Unavailable | None = None
        self.started = monotonic()
        self.start()

    def run(self) -> None:
        try:
            self._value = self._call()
        except Unavailable as error:
            self._error = error
        except Exception as error:
            # Only the kind of error: its text could hold what was said.
            self._error = Unavailable(f"failed with {type(error).__name__}")

    def result(self, seconds: float) -> object:
        self.join(max(0.0, seconds))
        if self.is_alive():
            raise Unavailable("took too long")
        if self._error:
            raise self._error
        return self._value


class Router(LanguageModel):
    """Asks one route after another. Use it in a `with` block.

    The home computers are checked only inside the block.
    """

    def __init__(
        self,
        server: Place,
        laptop: Place,
        openrouter: Place,
        *,
        laptop_is_stronger: bool = False,
        claude_plan: LanguageModel | None = None,
    ) -> None:
        first, other = (laptop, server) if laptop_is_stronger else (server, laptop)
        claude = Place("Claude plan", large=claude_plan)

        # The steps of one need, with the checks, must fit in about 20 s. The
        # conversation gives up after 25 s, and speech needs some of that.
        def routes(*rows: tuple[Place, str, float]) -> list[_Route]:
            return [route for row in rows if (route := _Route(*row)).model]

        self._quick = routes(
            (server, "small", 3), (laptop, "small", 3), (openrouter, "small", 6)
        )
        self._hard = routes(
            (first, "large", 6),
            (other, "large", 4),
            (openrouter, "large", 4),
            (claude, "large", 5),
        )
        self._photo = routes(
            (first, "vision", 7), (other, "vision", 6), (openrouter, "vision", 6)
        )
        # Nothing outside the home may ever be added to these two.
        self._private = routes((first, "large", 8), (other, "large", 8))
        self._private_photo = routes((first, "vision", 8), (other, "vision", 8))

        self._home = [
            it for it in (server, laptop) if it.small or it.large or it.vision
        ]
        self._ready: dict[Place, bool] = {}  # How the last check went
        self._skip_until: dict[tuple[Place, str], float] = {}
        self._stopped = Event()

    def __enter__(self) -> "Router":
        self._stopped.clear()
        self._check_home()
        self._checker = Thread(target=self._keep_checking, daemon=True)
        self._checker.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._stopped.set()
        self._checker.join()

    def check(self) -> None:
        """Raise Unavailable if no question can be answered now."""
        routes = list(filter(self._worth_trying, self._quick + self._hard))
        checks, by = self._start_checks(routes)
        if not any(self._passed(place, check, by) for place, check in checks.items()):
            raise Unavailable("no route is ready")

    def answer(
        self,
        messages: Sequence[Message],
        *,
        timeout: float,
        photo: bytes | None = None,
        hard: bool = False,
        private: bool = False,
        photo_may_leave_home: bool = False,
    ) -> str:
        """Answer from the first route that can, or raise NoAnswer.

        `timeout` covers all routes together. Set `photo_may_leave_home` only
        after a spoken yes for this photo. A private one never leaves anyway.
        """
        end = monotonic() + timeout
        if photo is not None:
            routes = self._private_photo if private else self._photo
            last_line = Line.CANT_TELL
        else:
            routes = self._hard if hard else self._quick
            routes = self._private if private else routes
            last_line = Line.ALL_DOWN
        if private:
            last_line = Line.PRIVATE

        # A route skipped for a recent failure is not out of reach.
        reached = any(self._skipped(it) and not self._down(it) for it in routes)
        routes = list(filter(self._worth_trying, routes))
        checks, checked_by = self._start_checks(routes)
        for route in routes:
            place = route.place
            if not self._passed(place, checks[place], min(end, checked_by)):
                continue
            reached = True
            outside = route.place not in self._home
            if outside and photo is not None and not photo_may_leave_home:
                raise NoAnswer(Line.MAY_PHOTO_LEAVE)
            left = end - monotonic()
            if left <= 0:
                break
            seconds = min(route.seconds, left)
            ask = partial(route.model.answer, messages, timeout=seconds, photo=photo)
            try:
                answer = _Job(ask).result(seconds)
            except Unavailable as error:
                log.warning("%s: %s", route.name, error)
                # Don't blame a route that the caller gave less than its time.
                if seconds == route.seconds or monotonic() < end:
                    key = (route.place, route.size)
                    self._skip_until[key] = monotonic() + SKIP_SECONDS
            else:
                log.info("%s: answered", route.name)
                return answer
        if last_line is Line.ALL_DOWN and (reached or monotonic() >= end):
            last_line = Line.SORRY
        raise NoAnswer(last_line)

    def _down(self, route: _Route) -> bool:
        return route.place in self._home and not self._ready.get(route.place)

    def _skipped(self, route: _Route) -> bool:
        return monotonic() < self._skip_until.get((route.place, route.size), 0.0)

    def _worth_trying(self, route: _Route) -> bool:
        return not self._down(route) and not self._skipped(route)

    def _start_checks(
        self, routes: Sequence[_Route]
    ) -> tuple[dict[Place, _Job], float]:
        """Check the places of these routes, and say when the checks must be done.

        A computer may have gone to sleep since the last check. All places are
        checked at once, so finding out takes CHECK_SECONDS at most in total.
        """
        checks = {place: _Job(place.check) for place in {it.place for it in routes}}
        return checks, monotonic() + CHECK_SECONDS

    def _passed(self, place: Place, check: _Job, by: float) -> bool:
        """Wait for a check until `by`, and remember how it went."""
        try:
            check.result(by - monotonic())
        except Unavailable as error:
            if by <= monotonic() < check.started + CHECK_SECONDS:
                return False  # The caller's time ran out, so this proves nothing.
            if self._ready.get(place) is not False:
                log.warning("%s is not ready: %s", place.name, error)
            self._ready[place] = False
            return False
        self._ready[place] = True
        return True

    def _check_home(self) -> None:
        checks = [(place, _Job(place.check)) for place in self._home]
        by = monotonic() + CHECK_SECONDS
        for place, check in checks:
            self._passed(place, check, by)

    def _keep_checking(self) -> None:
        due = monotonic() + CHECK_EVERY
        while not self._stopped.wait(max(0.0, due - monotonic())):
            due = monotonic() + CHECK_EVERY
            self._check_home()


def router_from(settings: Mapping[str, str]) -> Router:
    """Build the router from settings such as `os.environ`.

    Raises ValueError for a setting that can't be right, such as a paid model.
    """

    def place(name: str, prefix: str, kind: Callable[[str], LanguageModel]) -> Place:
        models = {
            size: kind(model)
            for size in ("small", "large", "vision")
            if (model := settings.get(f"{prefix}_{size.upper()}_MODEL"))
        }
        return Place(name, **models)

    def computer(name: str, prefix: str) -> Place:
        if not (url := settings.get(f"{prefix}_AI_URL")):
            return Place(name)
        if not (token := settings.get(f"{prefix}_AI_TOKEN")):
            raise ValueError(f"{prefix}_AI_TOKEN is not set")
        try:
            where = Computer(url, token)
        except ValueError as error:
            raise ValueError(
                f"{prefix}_AI_URL or {prefix}_AI_TOKEN: {error}"
            ) from error
        return place(name, prefix, partial(HomeModel, where))

    openrouter = Place("OpenRouter")
    if key := settings.get("OPENROUTER_API_KEY"):
        free = partial(FreeOpenRouterModel, key)
        openrouter = place("OpenRouter", "OPENROUTER", free)

    stronger = settings.get("STRONGER_COMPUTER") or "server"
    if stronger not in ("server", "laptop"):
        raise ValueError("STRONGER_COMPUTER must be server or laptop")
    return Router(
        computer("home server", "SERVER"),
        computer("laptop", "LAPTOP"),
        openrouter,
        laptop_is_stronger=stronger == "laptop",
    )
