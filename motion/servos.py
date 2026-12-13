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
    """Talks to the PCA9685 over I2C via Adafruit ServoKit."""

    def __init__(self, cals: list[ServoCal], address: int, frequency: int):
        from adafruit_servokit import ServoKit  # imported here so laptops don't need it

        self.kit = ServoKit(channels=16, address=address, frequency=frequency)
        for c in cals:
            s = self.kit.servo[c.channel]
            s.set_pulse_width_range(c.min_pulse_us, c.max_pulse_us)
            s.actuation_range = 180

    def write(self, channel: int, command_deg: float) -> None:
        self.kit.servo[channel].angle = min(max(command_deg, 0.0), 180.0)

    def release(self, channel: int) -> None:
        self.kit.servo[channel].angle = None  # stop sending pulses (servo goes limp)


class _PiPwmDriver:
    """Drives all three servos straight from the Pi 5's hardware PWM (no servo board).

    Pi 5 hardware PWM pins we can use (the speaker amp needs GPIO 18/19):
        channel 0 (servo A)   → GPIO 12, pin 32   (set up by the overlay below)
        channel 1 (servo B)   → GPIO 13, pin 33   (set up by the overlay below)
        channel 2 (tip servo) → GPIO 14, pin 8    (switched to PWM here with `pinctrl`)
    Needs this line in /boot/firmware/config.txt (then reboot):
        dtoverlay=pwm-2chan,pin=12,func=4,pin2=13,func2=4
    Hardware PWM is steady, so the servos don't jitter.
    """

    PERIOD_NS = 20_000_000  # 50 Hz
    # servo channel → (PWM channel on the RP1 chip, GPIO number, header pin)
    PINS = {0: (0, 12, 32), 1: (1, 13, 33), 2: (2, 14, 8)}

    def __init__(self, cals: list[ServoCal]):
        import glob
        import os
        import subprocess

        self.cals = {c.channel: c for c in cals}
        chips = sorted(glob.glob("/sys/class/pwm/pwmchip*"))
        # The header pins belong to the chip with 4 channels (the RP1 PWM block).
        chip = next((c for c in chips if open(os.path.join(c, "npwm")).read().strip() == "4"), None)
        if chip is None:
            raise RuntimeError(
                "No hardware PWM found. Add 'dtoverlay=pwm-2chan,pin=12,func=4,pin2=13,func2=4' "
                "to /boot/firmware/config.txt and reboot (see README → 'Servos straight on the Pi')."
            )
        self.chip = chip
        self.paths: dict[int, str] = {}
        self._warned: set[int] = set()
        for servo_ch in sorted(self.cals):
            if servo_ch not in self.PINS:
                continue
            pwm_ch, gpio, _ = self.PINS[servo_ch]
            if gpio == 14:
                # Not covered by the overlay: switch GPIO 14 to its PWM function (alt 0) now.
                subprocess.run(["pinctrl", "set", "14", "a0", "pn"], check=True)
            p = os.path.join(chip, f"pwm{pwm_ch}")
            if not os.path.exists(p):
                with open(os.path.join(chip, "export"), "w") as f:
                    f.write(str(pwm_ch))
                for _ in range(50):  # udev needs a moment to fix the permissions
                    if os.access(os.path.join(p, "period"), os.W_OK):
                        break
                    time.sleep(0.02)
            self._set(p, "period", self.PERIOD_NS)
            self.paths[servo_ch] = p

    @staticmethod
    def _set(path: str, name: str, value: int) -> None:
        with open(f"{path}/{name}", "w") as f:
            f.write(str(value))

    def write(self, channel: int, command_deg: float) -> None:
        p = self.paths.get(channel)
        if p is None:
            if channel not in self._warned:
                print(f"[servos] channel {channel} has no Pi PWM pin; ignoring it")
                self._warned.add(channel)
            return
        c = self.cals[channel]
        cmd = min(max(command_deg, 0.0), 180.0)
        pulse_us = c.min_pulse_us + (c.max_pulse_us - c.min_pulse_us) * cmd / 180.0
        self._set(p, "duty_cycle", int(pulse_us * 1000))
        self._set(p, "enable", 1)

    def release(self, channel: int) -> None:
        p = self.paths.get(channel)
        if p is not None:
            self._set(p, "enable", 0)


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
        driver = s.get("driver", "pca9685")
        if mock:
            self.driver: Any = _MockDriver()
        elif driver == "pi_pwm":
            self.driver = _PiPwmDriver([self.a, self.b, self.tip])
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
