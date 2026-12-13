import socket
import sys
import threading
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))   # the folder that holds fly_integration
from fly_integration import timing_budget as tb  # noqa: E402
from fly_integration.tools import net_probe as npb  # noqa: E402


class Probe(unittest.TestCase):
    def test_reaches_a_server_that_is_there(self):
        srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(5)
        port = srv.getsockname()[1]

        def accept_one():
            conn, _ = srv.accept()
            conn.close()
        t = threading.Thread(target=accept_one, daemon=True); t.start()
        ok, ms, err = npb.probe("127.0.0.1", port, 1.0, tls=False)
        t.join(2); srv.close()
        self.assertTrue(ok); self.assertEqual(err, ""); self.assertLess(ms, 1000)

    def test_reports_a_server_that_is_not_there(self):
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        ok, ms, err = npb.probe("127.0.0.1", port, 0.5, tls=False)
        self.assertFalse(ok); self.assertTrue(err)

    def test_summary_finds_the_longest_gap(self):
        rows = [{"t": float(i), "ok": o, "ms": 80.0 if o else 2000.0} for i, o in enumerate([1, 1, 0, 0, 0, 1, 0, 1])]
        s = npb.summarize(rows)
        self.assertEqual((s["tries"], s["worked"]), (8, 4))
        self.assertEqual(s["longest_gap_s"], 4.0)       # tries at 2, 3 and 4 s failed, the last one took 2 s
        self.assertEqual(s["median_ms"], 80)

    def test_summary_with_nothing(self):
        self.assertEqual(npb.summarize([])["share"], 0.0)


class Budget(unittest.TestCase):
    def test_question_and_answer_cost(self):
        # "Which floor are you going to?" (6 words) + the answer + the silence that ends it
        self.assertAlmostEqual(tb.say(6) + tb.RIDER_ANSWERS + tb.END_OF_SPEECH, 4.32, places=2)

    def test_a_shorter_line_is_what_buys_time(self):
        live18 = tb.opening_done("live", 18)
        prep18 = tb.opening_done("prepared", 18)
        prep12 = tb.opening_done("prepared", 12)
        self.assertAlmostEqual(live18, 11.78, places=2)
        self.assertAlmostEqual(prep18, 11.28, places=2)
        self.assertAlmostEqual(prep12, 9.36, places=2)
        self.assertLess(live18 - prep18, prep18 - prep12)   # preparing saves 0.5 s, six words fewer saves 1.9 s

    def test_one_floor_only_fits_the_short_prepared_line(self):
        rows = {r["case"]: r for r in tb.table()}
        self.assertFalse(rows["live, 18 words (how the code works today, with our prompt)"]["fits"][1])
        self.assertTrue(rows["prepared, 12 words"]["fits"][1])
        self.assertFalse(rows["prepared, 12 words"]["time_for_a_reply"][2])


if __name__ == "__main__":
    unittest.main()
