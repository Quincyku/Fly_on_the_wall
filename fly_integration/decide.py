"""The decisions of a ride that do not need the language model.

  draw()        which intervention this ride gets, at random (that is the experiment)
  understand()  what the rider's words mean: a level, "be quiet", or something else
"""

from __future__ import annotations

import random
import re
from dataclasses import dataclass
from typing import Any

SPEAKING = ("greeting", "fact", "funny")       # these ask the floor first
SILENT = ("nothing", "move", "music")          # these never speak

_NUMBER = {
    1: ("1", "one", "first", "lobby", "ground"),
    2: ("2", "two", "second"),
    3: ("3", "three", "third"),
    4: ("4", "four", "fourth"),
    5: ("5", "five", "fifth"),
    6: ("6", "six", "sixth"),
}
# What the speech-to-text often writes when someone says only the number.
_SOUNDS_LIKE = {"won": 1, "to": 2, "too": 2, "tree": 3, "free": 3, "for": 4, "fore": 4, "fife": 5, "sex": 6, "sick": 6}
_QUIET = ("shh", "shhh", "sh", "shush", "hush", "quiet", "be quiet", "not now", "stop", "shut up", "silence",
          "no thanks", "no thank you", "go away", "leave me alone")


@dataclass
class Heard:
    quiet: bool = False          # they asked it to be quiet
    level: int | None = None     # the level they said
    words: int = 0               # how many words (the words themselves are not kept)


def understand(text: str | None, levels: list[int] | None = None) -> Heard:
    """Read the rider's answer. Nothing of the text is kept beyond this."""
    levels = levels or [1, 2, 3, 4, 5, 6]
    t = re.sub(r"[^a-z0-9' ]+", " ", (text or "").lower()).strip()
    words = t.split()
    h = Heard(words=len(words))
    if not words:
        return h
    joined = " ".join(words)
    if any(re.search(rf"\b{re.escape(q)}\b", joined) for q in _QUIET) or joined in ("no", "nope", "no no"):
        h.quiet = True
        return h
    for w in words:                                   # a clear number word wins
        for level, names in _NUMBER.items():
            if w in names and level in levels:
                h.level = level
                return h
    if len(words) <= 2:                               # "tree", "to": only when that is all they said
        for w in words:
            if _SOUNDS_LIKE.get(w) in levels:
                h.level = _SOUNDS_LIKE[w]
                return h
    return h


class Decider:
    def __init__(self, cfg: dict[str, Any], seed: int | None = None, only: str | None = None):
        self.weights = {k: float(v) for k, v in cfg["interventions"].items() if float(v) > 0}
        self.fact_topics = list(cfg["fact_topics"])
        self.rng = random.Random(seed)
        self.only = only
        if only and only not in SPEAKING + SILENT:
            raise ValueError(f"unknown intervention {only!r}: use one of {SPEAKING + SILENT}")

    def draw(self) -> str:
        """The intervention for this ride. Always at random: nothing about the riders changes the odds."""
        if self.only:
            return self.only
        names = list(self.weights)
        return self.rng.choices(names, weights=[self.weights[n] for n in names])[0]

    def fact_topic(self, available: list[str]) -> str | None:
        return self.rng.choice(available) if available else None
