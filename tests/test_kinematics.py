"""Checks for the five-bar math. Run with:  python -m pytest tests"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from config import load_config  # noqa: E402
from motion import kinematics as kin  # noqa: E402
from motion.servos import FlyServos  # noqa: E402

GEOM = kin.Geometry()  # the default numbers from CLAUDE.md


def grid(n=13):
    for i in range(n):
        for j in range(n):
            x = GEOM.x_min + (GEOM.x_max - GEOM.x_min) * i / (n - 1)
            y = GEOM.y_min + (GEOM.y_max - GEOM.y_min) * j / (n - 1)
            yield x, y


def test_ik_then_fk_round_trip():
    for x, y in grid():
        ta, tb = kin.inverse(GEOM, x, y)
        px, py = kin.forward(GEOM, ta, tb)
        assert abs(px - x) < 0.01 and abs(py - y) < 0.01, (x, y, px, py)


def test_whole_safe_rectangle_passes_safety():
    for x, y in grid():
        kin.check_safe(GEOM, x, y)  # must not raise


def test_home_angles_look_right():
    ta, tb = kin.inverse(GEOM, 0.0, 9.0)
    assert 130 < ta < 140  # left elbow out to the left
    assert 40 < tb < 50  # right elbow out to the right
    assert abs(ta + tb - 180) < 1e-6  # symmetric


@pytest.mark.parametrize("x,y", [(0, 20), (0, 1), (5, 9), (-3.5, 9), (0, 5.9), (0, 12.1), (30, 30)])
def test_unsafe_points_rejected(x, y):
    with pytest.raises(kin.UnreachableError):
        kin.check_safe(GEOM, x, y)


def test_tip_angle_limit_rejects_nearly_straight_links():
    tight = kin.Geometry(y_max=13.5, max_tip_angle=150, min_tip_angle=60)
    with pytest.raises(kin.UnreachableError):
        kin.check_safe(tight, 0.0, 13.4)  # links nearly folded together


def test_default_calibration_reaches_almost_whole_rectangle():
    """Arms seated straight up: only small slivers at the two bottom corners are out of servo range."""
    servos = FlyServos(load_config(), mock=True)
    points = list(grid())
    missed = [(x, y) for x, y in points if not servos.can_reach(x, y)]
    assert all(y < 7.0 for _, y in missed), missed  # everything above the bottom 1 cm is reachable
    assert len(missed) <= 0.05 * len(points)
    assert servos.can_reach(0.0, 9.0)  # home


def test_tip_heading_math():
    servos = FlyServos(load_config(), mock=True)
    ta, _ = kin.inverse(servos.geom, 0.0, 9.0)
    for want in (-60, -20, 0, 30, 45):
        cmd, actual = servos.tip_command(0.0, 9.0, ta, want)
        assert abs(actual - want) < 1e-6
        assert servos.tip.min_deg <= cmd <= servos.tip.max_deg
