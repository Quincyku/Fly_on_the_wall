"""What the fly knows: the building, and the things that change.

  the building    building.json, the directory of the lobby, by level. Kept in memory.
  lab events      read from the public events page, in the background.
  weather         read from Open-Meteo, in the background.
  foodcam         not connected yet (see sources/foodcam.py).

Nothing here is read during a ride. A ride only asks `facts()` and gets what was
already read, with nothing that is too old.
"""

from __future__ import annotations

import datetime as dt
import json
import threading
import time
from pathlib import Path
from typing import Any

from .sources.events import EventsSource, fact_line, is_long
from .sources.foodcam import FoodcamSource
from .sources.weather import WeatherSource

HERE = Path(__file__).resolve().parent


class Building:
    """The directory by level."""

    def __init__(self, path: str | Path = HERE / "building.json"):
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        self.levels: dict[int, dict[str, Any]] = {int(l["level"]): l for l in data["levels"]}

    def name(self, level: int) -> str:
        return self.levels[level]["name"]

    def groups(self, level: int) -> list[str]:
        """Every group or place on a level, in the order of the directory."""
        return [w for room in self.levels[level]["rooms"] for w in room["who"]]

    def on(self, level: int) -> str:
        """One line, as the digital twin writes it: '333 Future Sketches, Opera of the Future; 344 ...'."""
        parts = []
        for room in self.levels[level]["rooms"]:
            who = ", ".join(room["who"])
            parts.append(f"{room['room']} {who}" if room.get("room") else who)
        return "; ".join(parts)


class Context:
    def __init__(self, cfg: dict[str, Any], state_dir: Path, offline: bool = False):
        s = cfg["sources"]
        self.offline = offline
        self.building = Building()
        self.events = EventsSource(cache_path=state_dir / "events_cache.json")
        self.weather = WeatherSource(state_dir / "weather_cache.json", s["weather_every"], s["weather_stale"])
        self.foodcam = FoodcamSource(state_dir / "foodcam.json", s["foodcam_fresh"])
        self._stop = threading.Event()

    # -- background reading -------------------------------------------------

    def start(self) -> None:
        if not self.offline:
            threading.Thread(target=self._loop, name="context", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        while not self._stop.is_set():
            self.weather.refresh()      # each one decides by itself whether it is time
            self.events.refresh()
            self._stop.wait(60)

    # -- what a ride asks ---------------------------------------------------

    def event(self, now: float | None = None) -> dict[str, Any] | None:
        """Today's event in the building if there is one, else the next one. Long programmes are skipped."""
        day = dt.date.fromtimestamp(now) if now else dt.date.today()
        today = [e for e in self.events.today(day, now) if not is_long(e)]
        return today[0] if today else self.events.next(day, now)

    def available_topics(self, wanted: list[str], now: float | None = None) -> list[str]:
        """Which of the fact topics the fly can really open with right now."""
        have = {"destination": True, "weather": self.weather.fact(now) is not None,
                "event": self.event(now) is not None, "foodcam": self.foodcam.fact(now) is not None}
        return [t for t in wanted if have.get(t)]

    def facts(self, dest: int, now: float | None = None) -> str:
        """Everything the fly knows for this ride, as the short list the prompt is given."""
        t = dt.datetime.fromtimestamp(now) if now else dt.datetime.now()
        ev = self.event(now)
        lines = [
            f"time: {t:%A} {t.day} {t:%B}, {t:%H:%M}",
            f"elevator: going to level {dest} ({self.building.name(dest)})",
            f"on level {dest}: {self.building.on(dest)}",
            f"weather: {self.weather.fact(now) or 'not available'}",
            f"in the lab: {fact_line(ev, t.date()) if ev else 'nothing listed'}",
        ]
        food = self.foodcam.fact(now)
        if food:
            lines.append(f"foodcam: {food}")
        return "\n".join(lines)

    def ages(self, now: float | None = None) -> dict[str, int | None]:
        """How old each reading is, in seconds, for the ride log."""
        now = time.time() if now is None else now
        ev_read = float(self.events.data.get("read_at", 0))
        return {"weather_s": round(self.weather.age(now)) if "t" in self.weather.data else None,
                "events_s": round(now - ev_read) if ev_read else None}
