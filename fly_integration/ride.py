"""A Fly in the Elevator, running on Fly on the Wall.

Copy the whole `fly_integration` folder next to Fly on the Wall's main.py, then from that folder's parent:

    python -m fly_integration.ride --text --no-servos --offline   # on a laptop: you type what the riders say
    python -m fly_integration.ride --text --no-servos             # the same, with the language model
    python -m fly_integration.ride                                 # on the Pi: microphone, voice and servos
    python -m fly_integration.ride --only music                    # always the same intervention (for a demo)

Nothing in Fly on the Wall is changed. This file takes its fly (voice, ears, movement)
and gives it a different thing to do: one RIDE at a time, instead of an open conversation.

One ride:
    1. something says riders are in (for now: a voice. Later: the sound of the door)
    2. what the fly does is drawn at random: nothing, move, music, greeting, fact or funny
    3. if it speaks: it asks the floor first. A level as an answer is the consent.
       Then one line. Then it holds still and listens. If someone answers, it replies once.
    4. the rest of the ride it only listens: how much do people talk?
    5. one row is written to the ride table (a .csv file). No audio, and none of the riders' words.
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time
from pathlib import Path
from typing import Any

import yaml

from . import sounds
from .context import Context
from .decide import SILENT, SPEAKING, Decider, understand
from .elevator_sounds import BeepDetector, tap
from .lines import Lines
from .ridelog import Ride, RideLog

HERE = Path(__file__).resolve().parent

try:                                    # Fly on the Wall's own files, in the folder we are run from
    sys.path.insert(0, os.getcwd())
    import main as fow
except ImportError as e:                # pragma: no cover
    raise SystemExit(
        "Could not find Fly on the Wall here.\n"
        "Copy the fly_integration folder next to Fly on the Wall's main.py and run\n"
        "    python -m fly_integration.ride\n"
        f"from that folder. ({e})"
    )


# ---------------------------------------------------------------------------
# Ears: how the fly knows someone is there and what they said.
# Three kinds with the same four questions, so the ride does not care which one it has.
# ---------------------------------------------------------------------------

class MicEars:
    """The real ones: Fly on the Wall's microphone, voice detection and speech-to-text."""

    kind = "voice"

    def __init__(self, fly: "RideFly"):
        self.fly = fly
        self._muted_by_me = False

    def _open(self) -> None:
        if self._muted_by_me:           # muted while transcribing: nothing of ours is playing, open at once
            self.fly.mic.unmute()
            self._muted_by_me = False

    def fly_made_a_sound(self) -> None:
        """The fly just talked or played: Fly on the Wall reopens the mic itself, after the echo has gone."""
        self._muted_by_me = False

    def _record(self, wait: float, on_start=None):
        from vad import record_utterance

        self._open()
        return record_utterance(self.fly.mic, self.fly.cfg, wait_timeout=wait, on_speech_start=on_start)

    def _text(self, utt) -> str:
        from stt import is_meaningful

        self.fly.mic.mute()
        self._muted_by_me = True
        text = self.fly.stt.transcribe(utt.audio, utt.sample_rate)
        return text if is_meaningful(text, 1) else ""

    def wait_for_riders(self) -> str:
        """Blocks until there is someone. TODO: replace the voice by the sound of the door."""
        self.fly.mic.unmute()
        self._muted_by_me = False
        print("[waiting for riders]")
        while True:
            self.fly.motion.idle()
            if self._record(5.0, on_start=self.fly.motion.listen) is not None:
                return self.kind        # what was said is thrown away: nobody agreed to anything yet

    def still_talking(self, gap: float) -> float:
        """Seconds of talk if a voice starts again within `gap` (they are in a conversation), else 0."""
        utt = self._record(gap)
        return utt.seconds if utt is not None else 0.0

    def hear(self, wait: float) -> tuple[str | None, float]:
        """Wait for someone to say something. (None, wait) = silence. ('', s) = a voice but no words."""
        self.fly.motion.listen()
        t0 = time.monotonic()
        utt = self._record(wait)
        if utt is None:
            return None, wait
        return self._text(utt), round(utt.ended_at - t0, 1)

    def overhear(self, seconds: float, catch_quiet: bool) -> tuple[int, float, bool]:
        """Listen for the rest of the ride: (times someone spoke, seconds of voice, asked for quiet)."""
        self.fly.motion.listen()
        end, count, total, quiet = time.monotonic() + seconds, 0, 0.0, False
        while (left := end - time.monotonic()) > 0.3:
            utt = self._record(left)
            if utt is None:
                break
            count, total = count + 1, total + utt.seconds
            if catch_quiet and understand(self._text(utt)).quiet:   # only after consent are words looked at
                quiet = True
        return count, total, quiet


class TextEars:
    """For trying the ride on a laptop: you type what the riders say. Enter alone = silence."""

    kind = "typed"

    def wait_for_riders(self) -> str:
        input("\n[press Enter when someone steps in] ")
        return self.kind

    def still_talking(self, gap: float) -> float:
        return 3.0 if input("  are they in the middle of a conversation? (y / Enter = no) ").strip().lower().startswith("y") else 0.0

    def hear(self, wait: float) -> tuple[str | None, float]:
        text = input("  RIDER (Enter = says nothing): ").strip()
        return (text, 1.5) if text else (None, wait)

    def overhear(self, seconds: float, catch_quiet: bool) -> tuple[int, float, bool]:
        text = input("  rest of the ride, anyone speaks? (type it / Enter = silence): ").strip()
        return (1, 2.0, catch_quiet and understand(text).quiet) if text else (0, 0.0, False)


class ScriptEars:
    """For the automatic checks: answers come from a list."""

    kind = "script"

    def __init__(self, hears: list[str | None], talking: float = 0.0, rest: tuple[int, float, str] = (0, 0.0, "")):
        self.hears, self.talking, self.rest = list(hears), talking, rest

    def wait_for_riders(self) -> str:
        return self.kind

    def still_talking(self, gap: float) -> float:
        return self.talking

    def hear(self, wait: float) -> tuple[str | None, float]:
        text = self.hears.pop(0) if self.hears else None
        return (text, 1.5) if text is not None else (None, wait)

    def overhear(self, seconds: float, catch_quiet: bool) -> tuple[int, float, bool]:
        n, s, text = self.rest
        return n, s, bool(catch_quiet and understand(text).quiet)


# ---------------------------------------------------------------------------
# The fly
# ---------------------------------------------------------------------------

def make_llm(brain):
    """One short call to the same model Fly on the Wall talks to, with the same settings."""
    def call(prompt: str, max_tokens: int, timeout: float) -> str:
        kwargs: dict[str, Any] = dict(model=brain.model, max_tokens=max_tokens, messages=[{"role": "user", "content": prompt}])
        if brain.effort:
            kwargs["output_config"] = {"effort": brain.effort}
        if brain.thinking:
            kwargs["thinking"] = {"type": brain.thinking}
        msg = brain.client.with_options(timeout=timeout, max_retries=0).messages.create(**kwargs)
        return "".join(getattr(b, "text", "") for b in msg.content)
    return call


class RideFly(fow.Fly):
    def __init__(self, cfg: dict[str, Any], args: argparse.Namespace, rcfg: dict[str, Any], state_dir: Path | None = None):
        super().__init__(cfg, args)               # Fly on the Wall builds the servos, the voice, the ears
        self.rcfg = rcfg
        state = Path(state_dir) if state_dir else HERE / rcfg["files"]["state_dir"]
        state.mkdir(parents=True, exist_ok=True)
        self.offline = bool(args.offline)
        self._tts_lock = threading.Lock()         # one voice job at a time (rides and lines written ahead)
        self.ctx = Context(rcfg, state, offline=self.offline)
        self.lines = Lines(rcfg, self.ctx, state, llm=None if self.offline else make_llm(self.brain), voice=self.voice)
        self.decider = Decider(rcfg, seed=args.seed, only=args.only)
        self.log = RideLog(state / rcfg["files"]["log"])
        self.ears = TextEars() if self.text_mode else MicEars(self)
        self.beeps = None                         # hears the elevator's floor beep, when there is a microphone
        if self.mic:
            self.beeps = BeepDetector(self.mic.sample_rate, self.mic.frame_ms)
            tap(self.mic, self.beeps)
        self.question = self.voice(rcfg["ride"]["question"])

    # -- small helpers --------------------------------------------------------

    def voice(self, text: str) -> list:
        """Text -> sentences with their audio, ready to play. Kept on disk by Fly on the Wall."""
        with self._tts_lock:
            return self._prepare_lines(text)

    def say(self, parts: list) -> None:
        self.speak_lines(parts)                   # Fly on the Wall: talk, jitter, dart between sentences
        self._sound_done()

    def _sound_done(self) -> None:
        if hasattr(self.ears, "fly_made_a_sound"):
            self.ears.fly_made_a_sound()

    def play(self, audio, sample_rate: int, label: str) -> None:
        """A sound that is not speech. The mic is closed while it plays, as when the fly talks."""
        if self.mic:
            self.mic.mute()
        handle = self.speaker.play(None if self.text_mode else audio, sample_rate, label)
        handle.finished.wait(handle.duration_s + 3.0)
        if self.mic:
            self.mic.unmute(after_s=self.speaker.tail_s)
        self._sound_done()

    def notice(self, ride: Ride) -> None:
        """It notices the riders: a quick move, and the short sound if that is switched on."""
        self.motion.dart().wait(2.0)
        if self.rcfg["ride"]["sound_on_enter"]:
            ride.sound_on_enter = True
            self.play(*sounds.chirp(), "[chirp]")

    # -- the loop ---------------------------------------------------------------

    def run(self, rides: int = 0) -> None:
        self.motion.wake().wait(3)
        self.ctx.start()
        self.lines.start()
        done = 0
        while not rides or done < rides:
            trigger = self.ears.wait_for_riders()
            self.lines.busy.set()
            try:
                d = self.one_ride(trigger)
            finally:
                self.lines.busy.clear()
            done += 1
            print(f"[ride {done}] {d['intervention']}" + (f" -> {d['did']}" if d["did"] != d["intervention"] else "")
                  + (f" | level {d['level']}" if d["level"] else "") + (f" | \"{d['line']}\"" if d["line"] else "")
                  + f" | replied: {d['replied']} | voices after: {d['voices_after']}" + (" | asked quiet" if d["asked_quiet"] else ""))
            if not self.text_mode and (not rides or done < rides):
                if self.mic:
                    self.mic.mute()
                self.motion.idle()
                time.sleep(float(self.rcfg["ride"]["cooldown"]))

    def one_ride(self, trigger: str) -> dict[str, Any]:
        r = self.rcfg["ride"]
        ages = self.ctx.ages()
        ride = Ride(trigger=trigger, weather_age_s=ages["weather_s"], events_age_s=ages["events_s"])
        ride.intervention = ride.did = self.decider.draw()
        catch_quiet = False

        # Do not interrupt: if they keep talking, the fly only moves.
        if ride.intervention != "nothing":
            talk = self.ears.still_talking(float(r["quiet_gap"]))
            if talk:
                ride.voices_after, ride.voice_seconds_after = 1, talk
                if ride.intervention != "move":
                    ride.did, ride.held_back = "move", "talking"

        if ride.did == "nothing":
            self.motion.listen()                  # still and silent: the baseline situation
        elif ride.did == "move":
            self.notice(ride)
        elif ride.did == "music":
            self.notice(ride)
            self.motion.idle()
            self.play(*sounds.elevator_music(float(r["music_s"])), "[elevator music]")
        else:
            self.notice(ride)
            catch_quiet = self.speak_part(ride)

        left = float(r["max_s"]) - (time.monotonic() - ride.t0)
        n, secs, quiet = self.ears.overhear(max(0.0, left), catch_quiet)
        ride.voices_after += n
        ride.voice_seconds_after += secs
        ride.asked_quiet = ride.asked_quiet or quiet
        heard = self.beeps.since(ride.t0) if self.beeps else []     # the floors it passed, by their beep
        ride.beeps, ride.beep_times = len(heard), ";".join(f"{b:g}" for b in heard)
        return self.log.write(ride)

    def speak_part(self, ride: Ride) -> bool:
        """Ask the floor, open with one line, listen, reply once. Returns True if there was consent."""
        r = self.rcfg["ride"]
        self.say(self.question)
        ride.asked_floor = True
        text, _ = self.ears.hear(float(r["answer_wait"]))
        if text is None:
            return False                          # nobody answers: quiet for the rest of the ride
        ride.answered = True
        heard = understand(text, self.lines.levels)
        if heard.quiet:
            ride.asked_quiet = True
            return False
        if heard.level is None:
            ride.held_back = "no level in the answer"
            return False
        ride.consent, ride.level = True, heard.level

        topic = {"greeting": "hello", "funny": "humor"}.get(ride.intervention)
        if topic is None:                         # a fact: one of those available right now
            topic = self.decider.fact_topic(self.ctx.available_topics(self.decider.fact_topics)) or "hello"
        picked = self.lines.pick(topic, heard.level)
        if picked is None and topic != "hello":   # nothing unused for that topic today
            ride.held_back = f"no new line for {topic}"
            topic, picked = "hello", self.lines.pick("hello", heard.level)
        if picked is None:
            ride.held_back = "no new line"
            return True
        line, parts, where = picked
        self.say(parts)
        self.lines.mark_used(line)
        ride.topic, ride.line, ride.line_from = topic, line, where
        ride.did = ride.intervention if topic != "hello" or ride.intervention == "greeting" else "greeting"
        ride.line_done_s = round(time.monotonic() - ride.t0, 1)

        text, after = self.ears.hear(float(r["reply_wait"]))     # it holds still and listens
        if text is None:
            return True
        ride.replied, ride.reply_after_s = True, after
        ride.voices_after += 1
        if understand(text).quiet:
            ride.asked_quiet = True
            return True
        if text:                                  # it replies once, short, and then only listens
            self.motion.think()
            reply, why = self.lines.reply(heard.level, line, text)
            if reply:
                self.say(self.voice(reply))
                ride.fly_replied = True
            else:
                ride.reply_failed = why
        return True


# ---------------------------------------------------------------------------

def load_ride_config(path: str | Path | None = None) -> dict[str, Any]:
    with open(path or HERE / "ride_config.yaml", "r", encoding="utf-8") as f:
        return yaml.safe_load(f)


def main(argv: list[str] | None = None) -> None:
    from dotenv import load_dotenv

    from config import PROJECT_DIR, load_config

    p = argparse.ArgumentParser(description="A Fly in the Elevator, on Fly on the Wall")
    p.add_argument("--no-servos", action="store_true", help="print servo targets instead of moving servos")
    p.add_argument("--text", action="store_true", help="type what the riders say; the fly's lines are printed")
    p.add_argument("--speaker", choices=["remote", "local"], help="where the voice plays (default from config.yaml)")
    p.add_argument("--config", default=str(PROJECT_DIR / "config.yaml"), help="Fly on the Wall's config")
    p.add_argument("--ride-config", default=str(HERE / "ride_config.yaml"))
    p.add_argument("--offline", action="store_true", help="no language model and no internet: built-in lines only")
    p.add_argument("--only", help="always this intervention: " + ", ".join(SILENT + SPEAKING))
    p.add_argument("--seed", type=int, help="same seed = same order of interventions")
    p.add_argument("--rides", type=int, default=0, help="stop after this many rides (0 = until Ctrl+C)")
    args = p.parse_args(argv)
    args.push_to_talk = False

    load_dotenv(PROJECT_DIR / ".env")
    if not args.offline and not os.environ.get("ANTHROPIC_API_KEY"):
        print("[ride] no ANTHROPIC_API_KEY found: running offline (built-in lines, no reply)")
        args.offline = True
    fly = RideFly(load_config(args.config), args, load_ride_config(args.ride_config))
    try:
        fly.run(rides=args.rides)
    except (KeyboardInterrupt, EOFError):
        pass
    finally:
        fly.ctx.stop()
        fly.lines.stop()
        fly.shutdown()
        print(f"[ride] log: {fly.log.path}")


if __name__ == "__main__":
    main()
