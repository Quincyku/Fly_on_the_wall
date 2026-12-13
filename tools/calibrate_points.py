"""Calibrate servos A and B with everything assembled, by putting the fly on marked spots.

    python tools/calibrate_points.py --template        # write the printable target sheets
    python tools/calibrate_points.py                   # calibrate, looking at the FRONT of the panel
    python tools/calibrate_points.py --from-behind     # calibrate, looking from BEHIND the panel

How it works:
  1. Print a target sheet at 100% scale (tools/templates/), and tape it so its two
     "shaft" crosshairs sit exactly over the two servo shafts.
  2. The tool moves the fly near target P1. You nudge it with the arrow keys until
     the fly (or the tip pin) is dead on the mark, and press Enter.
  3. Repeat for P2–P5 (s skips one).
  4. It works out each servo's offset, direction and gain from where the servos
     actually were at each mark, shows how close the fit is, and saves to config.yaml.
  5. It can then visit every mark with the new calibration so you can check it.

No need to set the horns at any exact angle first: anything roughly right works.

Keys while placing the fly on a mark:
    arrow keys     move the fly (as seen from the side you chose)
    space          switch between big steps (1 mm) and fine steps (0.2 mm)
    Enter          the fly is on the mark: record it
    s              skip this mark
    q              stop collecting and fit with the marks recorded so far
    Ctrl+C         quit without saving (servos go limp)
"""

from __future__ import annotations

import argparse
import math
import sys
import termios
import time
import tty
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import DEFAULT_CONFIG, load_config, update_config_values  # noqa: E402
from motion import kinematics as kin  # noqa: E402
from motion.servos import FlyServos, ServoCal  # noqa: E402

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"


def target_points(geom: kin.Geometry) -> list[tuple[str, float, float]]:
    """The five marks: the center of the safe area and its four corners (in cm, front view)."""
    cx, cy = (geom.x_min + geom.x_max) / 2, (geom.y_min + geom.y_max) / 2
    return [
        ("P1 center", cx, cy),
        ("P2 bottom-left", geom.x_min, geom.y_min),
        ("P3 top-left", geom.x_min, geom.y_max),
        ("P4 top-right", geom.x_max, geom.y_max),
        ("P5 bottom-right", geom.x_max, geom.y_min),
    ]


# ------------------------------------------------------------------ keyboard


def getkey() -> str:
    """One keypress, no Enter needed. Arrow keys come back as 'up' / 'down' / 'left' / 'right'."""
    fd = sys.stdin.fileno()
    old = termios.tcgetattr(fd)
    try:
        tty.setraw(fd)
        ch = sys.stdin.read(1)
        if ch == "\x1b":
            seq = sys.stdin.read(2)
            return {"[A": "up", "[B": "down", "[C": "right", "[D": "left"}.get(seq, "")
        if ch == "\x03":
            raise KeyboardInterrupt
        return ch
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)


# ----------------------------------------------------- moving with a rough model


class Jogger:
    """Holds the two servo commands and moves the fly using the current (rough) calibration."""

    def __init__(self, servos: FlyServos):
        self.s = servos
        self.ca = 90.0
        self.cb = 90.0

    def believed_xy(self) -> tuple[float, float] | None:
        """Where the current calibration thinks the fly is."""
        try:
            return kin.forward(self.s.geom, self.s.a.to_geometric(self.ca), self.s.b.to_geometric(self.cb))
        except kin.UnreachableError:
            return None

    def commands_for(self, x: float, y: float) -> tuple[float, float] | None:
        """Servo commands for (x, y) under the current calibration, or None if it looks unsafe.

        This skips the safe-rectangle check (the model is still rough, so a real mark may
        look slightly outside it), but keeps the checks that protect the linkage.
        """
        g = self.s.geom
        try:
            ta, tb = kin.inverse(g, x, y)
        except kin.UnreachableError:
            return None
        angle = kin.tip_link_angle(g, x, y, ta, tb)
        if not g.min_tip_angle <= angle <= g.max_tip_angle:
            return None
        ca, cb = self.s.a.to_command(ta), self.s.b.to_command(tb)
        if not (self.s.a.in_limits(ca) and self.s.b.in_limits(cb)):
            return None
        return ca, cb

    def send(self) -> None:
        self.s.driver.write(self.s.a.channel, self.ca)
        self.s.driver.write(self.s.b.channel, self.cb)

    def glide_to(self, ca: float, cb: float, seconds: float = 1.0) -> None:
        """Move slowly from the current commands to new ones."""
        a0, b0 = self.ca, self.cb
        n = max(1, int(seconds / 0.02))
        for i in range(1, n + 1):
            self.ca = a0 + (ca - a0) * i / n
            self.cb = b0 + (cb - b0) * i / n
            self.send()
            time.sleep(0.02)

    def start_at(self, x: float, y: float) -> None:
        """First move: bring servo A up, then servo B, so they don't both jump at once."""
        cmds = self.commands_for(x, y) or (90.0, 90.0)
        self.ca, self.cb = cmds
        self.s.driver.write(self.s.a.channel, self.ca)
        time.sleep(0.3)
        self.s.driver.write(self.s.b.channel, self.cb)
        time.sleep(0.5)

    def nudge(self, dx: float, dy: float) -> bool:
        """Move the fly by (dx, dy) cm, as the current calibration understands it."""
        here = self.believed_xy()
        if here is None:
            return False
        cmds = self.commands_for(here[0] + dx, here[1] + dy)
        if cmds is None:
            return False
        self.ca, self.cb = cmds
        self.send()
        return True


def place_on_mark(jog: Jogger, name: str, from_behind: bool) -> str:
    """Let the person nudge the fly onto a mark. Returns 'record', 'skip' or 'stop'."""
    step = 0.1
    flip = -1.0 if from_behind else 1.0  # from behind, the screen's left is the panel's right
    print(f"\n  Put the fly on {name}.   arrows = move, space = fine/big steps, Enter = on the mark, s = skip, q = finish")
    while True:
        here = jog.believed_xy()
        where = f"({here[0]:+.2f}, {here[1]:.2f}) cm" if here else "(?)"
        size = "fine 0.2 mm" if step < 0.1 else "big 1 mm"
        print(f"\r  servo A {jog.ca:6.1f}°   servo B {jog.cb:6.1f}°   model thinks {where}   [{size}]     ",
              end="", flush=True)
        k = getkey()
        moves = {"up": (0, step), "down": (0, -step), "left": (-step * flip, 0), "right": (step * flip, 0)}
        if k in moves:
            if not jog.nudge(*moves[k]):
                print("\a", end="")  # beep: that move looks unsafe, so it was not made
        elif k == " ":
            step = 0.02 if step >= 0.1 else 0.1
        elif k in ("\r", "\n"):
            print()
            return "record"
        elif k == "s":
            print("\n  skipped")
            return "skip"
        elif k == "q":
            print()
            return "stop"


# ------------------------------------------------------------------ the fit


def fit_line(xs: list[float], ys: list[float]) -> tuple[float, float]:
    """Least-squares y = intercept + slope · x. Returns (intercept, slope)."""
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    sxy = sum((x - mx) * (y - my) for x, y in zip(xs, ys))
    slope = sxy / sxx
    return my - slope * mx, slope


def fit_servo(cal: ServoCal, thetas: list[float], commands: list[float]) -> tuple[float, int, float]:
    """Find (offset_deg, direction, gain) so that command = offset + direction·gain·theta.

    With one mark only the offset can be found; direction and gain stay as they are.
    """
    if len(thetas) < 2 or max(thetas) - min(thetas) < 10:
        slope = cal.direction * cal.gain
        offset = sum(c - slope * t for t, c in zip(thetas, commands)) / len(thetas)
    else:
        offset, slope = fit_line(thetas, commands)
    direction = 1 if slope >= 0 else -1
    return offset, direction, abs(slope)


def report_errors(servos: FlyServos, marks: list[tuple[str, float, float, float, float]],
                  a: tuple[float, int, float], b: tuple[float, int, float]) -> float:
    """Where the new calibration says the fly was at each mark, vs. the mark. Returns the worst error (mm)."""
    ca_cal = ServoCal("a", 0, a[0], a[1], 0, 180, 500, 2500, a[2])
    cb_cal = ServoCal("b", 1, b[0], b[1], 0, 180, 500, 2500, b[2])
    worst = 0.0
    for name, x, y, ca, cb in marks:
        try:
            px, py = kin.forward(servos.geom, ca_cal.to_geometric(ca), cb_cal.to_geometric(cb))
            err = math.hypot(px - x, py - y) * 10
            print(f"    {name:16s} off by {err:4.1f} mm")
        except kin.UnreachableError:
            err = 99.0
            print(f"    {name:16s} doesn't fit at all")
        worst = max(worst, err)
    return worst


def check_marks(jog: Jogger, points: list[tuple[str, float, float]]) -> None:
    """Visit each mark with the (new) calibration so the person can see how close it lands."""
    for name, x, y in points:
        cmds = jog.commands_for(x, y)
        if cmds is None:
            print(f"    {name}: can't reach safely, skipping")
            continue
        print(f"    → {name}")
        jog.glide_to(*cmds, seconds=1.2)
        time.sleep(1.2)


# ------------------------------------------------------------------ templates


def write_templates(geom: kin.Geometry) -> list[Path]:
    """Write front and back target sheets as 1:1 SVGs (print at 100% / "actual size")."""
    TEMPLATE_DIR.mkdir(exist_ok=True)
    out = []
    pts = target_points(geom)
    for side in ("front", "back"):
        m = -1 if side == "back" else 1  # the back view is a mirror image
        x0, x1, y0, y1 = -60, 60, -25, 160  # page area in mm (panel coordinates)
        w, h = x1 - x0, y1 - y0

        def X(x_mm: float) -> float:
            return m * x_mm - x0

        def Y(y_mm: float) -> float:
            return y1 - y_mm

        parts = [
            f'<svg xmlns="http://www.w3.org/2000/svg" width="{w}mm" height="{h}mm" viewBox="0 0 {w} {h}" '
            f'font-family="Helvetica, Arial, sans-serif">',
            f'<rect x="0.5" y="0.5" width="{w - 1}" height="{h - 1}" fill="none" stroke="#bbb" stroke-width="0.3"/>',
        ]

        def cross(x_mm: float, y_mm: float, label: str, r: float = 2.0) -> None:
            cx, cy = X(x_mm), Y(y_mm)
            parts.append(f'<circle cx="{cx}" cy="{cy}" r="{r}" fill="none" stroke="#000" stroke-width="0.3"/>')
            parts.append(f'<line x1="{cx - r - 3}" y1="{cy}" x2="{cx + r + 3}" y2="{cy}" stroke="#000" stroke-width="0.2"/>')
            parts.append(f'<line x1="{cx}" y1="{cy - r - 3}" x2="{cx}" y2="{cy + r + 3}" stroke="#000" stroke-width="0.2"/>')
            parts.append(f'<text x="{cx + r + 1.5}" y="{cy - r - 1}" font-size="3.5">{label}</text>')

        # safe area
        rx0, rx1 = sorted((X(geom.x_min * 10), X(geom.x_max * 10)))
        parts.append(f'<rect x="{rx0}" y="{Y(geom.y_max * 10)}" width="{rx1 - rx0}" '
                     f'height="{(geom.y_max - geom.y_min) * 10}" fill="none" stroke="#999" '
                     f'stroke-width="0.3" stroke-dasharray="2 1.5"/>')
        for label, x, y in pts:
            cross(x * 10, y * 10, label.split()[0])
        cross(-geom.d / 2 * 10, 0, "A shaft", r=1.5)
        cross(geom.d / 2 * 10, 0, "B shaft", r=1.5)

        title = "FRONT (the side people see)" if side == "front" else "BACK (seen from behind, mirrored)"
        parts.append(f'<text x="6" y="10" font-size="4.5" font-weight="bold">Fly targets: {title}</text>')
        parts.append('<text x="6" y="16" font-size="3.5">Print at 100% (actual size).</text>')
        parts.append('<text x="6" y="21" font-size="3.5">Put both shaft crosshairs right over the servo shafts.</text>')
        # scale check bar
        sy = h - 8
        parts.append(f'<line x1="6" y1="{sy}" x2="56" y2="{sy}" stroke="#000" stroke-width="0.6"/>')
        for t in range(0, 51, 10):
            parts.append(f'<line x1="{6 + t}" y1="{sy - 2}" x2="{6 + t}" y2="{sy + 2}" stroke="#000" stroke-width="0.3"/>')
        parts.append(f'<text x="60" y="{sy + 1.2}" font-size="3.5">should measure 5 cm</text>')
        parts.append("</svg>")
        path = TEMPLATE_DIR / f"calibration_targets_{side}.svg"
        path.write_text("\n".join(parts), encoding="utf-8")
        out.append(path)
    return out


# ------------------------------------------------------------------ main


def main() -> None:
    p = argparse.ArgumentParser(description="Calibrate servos A and B by placing the fly on marked spots")
    p.add_argument("--template", action="store_true", help="just write the printable target sheets")
    p.add_argument("--from-behind", action="store_true", help="you're looking at the mechanism from behind the panel")
    p.add_argument("--no-servos", action="store_true", help="mock servos (to try the keys without hardware)")
    args = p.parse_args()

    cfg = load_config()
    if args.template:
        for path in write_templates(kin.Geometry.from_config(cfg)):
            print(f"wrote {path}")
        return

    servos = FlyServos(cfg, mock=args.no_servos)
    servos.release_all()
    jog = Jogger(servos)
    points = target_points(servos.geom)
    side = "BACK (mirror image)" if args.from_behind else "FRONT"
    print(f"Using the {side} target sheet. Links on, servo power on, Ctrl+C makes everything limp.")
    input("Press Enter to bring the fly to the middle > ")

    marks: list[tuple[str, float, float, float, float]] = []
    try:
        jog.start_at(points[0][1], points[0][2])
        for name, x, y in points:
            cmds = jog.commands_for(x, y)
            if cmds:
                jog.glide_to(*cmds)  # go roughly there; you fine-tune with the arrows
            result = place_on_mark(jog, name, args.from_behind)
            if result == "record":
                marks.append((name, x, y, jog.ca, jog.cb))
                print(f"  recorded {name}: servo A {jog.ca:.1f}°, servo B {jog.cb:.1f}°")
            elif result == "stop":
                break

        if not marks:
            print("No marks recorded, nothing to fit.")
            return

        # Each mark gives the real arm angles (from the kinematics) and the servo commands that produced them.
        thetas = [kin.inverse(servos.geom, x, y) for _, x, y, _, _ in marks]
        a = fit_servo(servos.a, [t[0] for t in thetas], [m[3] for m in marks])
        b = fit_servo(servos.b, [t[1] for t in thetas], [m[4] for m in marks])
        print("\nResult:")
        print(f"  servo A: offset_deg {a[0]:.1f}, direction {a[1]:+d}, gain {a[2]:.3f}"
              f"   (was {servos.a.offset_deg:.1f}, {servos.a.direction:+d}, {servos.a.gain:.3f})")
        print(f"  servo B: offset_deg {b[0]:.1f}, direction {b[1]:+d}, gain {b[2]:.3f}"
              f"   (was {servos.b.offset_deg:.1f}, {servos.b.direction:+d}, {servos.b.gain:.3f})")
        if len(marks) < 3:
            print("  (Fewer than 3 marks, so this is a rough fit. All 5 is best.)")
        print("  How well it fits the marks you recorded:")
        worst = report_errors(servos, marks, a, b)
        for name, (off, d, g) in (("A", a), ("B", b)):
            if not 0.8 <= g <= 1.25:
                print(f"  ! servo {name}'s gain is {g:.2f}, far from 1. A mark may have been recorded in the wrong "
                      f"place, or the template isn't lined up with the shafts.")
        if worst > 3:
            print("  ! Some marks are off by more than 3 mm. Check the template is at 100% scale and lined up.")

        if input("\nSave this to config.yaml? [y/N] > ").strip().lower() != "y":
            print("Not saved.")
            return
        for name, cal, (off, d, g) in (("servo_a", servos.a, a), ("servo_b", servos.b, b)):
            update_config_values(DEFAULT_CONFIG, name, {"offset_deg": round(off, 1), "direction": d, "gain": round(g, 3)})
            cal.offset_deg, cal.direction, cal.gain = off, d, g
        print("Saved.")

        if input("Visit every mark with the new calibration to check it? [Y/n] > ").strip().lower() != "n":
            check_marks(jog, points)
            check_marks(jog, points[:1])
    except KeyboardInterrupt:
        print("\nStopped. Nothing saved unless it said 'Saved.'")
    finally:
        servos.release_all()
        print("Servos limp.")


if __name__ == "__main__":
    main()
