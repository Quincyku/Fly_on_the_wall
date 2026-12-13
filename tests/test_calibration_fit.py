"""Checks that calibrate_points.py recovers a servo's real calibration from five marks."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from motion import kinematics as kin  # noqa: E402
from motion.servos import ServoCal  # noqa: E402
from tools.calibrate_points import fit_servo, target_points  # noqa: E402

GEOM = kin.Geometry()


def _cal(offset: float, direction: int, gain: float) -> ServoCal:
    return ServoCal("s", 0, offset, direction, 0, 180, 500, 2500, gain)


def _recover(true: ServoCal, start: ServoCal, which: int):
    """Pretend the person put the fly on every mark perfectly; fit from those commands."""
    pts = target_points(GEOM)
    thetas = [kin.inverse(GEOM, x, y)[which] for _, x, y in pts]
    commands = [true.to_command(t) for t in thetas]
    return fit_servo(start, thetas, commands)


def test_recovers_offset_direction_and_gain() -> None:
    start = _cal(-45, 1, 1.0)  # the rough guess in config.yaml
    for true in (_cal(-52.0, 1, 1.07), _cal(225.0, -1, 0.94), _cal(-38.5, 1, 1.0)):
        off, d, g = _recover(true, start, which=0)
        assert d == true.direction
        assert abs(off - true.offset_deg) < 0.01
        assert abs(g - true.gain) < 1e-4


def test_one_mark_only_fixes_the_offset() -> None:
    start = _cal(45, 1, 1.0)
    true = _cal(51.0, 1, 1.0)
    t = kin.inverse(GEOM, 0, 9)[1]
    off, d, g = fit_servo(start, [t], [true.to_command(t)])
    assert (round(off, 3), d, g) == (51.0, 1, 1.0)


def test_round_trip_through_to_geometric() -> None:
    c = _cal(-47.0, -1, 1.05)
    for theta in (20.0, 90.0, 160.0):
        assert abs(c.to_geometric(c.to_command(theta)) - theta) < 1e-9
