"""Five-bar linkage math: servo angles <-> tip position, plus safety checks.

Coordinates are centimeters in the plane of the panel. The origin is midway
between the two base servo shafts, +x is right, +y is up (away from servos).

    servo A (left)  at (-d/2, 0)  --arm L1-->  elbow C  --link L2-->  tip P
    servo B (right) at (+d/2, 0)  --arm L1-->  elbow D  --link L2-->  tip P

Arm angles are measured from +x, counter-clockwise, in degrees.
Fly "heading" is a different convention: 0 = facing up (+y), CCW positive.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any


class UnreachableError(ValueError):
    """Raised when a target is outside the safe area or the linkage can't reach it."""


@dataclass(frozen=True)
class Geometry:
    """Lengths and safety limits of the mechanism (see config.yaml → geometry)."""

    d: float = 4.0
    L1: float = 6.0
    L2: float = 8.0
    x_min: float = -3.0
    x_max: float = 3.0
    y_min: float = 6.0
    y_max: float = 12.0
    min_tip_angle: float = 30.0
    max_tip_angle: float = 150.0
    heading_min: float = -90.0
    heading_max: float = 90.0

    @classmethod
    def from_config(cls, cfg: dict[str, Any]) -> "Geometry":
        g = cfg["geometry"]
        return cls(
            d=g["servo_spacing"],
            L1=g["arm_length"],
            L2=g["link_length"],
            x_min=g["safe_x"][0],
            x_max=g["safe_x"][1],
            y_min=g["safe_y"][0],
            y_max=g["safe_y"][1],
            min_tip_angle=g["tip_link_angle"][0],
            max_tip_angle=g["tip_link_angle"][1],
            heading_min=g["heading_limits"][0],
            heading_max=g["heading_limits"][1],
        )

    @property
    def A(self) -> tuple[float, float]:
        return (-self.d / 2.0, 0.0)

    @property
    def B(self) -> tuple[float, float]:
        return (self.d / 2.0, 0.0)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def wrap180(deg: float) -> float:
    """Wrap an angle into (-180, 180]."""
    deg = (deg + 180.0) % 360.0 - 180.0
    return 180.0 if deg == -180.0 else deg


def heading_of_vector(dx: float, dy: float) -> float:
    """Direction of a vector in the fly-heading convention (0 = up, CCW +)."""
    return wrap180(math.degrees(math.atan2(dy, dx)) - 90.0)


def in_rectangle(geom: Geometry, x: float, y: float) -> bool:
    return geom.x_min <= x <= geom.x_max and geom.y_min <= y <= geom.y_max


def clamp_to_rectangle(geom: Geometry, x: float, y: float) -> tuple[float, float]:
    return (min(max(x, geom.x_min), geom.x_max), min(max(y, geom.y_min), geom.y_max))


def clamp_heading(geom: Geometry, heading: float) -> float:
    return min(max(heading, geom.heading_min), geom.heading_max)


# ---------------------------------------------------------------------------
# Kinematics
# ---------------------------------------------------------------------------

def inverse(geom: Geometry, x: float, y: float) -> tuple[float, float]:
    """Tip (x, y) → (theta_A, theta_B) in degrees. Raises UnreachableError.

    For each base servo S:  r = |P - S|,  phi = atan2(P - S),
    alpha = acos((L1² + r² - L2²) / (2·L1·r)).
    Servo A uses phi + alpha (elbow out to the left),
    servo B uses phi - alpha (elbow out to the right).
    """
    angles = []
    for (sx, sy), sign in ((geom.A, +1.0), (geom.B, -1.0)):
        r = math.hypot(x - sx, y - sy)
        if not (geom.L2 - geom.L1 < r < geom.L1 + geom.L2):
            raise UnreachableError(f"({x:.2f}, {y:.2f}) is out of the linkage's reach")
        phi = math.atan2(y - sy, x - sx)
        cos_a = (geom.L1**2 + r**2 - geom.L2**2) / (2.0 * geom.L1 * r)
        alpha = math.acos(max(-1.0, min(1.0, cos_a)))
        angles.append(math.degrees(phi + sign * alpha))
    return angles[0], angles[1]


def elbows(geom: Geometry, theta_a: float, theta_b: float) -> tuple[tuple[float, float], tuple[float, float]]:
    """Elbow positions C (left) and D (right) for the given arm angles."""
    ax, ay = geom.A
    bx, by = geom.B
    ta, tb = math.radians(theta_a), math.radians(theta_b)
    C = (ax + geom.L1 * math.cos(ta), ay + geom.L1 * math.sin(ta))
    D = (bx + geom.L1 * math.cos(tb), by + geom.L1 * math.sin(tb))
    return C, D


def forward(geom: Geometry, theta_a: float, theta_b: float) -> tuple[float, float]:
    """Arm angles → tip (x, y): intersect two circles of radius L2, keep the higher one."""
    C, D = elbows(geom, theta_a, theta_b)
    dx, dy = D[0] - C[0], D[1] - C[1]
    dist = math.hypot(dx, dy)
    if dist == 0 or dist > 2 * geom.L2:
        raise UnreachableError("links can't meet for these servo angles")
    # The two circles have equal radius, so the intersections sit on the
    # perpendicular bisector of C-D.
    mx, my = (C[0] + D[0]) / 2.0, (C[1] + D[1]) / 2.0
    h = math.sqrt(max(0.0, geom.L2**2 - (dist / 2.0) ** 2))
    ux, uy = -dy / dist, dx / dist  # unit vector perpendicular to C-D
    p1 = (mx + h * ux, my + h * uy)
    p2 = (mx - h * ux, my - h * uy)
    return p1 if p1[1] >= p2[1] else p2


def tip_link_angle(geom: Geometry, x: float, y: float, theta_a: float, theta_b: float) -> float:
    """Angle (degrees) between the two links where they meet at the tip."""
    C, D = elbows(geom, theta_a, theta_b)
    v1 = (C[0] - x, C[1] - y)
    v2 = (D[0] - x, D[1] - y)
    cos_t = (v1[0] * v2[0] + v1[1] * v2[1]) / (math.hypot(*v1) * math.hypot(*v2))
    return math.degrees(math.acos(max(-1.0, min(1.0, cos_t))))


def left_link_heading(geom: Geometry, x: float, y: float, theta_a: float) -> float:
    """Heading of the left link C → P (the tip servo rides on this link)."""
    ax, ay = geom.A
    ta = math.radians(theta_a)
    cx, cy = ax + geom.L1 * math.cos(ta), ay + geom.L1 * math.sin(ta)
    return heading_of_vector(x - cx, y - cy)


def check_safe(geom: Geometry, x: float, y: float) -> tuple[float, float]:
    """Return (theta_A, theta_B) if (x, y) is safe, otherwise raise UnreachableError.

    Safe means: inside the safe rectangle, reachable, and the links meet at the
    tip at an angle between min_tip_angle and max_tip_angle (away from the
    straight/folded positions where the motion gets jerky).
    Servo limits are checked separately in servos.py, because they depend on
    calibration.
    """
    if not in_rectangle(geom, x, y):
        raise UnreachableError(f"({x:.2f}, {y:.2f}) is outside the safe rectangle")
    ta, tb = inverse(geom, x, y)
    ang = tip_link_angle(geom, x, y, ta, tb)
    if not (geom.min_tip_angle <= ang <= geom.max_tip_angle):
        raise UnreachableError(f"({x:.2f}, {y:.2f}) puts the links at {ang:.0f}° (too straight/folded)")
    return ta, tb
