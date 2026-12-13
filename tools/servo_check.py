"""Gentle first test for the two base servos: one servo at a time, small moves, slow.

    python tools/servo_check.py              # step through: center A, wiggle A, center B, wiggle B, tiny tip moves
    python tools/servo_check.py --deg 10     # bigger wiggle (max 20°)
    python tools/servo_check.py --only a     # just servo A (or b)

Why it's safe:
  * Only ONE servo is powered at a time. The other is limp, so the linkage can't fight itself.
  * After the first command, every move is slow (about 1° every 30 ms).
  * Wiggles are only ±5° by default.
  * It waits for you to press Enter before each step, and Ctrl+C makes every servo limp.

One thing it CAN'T avoid: a hobby servo doesn't know where it is, so the very first
command makes it jump straight to 90° at full speed. Do the centering step with the
links (or horns) off, then put the horns back on at the right angle.
"""

from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import load_config  # noqa: E402
from motion.servos import FlyServos  # noqa: E402

STEP_DEG = 1.0
STEP_S = 0.03


def ask(prompt: str) -> bool:
    """Wait for Enter. Typing s skips the step."""
    reply = input(f"\n{prompt}\n  [Enter] go   [s] skip   [Ctrl+C] stop and go limp > ").strip().lower()
    return reply != "s"


def ramp(servos: FlyServos, channel: int, start: float, end: float) -> float:
    """Move one servo slowly from start to end. Returns end."""
    n = max(1, int(abs(end - start) / STEP_DEG))
    for i in range(1, n + 1):
        servos.driver.write(channel, start + (end - start) * i / n)
        time.sleep(STEP_S)
    return end


def check_one(servos: FlyServos, name: str, cal, deg: float) -> None:
    ch = cal.channel
    center = 90.0
    if ask(f"STEP: center servo {name.upper()} (channel {ch}) at 90°. It will JUMP once."):
        servos.driver.write(ch, center)
        print(f"  servo {name.upper()} is holding 90°.")
        if name == "a":
            print("  If the horn is off: put it back so arm A points STRAIGHT UP (toward the fly's area).")
        else:
            print("  If the horn is off: put it back so arm B points STRAIGHT UP (toward the fly's area).")
        input("  Press Enter when you're happy with the arm angle > ")
    else:
        servos.driver.write(ch, center)

    if ask(f"STEP: wiggle servo {name.upper()} slowly by ±{deg:.0f}° around 90°."):
        pos = center
        for target in (center + deg, center - deg, center):
            print(f"  → {target:.0f}°")
            pos = ramp(servos, ch, pos, target)
            time.sleep(0.4)
        print("  Bigger number should swing the arm COUNTERCLOCKWISE (seen from the front).")
        print("  If it went the other way, that's fine: calibrate.py will set direction = -1.")
    servos.driver.release(ch)
    print(f"  servo {name.upper()} is limp again.")


def tiny_tip_moves(servos: FlyServos) -> None:
    """Both servos on, tip moves ±0.5 cm around home, slowly. Needs the links attached."""
    if not ask("STEP: links attached? Both servos hold home, then the tip moves ±0.5 cm slowly."):
        return
    home = (0.0, 9.0)
    try:
        ca, cb, _, _ = servos.base_commands(*home)
    except Exception as e:  # noqa: BLE001
        print(f"  home isn't reachable with the current calibration: {e}")
        return
    # Bring them up one at a time, so the second one isn't fighting a limp arm.
    servos.driver.write(servos.a.channel, ca)
    time.sleep(0.3)
    servos.driver.write(servos.b.channel, cb)
    print(f"  holding home: A={ca:.0f}°, B={cb:.0f}°")
    time.sleep(0.5)

    path = [(0.5, 9.0), (0.0, 9.0), (-0.5, 9.0), (0.0, 9.0), (0.0, 9.5), (0.0, 9.0), (0.0, 8.5), (0.0, 9.0)]
    x, y = home
    for tx, ty in path:
        print(f"  tip → ({tx:+.1f}, {ty:.1f}) cm")
        n = 25
        for i in range(1, n + 1):
            px, py = x + (tx - x) * i / n, y + (ty - y) * i / n
            servos.set_base(px, py)
            time.sleep(0.02)
        x, y = tx, ty
        time.sleep(0.3)
    print("  If anything bound up or buzzed hard, note where, and we'll fix the calibration.")


def main() -> None:
    p = argparse.ArgumentParser(description="Gentle first servo test")
    p.add_argument("--deg", type=float, default=5.0, help="wiggle size in degrees (default 5, max 20)")
    p.add_argument("--only", choices=["a", "b"], help="test just one servo")
    args = p.parse_args()
    deg = min(max(args.deg, 1.0), 20.0)

    cfg = load_config()
    servos = FlyServos(cfg, mock=False)
    servos.release_all()  # start with everything limp
    print("All servos limp. Servo power on? Keep a hand near the servo power plug, just in case.")
    try:
        if args.only in (None, "a"):
            check_one(servos, "a", servos.a, deg)
        if args.only in (None, "b"):
            check_one(servos, "b", servos.b, deg)
        if args.only is None:
            tiny_tip_moves(servos)
        print("\nDone. Next: python tools/calibrate.py (links off) for exact offsets.")
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        servos.release_all()
        print("All servos limp.")


if __name__ == "__main__":
    main()
