"""The ride, checked against the real Fly on the Wall code (typing mode, no servos, no network).

These run only from inside Fly on the Wall's folder (they need its main.py). Elsewhere they are skipped.
    python -m unittest discover -s fly_integration/tests -t .
"""
import argparse
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import numpy as np  # noqa: E402

from fly_integration import decide, sounds  # noqa: E402
from fly_integration import elevator_sounds as es  # noqa: E402
from fly_integration.context import Context  # noqa: E402
from fly_integration.lines import Lines, opening_prompt, read_line, reply_prompt  # noqa: E402

try:
    from fly_integration import ride as R
    HAVE_FLY = True
except SystemExit:
    HAVE_FLY = False

CFG = None


def rcfg(**over):
    import yaml
    c = yaml.safe_load((Path(__file__).resolve().parents[1] / "ride_config.yaml").read_text(encoding="utf-8"))
    for k, v in over.items():
        a, b = k.split("__")
        c[a][b] = v
    return c


class Understand(unittest.TestCase):
    def test_levels(self):
        for said, level in [("three", 3), ("Three.", 3), ("the third floor please", 3), ("I'm going to four", 4), ("6", 6),
                            ("Level two", 2), ("lobby", 1), ("tree", 3), ("to", 2), ("Five, thanks", 5)]:
            self.assertEqual(decide.understand(said).level, level, said)

    def test_not_a_level(self):
        for said in ["", None, "I don't know", "going to lunch for a bit", "seven", "what?"]:
            self.assertIsNone(decide.understand(said).level, said)

    def test_quiet(self):
        for said in ["shh", "Shhh!", "not now", "please be quiet", "no", "no thanks", "stop"]:
            self.assertTrue(decide.understand(said).quiet, said)
        for said in ["three", "nothing much", "I know"]:
            self.assertFalse(decide.understand(said).quiet, said)

    def test_draw_uses_every_intervention_and_respects_zero(self):
        d = decide.Decider(rcfg(), seed=3)
        self.assertEqual({d.draw() for _ in range(300)}, {"nothing", "move", "music", "greeting", "fact", "funny"})
        d = decide.Decider(rcfg(interventions__music=0, interventions__nothing=0), seed=3)
        self.assertEqual({d.draw() for _ in range(300)}, {"move", "greeting", "fact", "funny"})
        self.assertRaises(ValueError, decide.Decider, rcfg(), None, "dance")


class LinesAndContext(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.state = Path(self.tmp.name)
        self.ctx = Context(rcfg(), self.state, offline=True)

    def tearDown(self):
        self.tmp.cleanup()

    def with_weather(self, age_s=60):
        import time
        self.ctx.weather.data = {"read_at": time.time() - age_s, "t": 4, "feels": 1, "p": 70, "tomorrow": "rain"}

    def test_facts_say_only_what_is_known(self):
        f = self.ctx.facts(3)
        self.assertIn("on level 3: 333 Future Sketches, Opera of the Future", f)
        self.assertIn("weather: not available", f)
        self.assertIn("in the lab: nothing listed", f)
        self.assertNotIn("foodcam", f)
        self.assertEqual(self.ctx.available_topics(["weather", "event", "destination"]), ["destination"])

    def test_weather_is_used_only_while_fresh(self):
        self.with_weather()
        self.assertIn("4°C (39°F) outside", self.ctx.facts(2))
        self.assertIn("weather", self.ctx.available_topics(["weather", "destination"]))
        self.with_weather(age_s=3 * 3600)
        self.assertIn("weather: not available", self.ctx.facts(2))

    def test_foodcam_only_ten_minutes(self):
        import time
        self.ctx.foodcam.mark_now()
        self.assertIn("foodcam: food was put out at the foodcam just now", self.ctx.facts(3))
        self.assertIsNone(self.ctx.foodcam.fact(now=time.time() + 11 * 60))

    def test_templates_fit_the_word_limit(self):
        self.with_weather()
        L = Lines(rcfg(), self.ctx, self.state)
        for level in range(1, 7):
            for line in L.template("destination", level):
                self.assertLessEqual(len(line.split()), 12, line)
                self.assertTrue(line.startswith(f"Hello. Level {level} is home to "), line)
        self.assertEqual(L.template("weather", 3), ["Hello. It is 39 degrees outside, and rain tomorrow."])
        self.assertEqual(L.template("event", 3), [])

    def test_event_template(self):
        import datetime as dt
        import time
        today = dt.date.today().isoformat()
        self.ctx.events.data = {"read_at": time.time(), "events": [
            {"slug": "a", "title": "A Dissertation Defense", "date": today, "end_date": today, "start": "10:00", "end": None,
             "url": "u", "place": "MIT Media Lab, E14 - 633", "room": "E14-633", "level": 6}]}
        L = Lines(rcfg(), self.ctx, self.state)
        self.assertEqual(L.template("event", 3), ["Hi. Today at 10 am on level 6: A Dissertation Defense."])
        self.assertIn("in the lab: today 10:00 A Dissertation Defense, E14-633 (level 6)", self.ctx.facts(3))

    def test_same_line_not_twice_the_same_day(self):
        L = Lines(rcfg(), self.ctx, self.state)
        first = L.pick("humor", 3)
        self.assertEqual(first[2], "built in")
        L.mark_used(first[0])
        self.assertIsNone(L.pick("humor", 3))
        a = L.pick("destination", 3)[0]
        L.mark_used(a)
        self.assertNotEqual(L.pick("destination", 3)[0], a)

    def test_prompts_and_reading_the_answer(self):
        p = opening_prompt("weather", self.ctx.facts(3), 12)
        self.assertIn("At most 12 words", p)
        self.assertIn("Open with: the weather above.", p)
        self.assertIn("Never invent a room", p)
        self.assertIn("Do not ask a question", reply_prompt("facts", "Hello.", "oh hi", 12))
        self.assertEqual(read_line('Sure: {"line": "Hello. Cold out there."}', 12), "Hello. Cold out there.")
        self.assertIsNone(read_line("Hello there", 12))
        self.assertIsNone(read_line('{"line": "' + "word " * 20 + '"}', 12))
        self.assertIsNone(read_line('{"line": "*buzzes* Hello"}', 12))

    def test_lines_written_ahead_are_used_first(self):
        asked = []

        def llm(prompt, max_tokens, timeout):
            asked.append(prompt)
            return json.dumps({"line": f"Hello. Prepared line number {len(asked)}."})
        L = Lines(rcfg(), self.ctx, self.state, llm=llm)
        made = L.prepare_all()
        self.assertEqual(made, 2 + 3 + 6)           # 2 greetings, 3 funny, one per level. No weather, no event.
        text, parts, where = L.pick("destination", 4)
        self.assertEqual(where, "prepared")
        self.assertTrue(any("going to level 4" in p and "Open with: the level they are going to" in p for p in asked))

    def test_no_network_falls_back_to_templates(self):
        def llm(prompt, max_tokens, timeout):
            raise ConnectionError("no network")
        L = Lines(rcfg(), self.ctx, self.state, llm=llm)
        self.assertEqual(L.prepare_all(), 0)
        self.assertEqual(L.pick("destination", 2)[2], "template")
        self.assertEqual(L.reply(2, "Hello.", "hi"), (None, "network"))


class Sounds(unittest.TestCase):
    def test_music_and_chirp(self):
        audio, sr = sounds.elevator_music(3.0)
        self.assertEqual(str(audio.dtype), "int16")
        self.assertAlmostEqual(len(audio) / sr, 3.0, delta=0.8)
        self.assertLess(abs(int(audio.max())), 20000)      # not loud enough to clip
        self.assertGreater(len(sounds.chirp()[0]), 1000)


@unittest.skipUnless(HAVE_FLY, "needs Fly on the Wall's main.py in the folder the tests are run from")
class TheRide(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from config import PROJECT_DIR, load_config
        cls.cfg = load_config(PROJECT_DIR / "config.yaml")

    def make(self, only, hears=(), talking=0.0, rest=(0, 0.0, ""), llm=None, **over):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        args = argparse.Namespace(no_servos=True, text=True, push_to_talk=False, speaker=None, offline=llm is None, only=only, seed=1)
        fly = R.RideFly(self.cfg, args, rcfg(**over), state_dir=Path(self.tmp.name))
        self.addCleanup(fly.shutdown)
        fly.servos.print_hz = 0
        fly.ears = R.ScriptEars(list(hears), talking=talking, rest=rest)
        if llm:
            fly.lines.llm = llm
        self.said, self.played, self.noticed = [], [], []
        fly.say = lambda parts: self.said.append(" ".join(p[0] for p in parts))
        fly.play = lambda audio, sr, label: self.played.append(label)
        fly.notice = lambda ride: self.noticed.append(1)
        return fly

    def ride(self, fly):
        return fly.one_ride(fly.ears.wait_for_riders())

    def test_fact_with_a_level_is_consent_and_one_line(self):
        fly = self.make("fact", hears=["three"])
        d = self.ride(fly)
        self.assertEqual(self.said[0], "Which floor are you going to?")
        self.assertEqual(len(self.said), 2)
        self.assertEqual((d["asked_floor"], d["answered"], d["consent"], d["level"]), (True, True, True, 3))
        self.assertEqual((d["topic"], d["line_from"], d["replied"]), ("destination", "template", False))
        self.assertEqual(self.said[1], d["line"])
        row = fly.log.read()[0]                                   # the table on disk, as a spreadsheet would read it
        self.assertEqual((row["line"], row["level"], row["consent"], row["intervention"]), (d["line"], "3", "True", "fact"))
        self.assertEqual(fly.log.path.suffix, ".csv")

    def test_nobody_answers_the_question(self):
        d = self.ride(self.make("greeting", hears=[None]))
        self.assertEqual(self.said, ["Which floor are you going to?"])
        self.assertEqual((d["answered"], d["consent"], d["line"]), (False, False, ""))

    def test_shh_silences_it(self):
        d = self.ride(self.make("funny", hears=["shh"]))
        self.assertEqual(len(self.said), 1)
        self.assertEqual((d["asked_quiet"], d["consent"], d["line"]), (True, False, ""))

    def test_an_answer_that_is_not_a_level_is_not_consent(self):
        d = self.ride(self.make("fact", hears=["I don't know"]))
        self.assertEqual(len(self.said), 1)
        self.assertEqual((d["answered"], d["consent"], d["held_back"]), (True, False, "no level in the answer"))

    def test_silent_interventions_never_speak(self):
        d = self.ride(self.make("music"))
        self.assertEqual((self.said, self.played, d["asked_floor"]), ([], ["[elevator music]"], False))
        d = self.ride(self.make("move", rest=(2, 5.5, "blah")))
        self.assertEqual((self.said, self.played, self.noticed), ([], [], [1]))
        self.assertEqual((d["voices_after"], d["voice_seconds_after"], d["asked_quiet"]), (2, 5.5, False))
        d = self.ride(self.make("nothing", talking=4.0))
        self.assertEqual((self.said, self.played, self.noticed, d["did"]), ([], [], [], "nothing"))

    def test_does_not_interrupt_a_conversation(self):
        for drawn in ("fact", "music"):
            d = self.ride(self.make(drawn, hears=["three"], talking=4.0))
            self.assertEqual((self.said, self.played), ([], []))
            self.assertEqual((d["intervention"], d["did"], d["held_back"], d["voices_after"]), (drawn, "move", "talking", 1))

    def test_replies_once_then_only_listens(self):
        prompts = []

        def llm(prompt, max_tokens, timeout):
            prompts.append(prompt)
            return '{"line": "Glad you like it."}'
        fly = self.make("greeting", hears=["four", "oh that is nice", "and another thing"], llm=llm, rest=(1, 2.0, "more talk"))
        d = self.ride(fly)
        self.assertEqual(self.said[-1], "Glad you like it.")
        self.assertEqual(len(self.said), 3)                      # question, line, one reply
        self.assertEqual((d["replied"], d["fly_replied"], d["voices_after"]), (True, True, 2))
        self.assertIn('The rider answered: "oh that is nice"', prompts[-1])
        self.assertIn("going to level 4", prompts[-1])
        log = fly.log.path.read_text(encoding="utf-8")
        self.assertNotIn("oh that is nice", log)                 # the riders' words are never written down
        self.assertNotIn("four", log)

    def test_reply_fails_quietly(self):
        def slow(prompt, max_tokens, timeout):
            raise TimeoutError("too slow")
        d = self.ride(self.make("greeting", hears=["two", "hello fly"], llm=slow))
        self.assertEqual((len(self.said), d["replied"], d["fly_replied"], d["reply_failed"]), (2, True, False, "timeout"))
        d = self.ride(self.make("greeting", hears=["two", "hello fly"]))
        self.assertEqual(d["reply_failed"], "offline")

    def test_not_now_after_the_line(self):
        d = self.ride(self.make("greeting", hears=["five", "not now"]))
        self.assertEqual((len(self.said), d["asked_quiet"], d["fly_replied"], d["reply_failed"]), (2, True, False, ""))

    def test_quiet_during_the_rest_counts_only_after_consent(self):
        d = self.ride(self.make("greeting", hears=["five", None], rest=(1, 1.0, "shh")))
        self.assertTrue(d["asked_quiet"])
        d = self.ride(self.make("move", rest=(1, 1.0, "shh")))
        self.assertFalse(d["asked_quiet"])                       # no consent: words are not looked at

    def test_funny_runs_out_and_becomes_a_greeting(self):
        fly = self.make("funny", hears=["three", None, "three", None])
        a = self.ride(fly)
        b = self.ride(fly)
        self.assertEqual((a["topic"], a["did"]), ("humor", "funny"))
        self.assertEqual((b["topic"], b["did"], b["held_back"]), ("hello", "greeting", "no new line for humor"))
        self.assertNotEqual(a["line"], b["line"])


@unittest.skipUnless(HAVE_FLY, "needs Fly on the Wall's vad.py")
class RealEars(unittest.TestCase):
    """The microphone path, with a pretend microphone: what is transcribed, and when the mic is reopened."""

    def setUp(self):
        import types

        import numpy as np
        import stt
        import vad

        self.calls = []
        test = self

        class Mic:
            def mute(self): test.calls.append("mute")
            def unmute(self, after_s=0.0): test.calls.append(f"unmute {after_s:g}")

        class Stt:
            def transcribe(self, audio, sr):
                test.calls.append("transcribe")
                return test.texts.pop(0)

        class Motion:
            def idle(self): pass
            def listen(self): pass

        self.texts = []
        self.utts = []
        utt = lambda s: vad.Utterance(np.zeros(int(16000 * s), dtype=np.int16), 16000, __import__("time").monotonic())  # noqa: E731
        self.utt = utt

        def fake_record(mic, cfg, wait_timeout=None, on_speech_start=None):
            return self.utts.pop(0) if self.utts else None
        self._real = vad.record_utterance
        vad.record_utterance = fake_record
        self.addCleanup(setattr, vad, "record_utterance", self._real)
        self.assertTrue(stt.is_meaningful("three", 1))
        self.fly = types.SimpleNamespace(mic=Mic(), stt=Stt(), motion=Motion(), cfg={})
        self.ears = R.MicEars(self.fly)

    def test_what_starts_a_ride_is_not_transcribed(self):
        self.utts = [None, self.utt(2.0)]
        self.assertEqual(self.ears.wait_for_riders(), "voice")
        self.assertNotIn("transcribe", self.calls)

    def test_hear_then_silence(self):
        self.utts, self.texts = [self.utt(1.0)], ["Three."]
        text, after = self.ears.hear(4.0)
        self.assertEqual(text, "Three.")
        self.assertEqual(self.calls, ["mute", "transcribe"])
        self.assertEqual(self.ears.hear(5.0), (None, 5.0))
        self.assertEqual(self.calls[-1], "unmute 0")          # nothing of ours was playing: open at once

    def test_after_the_fly_speaks_the_mic_is_not_forced_open(self):
        self.utts, self.texts = [self.utt(1.0)], ["three"]
        self.ears.hear(4.0)
        self.ears.fly_made_a_sound()                          # Fly on the Wall reopens it after the echo
        self.ears.hear(5.0)
        self.assertNotIn("unmute 0", self.calls)

    def test_noise_is_a_voice_without_words(self):
        self.utts, self.texts = [self.utt(0.5)], ["Thank you."]   # what Whisper writes for noise
        self.assertEqual(self.ears.hear(4.0)[0], "")

    def test_rest_of_the_ride(self):
        self.utts = [self.utt(2.0), self.utt(1.5)]
        self.assertEqual(self.ears.overhear(5.0, catch_quiet=False), (2, 3.5, False))
        self.assertNotIn("transcribe", self.calls)            # without consent, words are not looked at
        self.utts, self.texts = [self.utt(1.0)], ["shh"]
        self.assertEqual(self.ears.overhear(5.0, catch_quiet=True), (1, 1.0, True))

    def test_still_talking(self):
        self.utts = [self.utt(3.0)]
        self.assertEqual(self.ears.still_talking(1.0), 3.0)
        self.assertEqual(self.ears.still_talking(1.0), 0.0)


class Beeps(unittest.TestCase):
    """The floor beep, on sounds made here to match what was measured in the real recordings."""

    SR = 16000

    def tone(self, freqs, seconds, amp=1500.0):
        t = np.arange(int(self.SR * seconds)) / self.SR
        return sum(amp * np.sin(2 * np.pi * f * t) for f in freqs)

    def noise(self, seconds, amp=400.0, seed=0):
        return np.random.default_rng(seed).normal(0, amp, int(self.SR * seconds))

    def beep(self, seconds=0.25):
        return self.tone([1875, 2250, 2625, 3000, 3375], seconds, 900.0) + self.tone([2250, 2625, 3000], seconds, 1500.0)

    def track(self, *parts):
        x = np.concatenate(parts)
        return (x + self.noise(len(x) / self.SR, 300.0, 1)[: len(x)]).astype(np.int16)

    def test_finds_each_beep_once(self):
        x = self.track(self.noise(1.0), self.beep(), self.noise(2.05), self.beep(), self.noise(2.05), self.beep(0.28), self.noise(1.0))
        found = es.beeps_in(x, self.SR)
        self.assertEqual(len(found), 3, found)
        self.assertAlmostEqual(found[0], 1.0, delta=0.1)
        self.assertAlmostEqual(found[1] - found[0], 2.3, delta=0.1)

    def test_other_sounds_are_not_the_beep(self):
        t = np.arange(int(self.SR * 1.5)) / self.SR
        f0 = 180 + 60 * np.sin(2 * np.pi * 0.7 * t)                                  # a voice-like sound: pitch that moves
        voice = sum(1200.0 / k * np.sin(2 * np.pi * np.cumsum(k * f0) / self.SR) for k in range(1, 20))
        for name, sound in [("noise only", self.noise(3.0, 2500.0)),
                            ("a 4 kHz tone", self.tone([4000, 8000 - 1], 0.3, 3000.0)),
                            ("a 900 Hz tone with overtones", self.tone([900, 1800, 2700], 1.6, 2000.0)),
                            ("a voice-like sound", voice),
                            ("a door thump", self.noise(0.15, 6000.0, 3)),
                            ("a too short blip of the beep", self.beep(0.05))]:
            x = self.track(self.noise(0.5), sound, self.noise(0.5))
            self.assertEqual(es.beeps_in(x, self.SR), [], name)

    def test_tap_hears_frames_even_when_the_mic_is_closed(self):
        class Mic:
            def __init__(self): self.kept = 0; self.muted = True
            def _push(self, frame):
                if not self.muted: self.kept += 1
        mic, det = Mic(), es.BeepDetector(self.SR, 30)
        es.tap(mic, det)
        x = self.track(self.noise(0.5), self.beep(), self.noise(0.5))
        for i in range(0, len(x) - 480 + 1, 480):
            mic._push(x[i:i + 480])
        self.assertEqual((len(det.beeps), mic.kept), (1, 0))
        self.assertEqual(len(det.since(0.0)), 1)


if __name__ == "__main__":
    unittest.main()
