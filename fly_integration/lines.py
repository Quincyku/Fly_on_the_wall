"""What the fly says: the opening line of a ride, and its one reply.

Three places a line can come from, in this order:

  prepared   written by the language model ahead of time, while nobody was in the cabin,
             with the facts of that moment, and already voiced. No waiting during the ride.
  template   built here from the same facts, with no language model. Plainer, but it
             works with no network and no key.
  built in   a few fixed lines, for a greeting and for something funny.

The prompt is the one used in the synthetic trials of the digital twin (fly-elevator.html),
shortened to `line.max_words`.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import threading
import time
from pathlib import Path
from typing import Any, Callable

from .context import Context

# What each topic asks the model for. Same wording as the synthetic trials.
SAY = {
    "hello": "a plain greeting, with no fact about the building, the weather or the riders.",
    "weather": "the weather above.",
    "event": "the lab event above.",
    "destination": "the level they are going to and what is on it.",
    "humor": "something light and funny about riding this elevator. No facts needed.",
}

# Built in. The funny one is the example on the project page.
BUILT_IN = {
    "hello": ["Good {part}.", "Hello there.", "Hi. Nice to have company."],
    "humor": ["Damn. You look like you always refill the Brita!"],
}

LLMCall = Callable[[str, int, float], str]            # (prompt, max_tokens, timeout) -> text
Voice = Callable[[str], list[tuple[str, Any, int]]]   # text -> [(sentence, audio, sample_rate)]


def opening_prompt(topic: str, facts: str, max_words: int) -> str:
    return (
        "You write the single opening line of a small robotic fly that sits on a panel on the wall of an elevator "
        "in a university research lab. It is curious, a bit nosy, warm, never salesy. "
        f"At most {max_words} words in total, spoken English, no emoji, no stage directions.\n\n"
        "What it knows right now, and all it knows:\n" + facts + "\nriders in the cabin: unknown, at least one\n\n"
        "Open with: " + SAY[topic] + "\n"
        "Address: whoever is in the cabin.\n"
        "Start with a greeting word, then the fact, as an observation. Not as a question.\n"
        "State only facts from the list above. Never invent a room, a person, an event or the weather. "
        "If the fact you were asked to open with is not available, open with a plain greeting.\n\n"
        'Return JSON only: {"line":"..."}'
    )


def reply_prompt(facts: str, line: str, heard: str, max_words: int) -> str:
    return (
        "You are a small robotic fly on a panel on the wall of an elevator in a university research lab. "
        "Curious, a bit nosy, warm, never salesy.\n\n"
        "What you know right now, and all you know:\n" + facts + "\n\n"
        f'You opened with: "{line}"\nThe rider answered: "{heard}"\n\n'
        f"Reply once: one short sentence, at most {max_words} words, spoken English, no emoji, no stage directions. "
        "Do not ask a question: you will not speak again on this ride. "
        "State only facts from the list above. Never invent a room, a person, an event or the weather.\n\n"
        'Return JSON only: {"line":"..."}'
    )


def read_line(answer: str, max_words: int) -> str | None:
    """Take the line out of the model's answer. None if it is not usable."""
    m = re.search(r"\{.*\}", answer or "", flags=re.S)
    try:
        line = str(json.loads(m.group(0))["line"]) if m else ""
    except (ValueError, KeyError, TypeError):
        return None
    line = re.sub(r"\s+", " ", line).strip().strip('"')
    if not line or len(line.split()) > max_words + 2 or re.search(r"[*_#\[\]{}<>]", line):
        return None
    return line


def _clock(hhmm: str | None) -> str:
    """'16:00' -> '4 pm', '08:30' -> '8:30 am'."""
    if not hhmm:
        return ""
    h, m = (int(x) for x in hhmm.split(":"))
    return f"{(h - 1) % 12 + 1}{'' if m == 0 else f':{m:02d}'} {'am' if h < 12 else 'pm'}"


class Lines:
    def __init__(self, cfg: dict[str, Any], ctx: Context, state_dir: Path,
                 llm: LLMCall | None = None, voice: Voice | None = None):
        self.cfg, self.ctx, self.llm = cfg, ctx, llm
        self.voice = voice or (lambda text: [(text, None, 16000)])
        self.max_words = int(cfg["line"]["max_words"])
        self.levels = [int(x) for x in cfg["levels"]]
        self.no_repeat = bool(cfg["line"]["no_repeat_same_day"])
        self.used_path = state_dir / "used_lines.json"
        self.prepared: dict[tuple[str, int], list[dict[str, Any]]] = {}   # (topic, level or 0) -> lines
        self.busy = threading.Event()        # set while a ride is on: do not prepare now
        self._stop = threading.Event()
        self._rotate = 0

    # -- do not open the same way twice on the same day -----------------------

    def _used_today(self) -> set[str]:
        try:
            d = json.loads(self.used_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return set()
        return set(d.get("lines", [])) if d.get("day") == dt.date.today().isoformat() else set()

    def mark_used(self, text: str) -> None:
        used = self._used_today() | {text}
        try:
            self.used_path.write_text(json.dumps({"day": dt.date.today().isoformat(), "lines": sorted(used)}), encoding="utf-8")
        except OSError:
            pass

    def _fresh(self, text: str) -> bool:
        return not self.no_repeat or text not in self._used_today()

    # -- lines built here, with no language model ----------------------------

    def template(self, topic: str, level: int, now: float | None = None) -> list[str]:
        """Candidate lines for a topic, built from the facts. May be empty."""
        ctx = self.ctx
        if topic == "hello":
            hour = dt.datetime.fromtimestamp(now).hour if now else dt.datetime.now().hour
            part = "morning" if hour < 12 else "afternoon" if hour < 18 else "evening"
            return [l.format(part=part) for l in BUILT_IN["hello"]]
        if topic == "humor":
            return list(BUILT_IN["humor"])
        if topic == "destination":
            groups = [g for g in ctx.building.groups(level) if "." not in g and ":" not in g]
            out = []
            for i in range(len(groups)):                      # start from a different group each time
                g = groups[(i + self._rotate) % len(groups)]
                h = groups[(i + 1 + self._rotate) % len(groups)]
                two = f"Hello. Level {level} is home to {g} and {h}."
                one = f"Hello. Level {level} is home to {g}."
                out.append(two if len(groups) > 1 and len(two.split()) <= self.max_words else one)
            self._rotate += 1
            return out
        if topic == "weather":
            w = ctx.weather.data if ctx.weather.fact(now) else None
            if not w:
                return []
            f = round(w["t"] * 9 / 5 + 32)
            tail = "" if w["tomorrow"] == "dry" else f", and {w['tomorrow']} tomorrow"
            return [f"Hello. It is {f} degrees outside{tail}."]
        if topic == "event":
            e = ctx.event(now)
            if not e:
                return []
            day = dt.date.fromtimestamp(now) if now else dt.date.today()
            today = e["date"] <= day.isoformat() <= e["end_date"]
            when = "today" if today else "on " + dt.date.fromisoformat(e["date"]).strftime("%A")
            at = f" at {_clock(e['start'])}" if e.get("start") else ""
            where = f" on level {e['level']}" if e.get("level") else ""
            full = f"Hi. {when.capitalize()}{at}{where}: {e['title']}."
            short = f"Hi. There is a lab event {when}{at}{where}."
            return [full if len(full.split()) <= self.max_words else short]
        return []

    # -- lines written ahead by the language model ---------------------------

    def start(self) -> None:
        if self.llm and self.cfg["line"]["prepare"]:
            threading.Thread(target=self._loop, name="lines", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        every = float(self.cfg["line"]["prepare_every"])
        while not self._stop.is_set():
            made = self.prepare_all()
            print(f"[lines] {made} lines written and voiced ahead")
            self._stop.wait(every if made else 60)      # nothing made (no network?): try again in a minute

    def _wanted(self) -> list[tuple[str, int, int]]:
        """(topic, level, how many) to have ready."""
        want = [("hello", 0, 2), ("humor", 0, 3)]
        for t in self.ctx.available_topics(["weather", "event"]):
            want.append((t, 0, 1))
        want += [("destination", lv, 1) for lv in self.levels]
        return want

    def prepare_all(self) -> int:
        made = 0
        for topic, level, n in self._wanted():
            fresh: list[dict[str, Any]] = []
            for _ in range(n):
                while self.busy.is_set() and not self._stop.is_set():
                    time.sleep(0.5)                       # a ride is on: wait
                if self._stop.is_set():
                    return made
                text = self.write(topic, level or self.levels[0])
                if text and all(text != f["text"] for f in fresh):
                    fresh.append({"text": text, "parts": self.voice(text), "made_at": time.time()})
                    made += 1
            if fresh:
                self.prepared[(topic, level)] = fresh    # the old ones stay until there are new ones
        return made

    def write(self, topic: str, level: int, timeout: float = 15.0) -> str | None:
        """One line from the language model. None if it fails or the line is not usable."""
        if not self.llm:
            return None
        try:
            return read_line(self.llm(opening_prompt(topic, self.ctx.facts(level), self.max_words), 80, timeout), self.max_words)
        except Exception as e:  # noqa: BLE001  network, key, rate limit...
            print(f"[lines] could not write a line about {topic}: {type(e).__name__}")
            return None

    # -- what a ride asks ----------------------------------------------------

    def pick(self, topic: str, level: int, now: float | None = None) -> tuple[str, list, str] | None:
        """(text, voiced parts, where it came from) for this topic, or None if there is nothing unused."""
        stale = float(self.cfg["sources"]["weather_stale"])
        for p in self.prepared.get((topic, level if topic == "destination" else 0), []):
            too_old = topic in ("weather", "event") and time.time() - p["made_at"] > stale
            if not too_old and self._fresh(p["text"]):
                return p["text"], p["parts"], "prepared"
        for text in self.template(topic, level, now):
            if self._fresh(text):
                return text, self.voice(text), "built in" if topic in ("hello", "humor") else "template"
        return None

    def reply(self, level: int, line: str, heard: str) -> tuple[str | None, str]:
        """The fly's one reply, written live. Returns (text or None, why not)."""
        if not self.llm:
            return None, "offline"
        c = self.cfg["line"]
        try:
            ans = self.llm(reply_prompt(self.ctx.facts(level), line, heard, int(c["reply_max_words"])), 80, float(c["reply_timeout"]))
        except Exception as e:  # noqa: BLE001
            name = type(e).__name__
            return None, "timeout" if "Timeout" in name else "network"
        text = read_line(ans, int(c["reply_max_words"]))
        return (text, "") if text else (None, "unusable")
