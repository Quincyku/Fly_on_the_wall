"""Servo output through the PCA9685, with calibration and a mock mode.

    servo command (0–180°) = offset_deg + direction × gain × geometric angle

gain is 1.0 unless tools/calibrate_points.py measured that a servo turns a bit
more or less than one degree per commanded degree.

Base servos: the geometric angle is the arm direction (from +x, CCW).
Tip servo:   command = center_deg + direction × (desired heading − link heading).

Use FlyServos(cfg, mock=True) to run without hardware: it prints targets instead.
"""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Any

from motion import kinematics as kin
from motion.kinematics import Geometry, UnreachableError


@dataclass
class ServoCal:
    """Calibration for one servo (see config.yaml → servos)."""

    name: str
    channel: int
    offset_deg: float  # for the tip servo this is center_deg
    direction: int
    min_deg: float
    max_deg: float
    min_pulse_us: int
    max_pulse_us: int
    gain: float = 1.0  # servo degrees per geometric degree (measured by calibrate_points.py)

    @classmethod
    def from_config(cls, name: str, c: dict[str, Any]) -> "ServoCal":
        return cls(
            name=name,
            channel=int(c["channel"]),
            offset_deg=float(c.get("offset_deg", c.get("center_deg", 90.0))),
            direction=1 if c.get("direction", 1) >= 0 else -1,
            min_deg=float(c["min_deg"]),
            max_deg=float(c["max_deg"]),
            min_pulse_us=int(c["min_pulse_us"]),
            max_pulse_us=int(c["max_pulse_us"]),
            gain=float(c.get("gain", 1.0)),
        )

    def to_command(self, geometric_deg: float) -> float:
        return self.offset_deg + self.direction * self.gain * geometric_deg

    def to_geometric(self, command_deg: float) -> float:
        """The reverse of to_command: servo command → geometric angle."""
        return (command_deg - self.offset_deg) / (self.direction * self.gain)

    def in_limits(self, command: float) -> bool:
        return self.min_deg <= command <= self.max_deg

    def clamp(self, command: float) -> float:
        return min(max(command, self.min_deg), self.max_deg)


class _RealDriver:
    """Talks to the PCA9685 servo board over I2C via Adafruit ServoKit.

    Wiring (see README → Wiring):
        Pi pin 1 (3.3 V) → VCC    Pi pin 3 (SDA) → SDA
        Pi pin 5 (SCL)   → SCL    Pi pin 6 (GND) → GND
        Servo power: separate 5 V supply → the board's green V+ / GND screw terminal
        Channel 0 = servo A (left base), 1 = servo B (right base), 2 = tip servo
    """

    def __init__(self, cals: list[ServoCal], address: int, frequency: int):
        from adafruit_servokit import ServoKit  # imported here so laptops don't need it

        try:
            self.kit = ServoKit(channels=16, address=address, frequency=frequency)
        except (ValueError, OSError) as e:
            raise RuntimeError(
                f"Can't find the PCA9685 servo board at I2C address {hex(address)} ({e}).\n"
                "  * Is I2C turned on?  sudo raspi-config → Interface Options → I2C\n"
                "  * Run  i2cdetect -y 1  — you should see 40 in the grid.\n"
                "  * Check the 4 wires: VCC→pin 1, SDA→pin 3, SCL→pin 5, GND→pin 6.\n"
                "  * No hardware handy? Run with --no-servos."
            ) from e
        for c in cals:
            s = self.kit.servo[c.channel]
            s.set_pulse_width_range(c.min_pulse_us, c.max_pulse_us)
            s.actuation_range = 180

    def write(self, channel: int, command_deg: float) -> None:
        self.kit.servo[channel].angle = min(max(command_deg, 0.0), 180.0)

    def release(self, channel: int) -> None:
        self.kit.servo[channel].angle = None  # stop sending pulses (servo goes limp)


class _MockDriver:
    """Pretends to be the servo board. FlyServos prints what it would do."""

    def write(self, channel: int, command_deg: float) -> None:
        pass

    def release(self, channel: int) -> None:
        print(f"[mock servos] release channel {channel}")


class FlyServos:
    """Turns a fly pose (x, y, heading) into three servo commands and sends them."""

    def __init__(self, cfg: dict[str, Any], mock: bool = False):
        self.geom = Geometry.from_config(cfg)
        s = cfg["servos"]
        self.a = ServoCal.from_config("servo_a", s["servo_a"])
        self.b = ServoCal.from_config("servo_b", s["servo_b"])
        self.tip = ServoCal.from_config("tip", s["tip"])
        self.mock = mock
        self._print_period = 1.0 / max(0.1, cfg["motion"].get("mock_print_hz", 4))
        self._last_print = 0.0
        if mock:
            self.driver: Any = _MockDriver()
        else:
            self.driver = _RealDriver([self.a, self.b, self.tip], int(s["i2c_address"]), int(s["pwm_frequency"]))
        self.last_commands: dict[str, float] = {}

    # -- pose → commands ----------------------------------------------------

    def base_commands(self, x: float, y: float) -> tuple[float, float, float, float]:
        """Return (cmd_a, cmd_b, theta_a, theta_b). Raises UnreachableError if unsafe."""
        ta, tb = kin.check_safe(self.geom, x, y)
        ca, cb = self.a.to_command(ta), self.b.to_command(tb)
        if not self.a.in_limits(ca):
            raise UnreachableError(f"servo A would need {ca:.0f}° (limits {self.a.min_deg:.0f}–{self.a.max_deg:.0f})")
        if not self.b.in_limits(cb):
            raise UnreachableError(f"servo B would need {cb:.0f}° (limits {self.b.min_deg:.0f}–{self.b.max_deg:.0f})")
        return ca, cb, ta, tb

    def tip_command(self, x: float, y: float, theta_a: float, heading: float) -> tuple[float, float]:
        """Return (tip command, actual heading after clamping to the servo's range)."""
        heading = kin.clamp_heading(self.geom, heading)
        link = kin.left_link_heading(self.geom, x, y, theta_a)
        cmd = self.tip.to_command(kin.wrap180(heading - link))
        clamped = self.tip.clamp(cmd)
        actual = link + self.tip.to_geometric(clamped)
        return clamped, kin.wrap180(actual)

    def can_reach(self, x: float, y: float) -> bool:
        try:
            self.base_commands(x, y)
            return True
        except UnreachableError:
            return False

    # -- output ----------------------------------------------------------------

    def set_base(self, x: float, y: float) -> float:
        """Move the two base servos. Returns theta_a (needed for the tip). Raises if unsafe."""
        ca, cb, ta, _ = self.base_commands(x, y)
        self.driver.write(self.a.channel, ca)
        self.driver.write(self.b.channel, cb)
        self.last_commands.update(a=ca, b=cb)
        return ta

    def set_tip(self, x: float, y: float, theta_a: float, heading: float) -> float:
        cmd, actual = self.tip_command(x, y, theta_a, heading)
        self.driver.write(self.tip.channel, cmd)
        self.last_commands["tip"] = cmd
        return actual

    def set_pose(self, x: float, y: float, heading: float) -> None:
        """Move everything at once (used by tools; choreo staggers the tip itself)."""
        ta = self.set_base(x, y)
        self.set_tip(x, y, ta, heading)
        self.maybe_print(x, y, heading)

    def maybe_print(self, x: float, y: float, heading: float, force: bool = False) -> None:
        if not self.mock:
            return
        now = time.monotonic()
        if force or now - self._last_print >= self._print_period:
            self._last_print = now
            c = self.last_commands
            print(
                f"[mock servos] tip=({x:+.2f}, {y:.2f}) cm  heading={heading:+.0f}°   "
                f"A={c.get('a', 0):.0f}° B={c.get('b', 0):.0f}° tip={c.get('tip', 0):.0f}°"
            )

    def release_all(self) -> None:
        for c in (self.a, self.b, self.tip):
            try:
                self.driver.release(c.channel)
            except Exception:
                pass
