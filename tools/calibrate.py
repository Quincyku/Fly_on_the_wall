"""Interactive servo calibration. Writes the results into config.yaml.

    python tools/calibrate.py

Keys while adjusting a servo:
    ← / →  or  - / +     move 1°
    [ / ]                move 10°
    Enter                "it's lined up" — record this position
    q                    cancel this servo

Order matters: do servo A and servo B first (with the links DISCONNECTED from
the elbows so each arm swings freely), then reconnect the links and do the tip.
"""

from __future__ import annotations

import sys
import termios
import tty
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import DEFAULT_CONFIG, load_config, update_config_values  # noqa: E402
from motion import kinematics as kin  # noqa: E402
from motion.servos import FlyServos  # noqa: E402

# For each base servo: two reference directions the arm can easily point, as
# (geometric angle, what to tell the person).
BASE_REFERENCES = {
    "servo_a": [(90, "STRAIGHT UP (along +y, away from the servos)"), (180, "STRAIGHT LEFT (along -x)")],
    "servo_b": [(90, "STRAIGHT UP (along +y, away from the servos)"), (0, "STRAIGHT RIGHT (along +x)")],
}


def getkey() -> str:
    """Read one keypress without needing Enter. Arrow keys come back as 'left'/'right'."""
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == "\x1b":
            seq = sys.stdin.read(2)
            return {"[C": "right", "[D": "left", "[A": "right", "[B": "left"}.get(seq, "")
        if ch == "\x03":
            raise KeyboardInterrupt
        return ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


def jog(servos: FlyServos, channel: int, start: float, prompt: str) -> float | None:
    """Let the person nudge one servo until it's lined up. Returns the command angle."""
    cmd = start
    print(f"\n  Line it up: {prompt}")
    print("  (←/→ or -/+ = 1°,  [ / ] = 10°,  Enter = done,  q = cancel)")
    while True:
        cmd = min(max(cmd, 0.0), 180.0)
        servos.driver.write(channel, cmd)
        print(f"\r  servo command: {cmd:6.1f}°   ", end="", flush=True)
        k = getkey()
        if k in ("right", "+", "="):
            cmd += 1
        elif k in ("left", "-", "_"):
            cmd -= 1
        elif k == "]":
            cmd += 10
        elif k == "[":
            cmd -= 10
        elif k in ("\r", "\n"):
            print()
            return cmd
        elif k == "q":
            print("\n  cancelled")
            return None


def calibrate_base(servos: FlyServos, name: str) -> None:
    cal = servos.a if name == "servo_a" else servos.b
    print(f"\n=== {name} (channel {cal.channel}) ===")
    print("  Make sure the links are disconnected so this arm can swing freely.")
    (g1, text1), (g2, text2) = BASE_REFERENCES[name]
    c1 = jog(servos, cal.channel, 90.0, f"arm pointing {text1}")
    if c1 is None:
        return
    c2 = jog(servos, cal.channel, c1, f"arm pointing {text2}")
    if c2 is None:
        return
    span = c2 - c1
    if abs(span) < 30:
        print("  Those two positions are too close together. Try again.")
        return
    direction = 1 if (span > 0) == (g2 > g1) else -1
    if abs(abs(span) - 90) > 15:
        print(f"  Note: the servo moved {abs(span):.0f}° for a 90° turn. Its pulse range may need tuning "
              f"(min_pulse_us / max_pulse_us in config.yaml).")
    offset = c1 - direction * g1
    update_config_values(DEFAULT_CONFIG, name, {"offset_deg": round(offset, 1), "direction": direction})
    cal.offset_deg, cal.direction = offset, direction
    print(f"  Saved: offset_deg = {offset:.1f}, direction = {direction}")


def calibrate_tip(servos: FlyServos, cfg: dict) -> None:
    print("\n=== tip servo (channel {}) ===".format(servos.tip.channel))
    print("  Reconnect the links first. Moving the tip to home (0, 9)…")
    hx, hy, _ = cfg["geometry"]["home"]
    ta = servos.set_base(hx, hy)
    link = kin.left_link_heading(servos.geom, hx, hy, ta)
    c_up = jog(servos, servos.tip.channel, 90.0, "the fly's head pointing STRAIGHT UP the panel")
    if c_up is None:
        return
    c_left = jog(servos, servos.tip.channel, c_up, "the fly's head pointing STRAIGHT LEFT (90° counter-clockwise)")
    if c_left is None:
        return
    direction = 1 if c_left > c_up else -1
    # command = center + direction * (heading - link_heading); heading 0 ↔ c_up
    center = c_up - direction * (0.0 - link)
    update_config_values(DEFAULT_CONFIG, "tip", {"center_deg": round(center, 1), "direction": direction})
    servos.tip.offset_deg, servos.tip.direction = center, direction
    print(f"  Saved: center_deg = {center:.1f}, direction = {direction}")


def go_home(servos: FlyServos, cfg: dict) -> None:
    hx, hy, hh = cfg["geometry"]["home"]
    try:
        servos.set_pose(hx, hy, hh)
        print(f"  At home ({hx}, {hy}), heading {hh}°. Servo commands: {servos.last_commands}")
    except kin.UnreachableError as e:
        print(f"  Can't go home with the current calibration: {e}")


def main() -> None:
    mock = "--no-servos" in sys.argv
    cfg = load_config()
    servos = FlyServos(cfg, mock=mock)
    menu = ("\n[c] center all servos at 90° (for attaching horns)   [a] calibrate servo A   "
            "[b] calibrate servo B   [t] calibrate tip   [h] go home   [q] quit\n> ")
    try:
        while True:
            choice = input(menu).strip().lower()
            if choice == "c":
                for cal in (servos.a, servos.b, servos.tip):
                    servos.driver.write(cal.channel, 90.0)
                print("  All three servos are at 90°. Attach the horns now (see README → 'Attach the horns').")
            elif choice == "a":
                calibrate_base(servos, "servo_a")
            elif choice == "b":
                calibrate_base(servos, "servo_b")
            elif choice == "t":
                calibrate_tip(servos, cfg)
            elif choice == "h":
                go_home(servos, cfg)
            elif choice == "q":
                break
    except KeyboardInterrupt:
        pass
    finally:
        servos.release_all()
        print("\nDone. Your values are in config.yaml.")


if __name__ == "__main__":
    main()
