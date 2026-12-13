"""Does the fly finish talking before the doors open?

This adds up the seconds of one ride, step by step, for two ways of working:

  live      the opening line is written by the language model during the ride
  prepared  the opening line was written and voiced before anyone stepped in

Every number below is an estimate with its source next to it. Replace them with
measured ones as they come in, and run:

    python timing_budget.py
"""

from __future__ import annotations

# ---- numbers to replace with measurements -----------------------------------
SECONDS_PER_WORD = 0.32      # Fly_on_the_wall config.yaml -> estimate.seconds_per_word
START_OF_SOUND = 0.3         # speaker starts, the fly stops moving
RIDER_ANSWERS = 1.5          # a person hears the question and says "three" (my estimate)
END_OF_SPEECH = 0.6          # config.yaml -> vad.end_silence_ms
SPEECH_TO_TEXT = 0.9         # config.yaml comment: tiny.en is about 0.9 s on the Pi 5
MODEL_FIRST_AUDIO = 1.7      # README example line: end of speech -> first audio +1.71 s (includes speech to text)
WAIT_FOR_REPLY = 5.0         # our rule: it holds still and listens for 5 seconds

QUESTION_WORDS = 6           # "Which floor are you going to?"
RIDE_SECONDS = {1: 10.0, 2: 14.0, 3: 18.0}   # doors closed -> doors open, by floors travelled.
                                              # From the digital twin (4 s per floor + 6 s). NOT MEASURED YET.


def say(words: int) -> float:
    return START_OF_SOUND + words * SECONDS_PER_WORD


def opening_done(mode: str, line_words: int, ask_floor: bool = True) -> float:
    """Seconds after the doors close when the opening line has been said."""
    t = 0.0
    if ask_floor:
        t += say(QUESTION_WORDS) + RIDER_ANSWERS + END_OF_SPEECH
        t += MODEL_FIRST_AUDIO if mode == "live" else SPEECH_TO_TEXT
    elif mode == "live":
        t += MODEL_FIRST_AUDIO
    return t + say(line_words) - (START_OF_SOUND if mode == "live" and ask_floor else 0.0)


def table() -> list[dict]:
    rows = []
    for name, mode, words, ask in [
        ("live, 18 words (how the code works today, with our prompt)", "live", 18, True),
        ("prepared, 18 words", "prepared", 18, True),
        ("prepared, 12 words", "prepared", 12, True),
        ("prepared, 12 words, without asking the floor", "prepared", 12, False),
    ]:
        done = opening_done(mode, words, ask)
        rows.append({
            "case": name,
            "line_said_at": round(done, 1),
            "fits": {f: done <= s for f, s in RIDE_SECONDS.items()},
            "time_for_a_reply": {f: (s - done) >= WAIT_FOR_REPLY for f, s in RIDE_SECONDS.items()},
        })
    return rows


def main() -> None:
    print("Seconds after the doors close. Ride length assumed:",
          ", ".join(f"{f} floor{'s' if f > 1 else ''} = {s:g} s" for f, s in RIDE_SECONDS.items()), "(not measured yet)\n")
    for r in table():
        fits = "  ".join(f"{f}fl: {'line fits' if ok else 'TOO LATE '}{' + reply' if r['time_for_a_reply'][f] else ''}" for f, ok in r["fits"].items())
        print(f"{r['case']:62} line said at {r['line_said_at']:5.1f} s   {fits}")


if __name__ == "__main__":
    main()
