"""Run the fly's motion behaviors with no audio, for tuning.

    python tools/motion_test.py idle      rest / twitch / groom / dart, like a real idle fly
    python tools/motion_test.py think     the "waiting for the reply" fidget
    python tools/motion_test.py talk      fake speech: jitter, then a dart after each "sentence"
    python tools/motion_test.py dart      one dart every second
    python tools/motion_test.py tour      visit the four corners and the center of the safe area
                                          (add --scale 0.3 for a small, gentle tour first)

Add --no-servos to print positions instead of moving servos.
Add --minutes 10 to run for a set time (the milestone 1 soak test). Ctrl+C stops.
"""

from __future__ import annotations

import argparse
import math
import random
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from audio.base import fake_envelope  # noqa: E402
from config import load_config  # noqa: E402
from motion import kinematics as kin  # noqa: E402
from motion.choreo import Choreographer  # noqa: E402
from motion.servos import FlyServos  # noqa: E402


def tour(motion: Choreographer, servos: FlyServos, scale: float = 1.0) -> None:
    """Visit the corners of the safe area. scale < 1 shrinks it around the center (gentler)."""
    g = servos.geom
    cx, cy = (g.x_min + g.x_max) / 2, (g.y_min + g.y_max) / 2
    hx, hy = (g.x_max - g.x_min) / 2 * scale, (g.y_max - g.y_min) / 2 * scale
    spots = [
        ("center", cx, cy),
        ("bottom-left", cx - hx, cy - hy),
        ("top-left", cx - hx, cy + hy),
        ("top-right", cx + hx, cy + hy),
        ("bottom-right", cx + hx, cy - hy),
        ("center", cx, cy),
    ]
    for name, x, y in spots:
        # A corner a servo can't reach gets pulled toward the center in 1 mm steps.
        pulled = False
        while not servos.can_reach(x, y) and (abs(x - cx) > 0.05 or abs(y - cy) > 0.05):
            d = max(math.hypot(x - cx, y - cy), 1e-9)
            x, y = x - 0.1 * (x - cx) / d, y - 0.1 * (y - cy) / d
            pulled = True
        if pulled:
            name += " (pulled in)"
        ta, tb = kin.inverse(g, x, y)
        ang = kin.tip_link_angle(g, x, y, ta, tb)
        ca, cb, _, _ = servos.base_commands(x, y)
        print(f"→ {name:24s} ({x:+.1f}, {y:.1f})  arm A {ta:6.1f}° (servo {ca:5.1f})  "
              f"arm B {tb:6.1f}° (servo {cb:5.1f})  links meet at {ang:5.1f}°")
        motion.goto(x, y, 0.0, 1.5).wait(5)
        time.sleep(1.0)


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("mode", choices=["idle", "think", "talk", "dart", "tour"])
    p.add_argument("--no-servos", action="store_true")
    p.add_argument("--scale", type=float, default=1.0, help="tour only: 0.3 = small gentle tour, 1 = full safe area")
    p.add_argument("--minutes", type=float, default=0, help="stop after this long (0 = until Ctrl+C)")
    args = p.parse_args()

    cfg = load_config()
    servos = FlyServos(cfg, mock=args.no_servos)
    motion = Choreographer(cfg, servos)
    motion.start()
    print("Going home…")
    motion.home().wait(5)
    end = time.monotonic() + args.minutes * 60 if args.minutes else None

    try:
        if args.mode == "tour":
            tour(motion, servos, min(max(args.scale, 0.1), 1.0))
        elif args.mode in ("idle", "think"):
            getattr(motion, args.mode)()
            while end is None or time.monotonic() < end:
                time.sleep(0.5)
        elif args.mode == "dart":
            while end is None or time.monotonic() < end:
                motion.dart().wait(2)
                time.sleep(1.0)
        elif args.mode == "talk":
            while end is None or time.monotonic() < end:
                words = random.randint(3, 10)
                dur = words * cfg["estimate"]["seconds_per_word"]
                print(f"(pretend sentence, {words} words)")
                motion.talk_start()
                for v in fake_envelope("x " * words, dur):
                    motion.loudness(float(v))
                    time.sleep(0.02)
                motion.loudness(0.0)
                motion.sentence_end().wait(2)
                if random.random() < 0.3:
                    print("(pretend listening)")
                    motion.listen()
                    time.sleep(3)
        if end:
            print(f"Ran for {args.minutes} minutes without stopping. ✓")
    except KeyboardInterrupt:
        pass
    finally:
        print("\nGoing home…")
        motion.home().wait(3)
        motion.stop()
        servos.release_all()


if __name__ == "__main__":
    main()
