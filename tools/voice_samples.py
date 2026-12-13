"""Play the same line in several fly voices on the Pi's speaker, so you can pick one by ear.

    python tools/voice_samples.py
    python tools/voice_samples.py "Bzzt! What are you working on today?"

Keys:  Enter = next voice,  r = replay this one,  1–6 = jump to a voice,  q = quit.
When you've picked one, copy its three numbers into config.yaml → tts:
(pitch_up, length_scale, buzz_hz / buzz_depth). Or just tell Claude the number.
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audio.speaker_local import LocalSpeaker  # noqa: E402
from config import load_config  # noqa: E402
from tts import TextToSpeech  # noqa: E402

# pitch_up raises the voice by speeding it up; length_scale > 1 makes Piper talk slower
# first, so the final talking speed stays close to normal (speed ≈ pitch_up / length_scale).
VOICES = [
    # name,                          pitch_up, length_scale, buzz_hz, buzz_depth
    ("1  now (current setting)",        1.12, 0.95,  0, 0.0),
    ("2  higher",                       1.30, 1.15,  0, 0.0),
    ("3  squeaky",                      1.50, 1.35,  0, 0.0),
    ("4  higher + light wing buzz",     1.30, 1.15, 25, 0.25),
    ("5  squeaky + wing buzz",          1.50, 1.35, 28, 0.35),
    ("6  cartoon (very squeaky)",       1.80, 1.55, 30, 0.20),
]

DEFAULT_LINE = "What you up to? Ooh, a robot! Bzzz, can it fly?"


def main() -> None:
    text = sys.argv[1] if len(sys.argv) > 1 else DEFAULT_LINE
    cfg = load_config()
    a = cfg["audio"]
    tts = TextToSpeech(cfg)
    speaker = LocalSpeaker(device=a["speaker_device"], tail_s=0.1, volume=a.get("speaker_volume", 1.0))

    print("Making the samples…")
    clips = []
    for name, pitch, length, hz, depth in VOICES:
        tts.pitch_up, tts.length_scale, tts.buzz_hz, tts.buzz_depth = pitch, length, hz, depth
        audio, sr = tts.synth(text)
        clips.append((name, pitch, length, hz, depth, audio, sr))

    i = 0
    try:
        while 0 <= i < len(clips):
            name, pitch, length, hz, depth, audio, sr = clips[i]
            print(f"\n▶ {name}    (pitch_up {pitch}, length_scale {length}, buzz_hz {hz}, buzz_depth {depth}, "
                  f"{len(audio) / sr:.1f} s)")
            h = speaker.play(audio, sr, text)
            h.finished.wait(h.duration_s + 3)
            k = input("  Enter = next, r = replay, 1–6 = jump, q = quit > ").strip().lower()
            if k == "q":
                break
            if k == "r":
                continue
            if k.isdigit() and 1 <= int(k) <= len(clips):
                i = int(k) - 1
                continue
            i += 1
        print("\nTell Claude which number you liked (or 'like 4 but buzzier').")
    finally:
        time.sleep(0.2)
        speaker.close()


if __name__ == "__main__":
    main()
