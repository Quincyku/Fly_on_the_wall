"""One row per ride, in a table you can open in Excel, Numbers or Google Sheets (a .csv file).

No audio is kept, and none of the riders' words. About what riders said, the table only has:
the level they named, whether they asked for quiet, and how long there were voices.
"""

from __future__ import annotations

import csv
import datetime as dt
import time
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any


@dataclass
class Ride:
    # --- when ---
    day: str = ""                          # 2026-12-14
    weekday: str = ""                      # Mon
    clock: str = ""                        # 10:02:11, when the ride ended
    # --- what the fly was told to do, and what it did ---
    intervention: str = ""                 # what was drawn: nothing, move, music, greeting, fact, funny
    did: str = ""                          # what it really did (differs if it held back or had no line)
    held_back: str = ""                    # why it did less than drawn: "talking", "no level in the answer"...
    trigger: str = ""                      # what started the ride: voice, door, typed
    sound_on_enter: bool = False           # the short sound with the first movement (a variable to test)
    # --- the question and the consent ---
    asked_floor: bool = False              # it asked "Which floor are you going to?"
    answered: bool = False                 # someone said something after the question
    consent: bool = False                  # they named a level
    level: int | None = None               # the level they named
    asked_quiet: bool = False              # "shh", "not now"
    # --- what the fly said ---
    topic: str = ""                        # hello, weather, event, destination, humor
    line: str = ""                         # the fly's own opening line
    line_from: str = ""                    # prepared, template, built in
    line_done_s: float | None = None       # seconds from the start until the line was finished
    # --- what happened next: the outcome ---
    replied: bool = False                  # a voice within the listening time after the line
    reply_after_s: float | None = None     # how soon
    fly_replied: bool = False              # the fly answered back (once)
    reply_failed: str = ""                 # why not: network, timeout, offline
    voices_after: int = 0                  # how many times someone spoke during the ride
    voice_seconds_after: float = 0.0       # for how long in total
    goodbye: bool = False
    # --- the elevator ---
    beeps: int = 0                         # floor beeps heard during the ride: how many floors it passed
    beep_times: str = ""                   # when, in seconds from the start: "5.4;7.7"
    seconds: float = 0.0                   # how long the ride lasted for the fly
    # --- how fresh its facts were ---
    weather_age_s: int | None = None
    events_age_s: int | None = None
    t0: float = field(default_factory=time.monotonic, repr=False)

    def close(self) -> dict[str, Any]:
        now = dt.datetime.now()
        self.day, self.weekday, self.clock = now.strftime("%Y-%m-%d"), now.strftime("%a"), now.strftime("%H:%M:%S")
        self.seconds = round(time.monotonic() - self.t0, 1)
        self.voice_seconds_after = round(self.voice_seconds_after, 1)
        return {c: getattr(self, c) for c in COLUMNS}


COLUMNS = [f.name for f in fields(Ride) if f.name != "t0"]


class RideLog:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        if self.path.exists():                              # a table made by an older version: keep it apart
            with self.path.open(newline="", encoding="utf-8") as f:
                header = next(csv.reader(f), [])
            if header != COLUMNS:
                stamp = dt.datetime.fromtimestamp(self.path.stat().st_mtime).strftime("%Y%m%d_%H%M%S")
                self.path.rename(self.path.with_name(f"{self.path.stem}_until_{stamp}{self.path.suffix}"))

    def write(self, ride: Ride) -> dict[str, Any]:
        row = ride.close()
        new = not self.path.exists()
        with self.path.open("a", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=COLUMNS)
            if new:
                w.writeheader()
            w.writerow({k: ("" if v is None else v) for k, v in row.items()})
        return row

    def read(self) -> list[dict[str, str]]:
        if not self.path.exists():
            return []
        with self.path.open(newline="", encoding="utf-8") as f:
            return list(csv.DictReader(f))
