"""The weather outside the building, from Open-Meteo (free, no key).

Same request the digital twin makes. A copy is kept on disk with the time it was read.
"""

from __future__ import annotations

import json
import time
import urllib.request
from pathlib import Path
from typing import Any, Callable

URL = ("https://api.open-meteo.com/v1/forecast?latitude=42.3605&longitude=-71.0875"
       "&current=temperature_2m,apparent_temperature,weather_code"
       "&daily=weather_code,precipitation_probability_max&timezone=America%2FNew_York&forecast_days=2")


def _http_get(url: str, timeout: float = 8.0) -> str:
    with urllib.request.urlopen(url, timeout=timeout) as r:
        return r.read().decode("utf-8")


def parse(payload: str) -> dict[str, Any]:
    """Open-Meteo's answer -> the four things the fly uses."""
    j = json.loads(payload)
    code = j["daily"]["weather_code"][1]
    p = j["daily"]["precipitation_probability_max"][1]
    snow = 71 <= code <= 77 or code in (85, 86)
    return {
        "t": round(j["current"]["temperature_2m"]),
        "feels": round(j["current"]["apparent_temperature"]),
        "p": p,
        "tomorrow": ("snow" if snow else "rain") if p >= 50 else "dry",
    }


def text(w: dict[str, Any]) -> str:
    """The same sentence the digital twin gives the fly."""
    tail = "" if w["tomorrow"] == "dry" else f", {w['p']}%"
    return f"{w['t']}°C ({round(w['t'] * 9 / 5 + 32)}°F) outside, feels like {w['feels']}°C. Tomorrow: {w['tomorrow']}{tail}."


class WeatherSource:
    def __init__(self, cache_path: str | Path, every_s: float = 900, stale_s: float = 7200,
                 get: Callable[[str], str] = _http_get):
        self.cache_path, self.every_s, self.stale_s, self.get = Path(cache_path), every_s, stale_s, get
        self.data: dict[str, Any] = {"read_at": 0}
        if self.cache_path.exists():
            try:
                self.data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass

    def refresh(self, force: bool = False, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        if not force and now - float(self.data.get("read_at", 0)) < self.every_s:
            return False
        try:
            self.data = {"read_at": now, **parse(self.get(URL))}
            self.cache_path.write_text(json.dumps(self.data), encoding="utf-8")
            return True
        except Exception as e:  # noqa: BLE001
            print(f"[weather] could not read it: {e!r}")
            return False

    def age(self, now: float | None = None) -> float:
        return (time.time() if now is None else now) - float(self.data.get("read_at", 0))

    def fact(self, now: float | None = None) -> str | None:
        """One sentence, or None if there is no reading or it is too old."""
        if "t" not in self.data or self.age(now) > self.stale_s:
            return None
        return text(self.data)
