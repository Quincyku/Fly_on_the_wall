"""Read the public events of the MIT Media Lab, so the fly knows what is on today.

Source: https://www.media.mit.edu/events/?filter=upcoming  (public page, no login).
The list gives title, date and time. The room is only on each event's own page,
so a new event costs one extra request, once; after that it comes from the cache.
The site's robots.txt allows /events/ and asks for 10 seconds between requests,
so the first read takes about a minute. It runs in the background, never during a ride.

Only the Python standard library is used, so it runs on the Pi as it is.

Try it (on a laptop or on the Pi, with internet):
    python sources/events.py --check          # reads the site and prints what it understood
    python sources/events.py --json events.json

In code:
    from sources.events import EventsSource
    src = EventsSource(cache_path="events_cache.json")
    src.refresh()                      # call from a background thread, every 30 minutes
    src.today()                        # list of events happening today, short ones first
    src.next()                         # the next event after today, or None
"""

from __future__ import annotations

import datetime as dt
import json
import re
import sys
import time
import urllib.request
from html.parser import HTMLParser
from pathlib import Path
from typing import Any, Callable

BASE = "https://www.media.mit.edu"
LIST_URL = BASE + "/events/?filter=upcoming"
USER_AGENT = "fly-on-the-wall (MIT Media Lab class project; reads the public events page twice an hour)"
REFRESH_EVERY_S = 30 * 60      # how often to read the list
CRAWL_DELAY_S = 10             # the site's robots.txt asks for 10 seconds between requests
STALE_AFTER_S = 26 * 60 * 60   # older than this: the fly does not mention events at all
LONG_EVENT_DAYS = 7            # exhibitions and programmes that run for weeks are not "today's event"

_VOID = {"br", "img", "hr", "input", "meta", "link", "source", "wbr"}
_EVENT_HREF = re.compile(r"/events/([^/?#]+)/")
_ROOM = re.compile(r"\b(E1[45])\s*-\s*(\d{3})\b")


def _clean(text: str) -> str:
    """Collapse spaces and drop the dash and the 'ET' the site adds around dates and times."""
    t = re.sub(r"\s+", " ", text).strip()
    t = re.sub(r"\s*(—|–|-|&mdash;)\s*$", "", t)
    t = re.sub(r"\s*\bET\b\s*$", "", t)
    return t.strip()


def _iso_date(text: str) -> str | None:
    """'December 17, 2026' -> '2026-12-17'."""
    t = _clean(text)
    if not t:
        return None
    try:
        return dt.datetime.strptime(t, "%B %d, %Y").date().isoformat()
    except ValueError:
        return None


def _hhmm(text: str) -> str | None:
    """'4:00pm' -> '16:00'."""
    t = _clean(text).replace(" ", "").lower()
    if not t:
        return None
    for fmt in ("%I:%M%p", "%I%p"):
        try:
            return dt.datetime.strptime(t, fmt).strftime("%H:%M")
        except ValueError:
            pass
    return None


class _ListParser(HTMLParser):
    """Pulls each event out of the list page, using the site's own class names."""

    FIELDS = {
        "module-title": "title",
        "event-start-date": "start_date",
        "event-end-date": "end_date",
        "event-start-time": "start_time",
        "event-end-time": "end_time",
    }

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.events: list[dict[str, str]] = []
        self.cur: dict[str, str] | None = None
        self.field: str | None = None
        self.depth = 0
        self.buf: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if self.field:                      # inside a field: only count nesting
            if tag not in _VOID:
                self.depth += 1
            return
        if tag == "a":
            m = _EVENT_HREF.fullmatch(a.get("href") or "")
            if m:                           # a link to an event starts a new event
                self.cur = {"slug": m.group(1), "url": BASE + (a.get("href") or "")}
                self.events.append(self.cur)
                return
        if self.cur is None:
            return
        for c in (a.get("class") or "").split():
            if c in self.FIELDS and self.FIELDS[c] not in self.cur:
                self.field, self.depth, self.buf = self.FIELDS[c], 1, []
                return

    def handle_endtag(self, tag: str) -> None:
        if not self.field:
            return
        self.depth -= 1
        if self.depth <= 0 and self.cur is not None:
            self.cur[self.field] = "".join(self.buf)
            self.field = None

    def handle_data(self, data: str) -> None:
        if self.field:
            self.buf.append(data)


class _PlaceParser(HTMLParser):
    """Reads the first line of the first 'event-location' block on an event's page."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.inside = False
        self.depth = 0
        self.buf: list[str] = []
        self.place: str | None = None

    def _finish(self) -> None:
        text = re.sub(r"\s+", " ", "".join(self.buf)).strip()
        if text and self.place is None:
            self.place = text
            self.inside = False

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if self.place is not None:
            return
        if self.inside:
            if tag == "br":
                self._finish()              # the street address comes after the line break
            elif tag not in _VOID:
                self.depth += 1
            return
        if "event-location" in (dict(attrs).get("class") or "").split():
            self.inside, self.depth, self.buf = True, 1, []

    def handle_endtag(self, tag: str) -> None:
        if not self.inside:
            return
        if tag == "div":
            self._finish()                  # the first inner block that has text is the place
        self.depth -= 1
        if self.depth <= 0:
            self.inside = False

    def handle_data(self, data: str) -> None:
        if self.inside:
            self.buf.append(data)


def parse_list(html: str) -> list[dict[str, Any]]:
    """The events page -> a list of events (no rooms yet)."""
    p = _ListParser()
    p.feed(html)
    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for e in p.events:
        date = _iso_date(e.get("start_date", ""))
        title = re.sub(r"\s+", " ", e.get("title", "")).strip()
        if not title or not date or e["slug"] in seen:
            continue                        # a link that was not an event card
        seen.add(e["slug"])
        out.append({
            "slug": e["slug"],
            "title": title,
            "date": date,
            "end_date": _iso_date(e.get("end_date", "")) or date,
            "start": _hhmm(e.get("start_time", "")),
            "end": _hhmm(e.get("end_time", "")),
            "url": e["url"],
        })
    return out


def parse_place(html: str) -> dict[str, Any]:
    """An event's own page -> where it is. Room and level only if it is in E14 or E15."""
    p = _PlaceParser()
    p.feed(html)
    place = p.place
    room = level = None
    if place:
        m = _ROOM.search(place)
        if m:
            room = f"{m.group(1)}-{m.group(2)}"
            level = int(m.group(2)[0])
    return {"place": place, "room": room, "level": level}


def _http_get(url: str, timeout: float = 10.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read().decode("utf-8", errors="replace")


class EventsSource:
    """Keeps a copy of the events on disk, so a ride never waits for the network."""

    def __init__(self, cache_path: str | Path = "events_cache.json", get: Callable[[str], str] = _http_get,
                 wait: Callable[[float], None] = time.sleep):
        self.cache_path = Path(cache_path)
        self.get = get
        self.wait = wait                # tests pass a function that does not really wait
        self.data: dict[str, Any] = {"read_at": 0, "events": []}
        if self.cache_path.exists():
            try:
                self.data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                pass

    # -- reading the site ---------------------------------------------------

    def refresh(self, force: bool = False, now: float | None = None) -> bool:
        """Read the list if it is time. Returns True if the copy on disk was updated.

        Never raises: with no network the old copy stays, and `is_stale()` says so.
        """
        now = time.time() if now is None else now
        if not force and now - float(self.data.get("read_at", 0)) < REFRESH_EVERY_S:
            return False
        try:
            events = parse_list(self.get(LIST_URL))
        except Exception as e:  # noqa: BLE001  network down, site changed...
            print(f"[events] could not read the list: {e!r}")
            return False
        if not events:
            print("[events] the page had no events I could read: keeping the old copy")
            return False
        known = {e["slug"]: e for e in self.data.get("events", [])}
        for e in events:
            old = known.get(e["slug"])
            if old and "place" in old:      # already asked for this event's room
                e.update({k: old.get(k) for k in ("place", "room", "level")})
                continue
            try:
                self.wait(CRAWL_DELAY_S)    # be polite: one request every 10 seconds
                e.update(parse_place(self.get(e["url"])))
            except Exception as err:  # noqa: BLE001
                print(f"[events] no room for {e['slug']}: {err!r}")   # try again next time
        self.data = {"read_at": now, "source": LIST_URL, "events": events}
        try:
            self.cache_path.write_text(json.dumps(self.data, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError as e:
            print(f"[events] could not save the copy: {e!r}")
        return True

    # -- what the fly asks --------------------------------------------------

    def is_stale(self, now: float | None = None) -> bool:
        now = time.time() if now is None else now
        return now - float(self.data.get("read_at", 0)) > STALE_AFTER_S

    def today(self, day: dt.date | None = None, now: float | None = None) -> list[dict[str, Any]]:
        """Events happening on `day`, one-day events first. Empty if the copy is too old."""
        if self.is_stale(now):
            return []
        d = (day or dt.date.today()).isoformat()
        on = [e for e in self.data["events"] if e["date"] <= d <= e["end_date"]]
        return sorted(on, key=lambda e: (is_long(e), e["start"] or "99:99"))

    def next(self, day: dt.date | None = None, now: float | None = None) -> dict[str, Any] | None:
        """The next event that starts after `day`."""
        if self.is_stale(now):
            return None
        d = (day or dt.date.today()).isoformat()
        later = sorted((e for e in self.data["events"] if e["date"] > d), key=lambda e: (e["date"], e["start"] or ""))
        return later[0] if later else None


def is_long(e: dict[str, Any]) -> bool:
    """True for exhibitions and programmes that run for more than a week."""
    a, b = dt.date.fromisoformat(e["date"]), dt.date.fromisoformat(e["end_date"])
    return (b - a).days > LONG_EVENT_DAYS


def fact_line(e: dict[str, Any], day: dt.date | None = None) -> str:
    """One event as one short line for the prompt, in the same form the model page uses."""
    d = (day or dt.date.today()).isoformat()
    when = "today" if e["date"] <= d <= e["end_date"] else "on " + e["date"]
    parts = [when, e["start"] or "", e["title"]]
    line = " ".join(p for p in parts if p)
    if e.get("room"):
        line += f", {e['room']} (level {e['level']})"
    return line


def main(argv: list[str]) -> int:
    src = EventsSource(cache_path="events_cache.json")
    print("reading the events page (new events take 10 seconds each, the site asks for that)...")
    if not src.refresh(force=True):
        print("Nothing read. Is there internet? Has the site changed?")
        return 1
    if "--json" in argv:
        out = argv[argv.index("--json") + 1]
        Path(out).write_text(json.dumps(src.data["events"], ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"saved {len(src.data['events'])} events to {out}")
        return 0
    print(f"{len(src.data['events'])} events read from {LIST_URL}\n")
    for e in src.data["events"]:
        span = e["date"] if e["end_date"] == e["date"] else f"{e['date']} to {e['end_date']}"
        print(f"  {span:24} {e['start'] or '--:--'}  {(e.get('room') or '-'):8} {e['title'][:70]}")
        if e.get("place") and not e.get("room"):
            print(f"  {'':24}        place: {e['place'][:70]}")
    t, n = src.today(), src.next()
    print("\ntoday:", [fact_line(e) for e in t] or "nothing listed")
    print("next: ", fact_line(n) if n else "nothing listed")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
