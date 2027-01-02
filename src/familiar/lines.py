"""The lines the raven says when it has no answer.

They are fixed, so they can be recorded and need no other computer.
"""

from enum import Enum

from familiar.interfaces import Unavailable


class Line(Enum):
    HUM = "Hmm."
    MICROPHONE_OFF = "My microphone is off."
    NOT_HEARD = "I didn't catch a question."
    CANNOT_HEAR = "My hearing is not working."
    CANNOT_UNDERSTAND = "I can't make out speech right now."
    CANNOT_THINK = "I can't get an answer right now."
    ALL_DOWN = "I can't reach any of my computers right now."
    CANT_TELL = "I can't tell from here."
    MAY_PHOTO_LEAVE = (
        "I can't tell from here. May I send the photo to a service outside your home?"
    )
    PRIVATE = "My home computers can't answer that, and I won't ask anyone else."
    CANNOT_SPEAK = "I can't find my voice right now."
    TOO_SLOW = "This is taking too long, so I gave up."


class NoAnswer(Unavailable):
    """No AI gave an answer. Say `line`."""

    def __init__(self, line: Line) -> None:
        super().__init__(line.value)
        self.line = line
