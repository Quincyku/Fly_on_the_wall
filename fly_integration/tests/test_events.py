"""Run with:  python -m unittest discover -s fly_integration/tests -t .   (from the folder that holds fly_integration)"""
import datetime as dt
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # the folder that holds fly_integration
from fly_integration.sources import events as ev  # noqa: E402

FIX = Path(__file__).parent / "fixtures"
read = lambda name: (FIX / name).read_text(encoding="utf-8")  # noqa: E731


class ListPage(unittest.TestCase):
    def setUp(self):
        self.events = ev.parse_list(read("events_list.html"))
        self.by = {e["slug"]: e for e in self.events}

    def test_finds_the_five_cards_once_each(self):
        self.assertEqual(len(self.events), 5)   # cards with a picture have two links to the same event

    def test_one_day_event_with_start_and_end(self):
        e = self.by["aha-seminar-grace-liu"]
        self.assertEqual((e["date"], e["end_date"], e["start"], e["end"]), ("2026-12-17", "2026-12-17", "16:00", "17:00"))

    def test_start_time_only(self):
        e = self.by["lennart-justen-dissertation-defense"]
        self.assertEqual((e["start"], e["end"]), ("10:00", None))
        self.assertEqual(e["title"], "Lennart Justen Dissertation Defense")

    def test_range_without_times(self):
        e = self.by["every-building-on-the-manhattan-grid"]
        self.assertEqual((e["date"], e["end_date"], e["start"]), ("2026-11-18", "2026-12-19", None))
        self.assertTrue(ev.is_long(e))

    def test_title_with_ampersand_and_url(self):
        e = self.by["mit-bootcamps-mit-sud-ventures-online-fall-2026-in-person-mit-in-january-11-15-2027"]
        self.assertIn("Fall 2026 & In-Person", e["title"])
        self.assertTrue(e["url"].startswith("https://www.media.mit.edu/events/mit-bootcamps"))

    def test_a_page_that_changed_gives_nothing_instead_of_garbage(self):
        self.assertEqual(ev.parse_list("<html><body><a href='/events/'>Events</a><p>redesigned</p></body></html>"), [])


class EventPage(unittest.TestCase):
    def test_room_in_the_building(self):
        self.assertEqual(ev.parse_place(read("event_lennart.html")),
                         {"place": "MIT Media Lab, E14 - 633", "room": "E14-633", "level": 6})

    def test_room_with_a_name_after_it(self):
        p = ev.parse_place(read("event_kickoff.html"))
        self.assertEqual((p["room"], p["level"]), ("E14-674", 6))

    def test_outside_the_building_has_a_place_but_no_room(self):
        p = ev.parse_place(read("event_manhattan.html"))
        self.assertEqual(p["room"], None)
        self.assertTrue(p["place"].startswith("MIT Wiesner Student Art Gallery"))
        self.assertEqual(ev.parse_place(read("event_bootcamp.html"))["place"], "Online & Cambridge, MA")

    def test_no_location_at_all(self):
        self.assertEqual(ev.parse_place(read("event_aha.html")), {"place": None, "room": None, "level": None})


class Source(unittest.TestCase):
    PAGES = {"lennart-justen-dissertation-defense": "event_lennart.html", "the-choose-to-be-human-kickoff": "event_kickoff.html",
             "every-building-on-the-manhattan-grid": "event_manhattan.html", "aha-seminar-grace-liu": "event_aha.html"}

    def make(self, tmp, fail=False):
        self.calls = []

        def get(url):
            self.calls.append(url)
            if fail:
                raise OSError("no network")
            if url == ev.LIST_URL:
                return read("events_list.html")
            for slug, f in self.PAGES.items():
                if slug in url:
                    return read(f)
            return read("event_bootcamp.html")
        self.waits = []
        return ev.EventsSource(cache_path=Path(tmp) / "c.json", get=get, wait=self.waits.append)

    def test_today_next_and_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = self.make(tmp)
            now = dt.datetime(2026, 12, 17, 9, 0).timestamp()
            self.assertTrue(s.refresh(now=now))
            self.assertEqual(len(self.calls), 6)                       # the list + five event pages
            self.assertEqual(self.waits, [10] * 5)                     # ten seconds before each event page
            today = s.today(dt.date(2026, 12, 17), now=now)
            self.assertEqual([e["slug"] for e in today][:2], ["lennart-justen-dissertation-defense", "aha-seminar-grace-liu"])
            self.assertTrue(all(ev.is_long(e) for e in today[2:]))     # the exhibitions come last
            self.assertEqual(ev.fact_line(today[0], dt.date(2026, 12, 17)),
                             "today 10:00 Lennart Justen Dissertation Defense, E14-633 (level 6)")
            self.assertEqual(s.next(dt.date(2026, 12, 17), now=now)["slug"], "the-choose-to-be-human-kickoff")
            self.assertFalse(s.refresh(now=now + 60))                  # too soon: no request
            self.assertTrue(s.refresh(now=now + 31 * 60))
            self.assertEqual(len(self.calls), 6 + 1)                   # rooms came from the cache
            s2 = self.make(tmp, fail=True)                             # a restart with no network
            self.assertFalse(s2.refresh(force=True, now=now + 3600))
            self.assertEqual(len(s2.today(dt.date(2026, 12, 17), now=now + 3600)), 4)
            self.assertEqual(s2.today(dt.date(2026, 12, 19), now=now + 27 * 3600), [])   # copy too old: say nothing

    def test_no_network_and_no_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            s = self.make(tmp, fail=True)
            self.assertFalse(s.refresh(force=True))
            self.assertEqual(s.today(), [])
            self.assertIsNone(s.next())


if __name__ == "__main__":
    unittest.main()
