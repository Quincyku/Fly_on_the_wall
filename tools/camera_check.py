"""Check the fly's eye: take a photo, save it, and hear what the fly says about it.

    python tools/camera_check.py              # photo → camera_check.jpg, then the fly's reaction (printed)
    python tools/camera_check.py --speak      # ...and say it out loud on the speaker
    python tools/camera_check.py --photo-only # just take the photo (to check framing and focus)
    python tools/camera_check.py "I'm going to the fifth floor."   # what you "said" with the photo

The photo is saved as camera_check.jpg in the project folder so you can look at it
(copy it to your laptop with:  scp risdq@fly.local:~/fly/camera_check.jpg .  ).
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from dotenv import load_dotenv  # noqa: E402

import persona  # noqa: E402
from camera import PROJECT_DIR, Camera  # noqa: E402
from config import load_config  # noqa: E402


def main() -> None:
    p = argparse.ArgumentParser(description="Test the fly's camera")
    p.add_argument("said", nargs="?", default="Hi!", help="what the person says along with the photo")
    p.add_argument("--speak", action="store_true", help="say the reply on the speaker")
    p.add_argument("--photo-only", action="store_true", help="just take and save the photo")
    args = p.parse_args()

    load_dotenv(PROJECT_DIR / ".env")
    cfg = load_config()
    cam = Camera(cfg)
    if not cam.enabled:
        print("The camera is off (camera.enabled in config.yaml) or rpicam-jpeg isn't installed.")
        return

    t0 = time.monotonic()
    photo = cam.snap()
    if not photo:
        print("No photo. Is the camera ribbon in, and does `rpicam-hello --list-cameras` list it?")
        return
    out = PROJECT_DIR / "camera_check.jpg"
    out.write_bytes(photo)
    print(f"Photo: {out}  ({len(photo) // 1024} KB, took {time.monotonic() - t0:.2f}s)")
    if args.photo_only:
        return

    from llm import FlyBrain

    brain = FlyBrain(cfg)
    brain.note_assistant_line(persona.OPENING_LINE)
    print(f'FLY: {persona.OPENING_LINE}\nYOU: {args.said}')
    t1 = time.monotonic()
    sentences = list(brain.reply_sentences(args.said, photo))
    print(f"FLY: {' '.join(sentences)}   [{time.monotonic() - t1:.1f}s]")

    if args.speak:
        from audio.speaker_local import LocalSpeaker
        from tts import TextToSpeech

        a = cfg["audio"]
        tts = TextToSpeech(cfg)
        speaker = LocalSpeaker(device=a["speaker_device"], tail_s=0.1, volume=a.get("speaker_volume", 1.0))
        for s in sentences:
            audio, sr = tts.synth(s)
            h = speaker.play(audio, sr, s)
            h.finished.wait(h.duration_s + 3)
        time.sleep(0.2)
        speaker.close()


if __name__ == "__main__":
    main()
