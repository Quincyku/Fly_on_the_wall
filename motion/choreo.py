"""The fly's motion behaviors, running in their own thread at ~50 Hz.

Other code never moves servos directly. It sends commands:

    motion.idle()          rest, twitch, groom, hop around
    motion.listen()        hold perfectly still (keeps servo noise out of the mic)
    motion.think()         small twitches and quick look-arounds
    motion.talk_start()    jitter in place, following motion.loudness(...)
    motion.loudness(0.7)   current speech loudness, 0–1 (called many times a second)
    motion.sentence_end()  dart to a new spot, then a short beat  → returns an Event
    motion.home()          smooth move to home                    → returns an Event

How it works: the thread keeps a short "plan" (a list of Moves). Each Move is
"go to this pose over this many seconds". When the plan runs out, the current
mode makes up the next few moves. A new command throws the old plan away, so
the fly reacts immediately.
"""

from __future__ import annotations

import math
import queue
import random
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable

from motion import kinematics as kin
from motion.kinematics import UnreachableError
from motion.servos import FlyServos


@dataclass
class Pose:
    x: float
    y: float
    heading: float


@dataclass
class Move:
    """Go to `target` over `duration` seconds. style: 'snap' (fast ease-out) or 'smooth'."""

    target: Pose
    duration: float
    style: str = "snap"


def _hold(pose: Pose, seconds: float) -> Move:
    return Move(Pose(pose.x, pose.y, pose.heading), seconds, "hold")


def _ease(style: str, u: float) -> float:
    u = min(max(u, 0.0), 1.0)
    if style == "smooth":
        return 0.5 - 0.5 * math.cos(math.pi * u)
    if style == "snap":
        return 1.0 - (1.0 - u) ** 3  # fast start, soft landing
    return 1.0  # hold


# The small "fidget" moves that motion.size scales (darts are set separately by motion.dart).
_SIZE_SCALED = [
    ("twitch", "distance"), ("twitch", "heading"),
    ("groom", "heading"),
    ("turn", "angle"),
    ("think", "look_angle"),
    ("talk", "jitter_distance"), ("talk", "jitter_heading"),
]


def _apply_size(motion_cfg: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of the motion settings with the fidget moves multiplied by motion.size."""
    import copy

    m = copy.deepcopy(motion_cfg)
    size = float(m.get("size", 1.0))
    for block, key in _SIZE_SCALED:
        v = m[block][key]
        m[block][key] = [x * size for x in v] if isinstance(v, list) else v * size
    return m


class Choreographer:
    """Owns the motion thread. All public methods are safe to call from any thread."""

    def __init__(self, cfg: dict[str, Any], servos: FlyServos, seed: int | None = None):
        self.cfg = _apply_size(cfg["motion"])
        self.servos = servos
        self.geom = servos.geom
        self.rng = random.Random(seed)
        hx, hy, hh = cfg["geometry"]["home"]
        self.home_pose = Pose(hx, hy, hh)
        self.relax_while_listening = bool(cfg["servos"].get("relax_while_listening", False))

        self.pose = Pose(hx, hy, hh)  # where the fly is right now
        self._cmd_q: queue.Queue = queue.Queue()
        self._plan: deque[Move] = deque()
        self._move: Move | None = None
        self._move_from = self.pose
        self._move_t0 = 0.0
        self._plan_done: threading.Event | None = None
        self.mode = "hold"
        self._loudness = 0.0
        self._talk_anchor = self.pose
        self._relaxed = False
        self._running = False
        self._thread: threading.Thread | None = None
        self._last_written: tuple[float, float, float] | None = None

    # ------------------------------------------------------------------ API

    def start(self) -> None:
        self._running = True
        self._thread = threading.Thread(target=self._run, name="motion", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._running = False
        if self._thread:
            self._thread.join(timeout=1.0)

    def idle(self) -> None:
        self._send("idle")

    def listen(self) -> None:
        self._send("listen")

    def think(self) -> None:
        self._send("think")

    def talk_start(self) -> None:
        self._send("talk")

    def loudness(self, value: float) -> None:
        """Latest speech loudness (0–1). Not queued, so it never lags."""
        self._loudness = float(value)

    def sentence_end(self) -> threading.Event:
        return self._send("sentence_end", wait=True)

    def home(self) -> threading.Event:
        return self._send("home", wait=True)

    def wake(self) -> threading.Event:
        return self._send("wake", wait=True)

    def confused(self) -> threading.Event:
        return self._send("confused", wait=True)

    def dart(self) -> threading.Event:
        return self._send("dart", wait=True)

    def goto(self, x: float, y: float, heading: float, duration: float) -> threading.Event:
        return self._send("goto", wait=True, arg=(Pose(x, y, heading), duration))

    def _send(self, name: str, wait: bool = False, arg: Any = None) -> threading.Event:
        done = threading.Event()
        self._cmd_q.put((name, arg, done if wait else None))
        if not wait:
            done.set()
        return done

    # ------------------------------------------------------------ the loop

    def _run(self) -> None:
        period = 1.0 / float(self.cfg.get("rate_hz", 50))
        next_tick = time.monotonic()
        self._write(self.pose, force=True)
        while self._running:
            now = time.monotonic()
            self._handle_commands(now)
            self._step(now)
            next_tick += period
            delay = next_tick - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            else:
                next_tick = time.monotonic()  # we fell behind; don't try to catch up

    def _handle_commands(self, now: float) -> None:
        while True:
            try:
                name, arg, done = self._cmd_q.get_nowait()
            except queue.Empty:
                return
            # A new command replaces whatever was planned.
            self._finish_plan_event()
            self._plan.clear()
            self._move = None
            self._plan_done = done
            self._unrelax()
            self._start_command(name, arg)

    def _finish_plan_event(self) -> None:
        if self._plan_done is not None:
            self._plan_done.set()
            self._plan_done = None

    def _start_command(self, name: str, arg: Any) -> None:
        p = self.pose
        if name in ("idle", "think"):
            self.mode = name
        elif name == "listen":
            self.mode = "listen"
            moves: list[Move] = []
            if self.cfg["listen"].get("perk_up", True):
                moves += self._twitch(p, n_moves=2)
            face = Pose(p.x, p.y, self.rng.uniform(-8, 8))
            moves.append(Move(face, self.cfg["listen"]["face_center_time"], "smooth"))
            self._plan.extend(moves)
        elif name == "talk":
            self.mode = "talk"
            self._talk_anchor = Pose(p.x, p.y, p.heading)
        elif name == "sentence_end":
            self.mode = "hold"
            self._plan.extend(self._dart(p, settle=False))
            last = self._plan[-1].target if self._plan else p
            self._plan.append(_hold(last, self.rng.uniform(*self.cfg["sentence_end"]["beat"])))
        elif name == "dart":
            self.mode = "hold"
            self._plan.extend(self._dart(p))
        elif name == "home":
            self.mode = "hold"
            self._plan.append(Move(self.home_pose, self.cfg["home_duration"], "smooth"))
        elif name == "goto":
            self.mode = "hold"
            target, duration = arg
            self._plan.append(Move(target, duration, "smooth"))
        elif name == "wake":
            self.mode = "hold"
            self._plan.extend(self._twitch(p) + self._groom(p, 0.5) + self._twitch(p))
        elif name == "confused":
            self.mode = "hold"
            tilt = Pose(p.x, p.y, kin.clamp_heading(self.geom, p.heading + self.rng.choice([-20, 20])))
            self._plan.extend([Move(tilt, 0.12), _hold(tilt, 0.5), Move(p, 0.2, "smooth")])

    def _step(self, now: float) -> None:
        # Start the next move if there isn't one running.
        if self._move is None:
            if not self._plan:
                self._finish_plan_event()
                self._plan.extend(self._behavior(self.pose))
            if self._plan:
                self._move = self._plan.popleft()
                self._move_from = Pose(self.pose.x, self.pose.y, self.pose.heading)
                self._move_t0 = now
            else:
                return

        mv = self._move
        if mv.style == "hold":
            if now - self._move_t0 >= mv.duration:
                self._move = None
            if self.mode == "listen" and self.relax_while_listening and not self._relaxed and not self._plan:
                self.servos.release_all()
                self._relaxed = True
            return

        # Interpolate. The tip (heading) lags by tip_stagger so the three
        # servos don't all start a big move in the same instant.
        elapsed = now - self._move_t0
        stagger = self.cfg.get("tip_stagger_ms", 20) / 1000.0
        dur = max(mv.duration, 1e-3)
        u_pos = _ease(mv.style, elapsed / dur)
        u_head = _ease(mv.style, (elapsed - stagger) / dur)
        a, b = self._move_from, mv.target
        dh = kin.wrap180(b.heading - a.heading)
        new = Pose(a.x + (b.x - a.x) * u_pos, a.y + (b.y - a.y) * u_pos, a.heading + dh * u_head)
        self._write(new)
        if elapsed >= mv.duration + stagger:
            self._move = None

    def _write(self, pose: Pose, force: bool = False) -> None:
        key = (round(pose.x, 3), round(pose.y, 3), round(pose.heading, 1))
        if not force and key == self._last_written:
            return
        try:
            ta = self.servos.set_base(pose.x, pose.y)
            pose.heading = self.servos.set_tip(pose.x, pose.y, ta, pose.heading)
            self.pose = pose
            self._last_written = key
            self.servos.maybe_print(pose.x, pose.y, pose.heading)
        except UnreachableError as e:
            # Never move into an unsafe spot. Drop this move and hold.
            print(f"[motion] skipped unsafe target: {e}")
            self._move = None

    def _unrelax(self) -> None:
        if self._relaxed:
            self._relaxed = False
            self._write(self.pose, force=True)

    # ------------------------------------------------------ behavior plans

    def _behavior(self, p: Pose) -> list[Move]:
        """What to do next when the plan is empty, based on the current mode."""
        c = self.cfg
        if self.mode == "idle":
            moves = [_hold(p, self.rng.uniform(*c["idle"]["rest"]))]
            choice = self._weighted(c["idle"]["weights"])
            moves += {"twitch": self._twitch, "groom": self._groom, "dart": self._dart_chain, "turn": self._turn}[choice](p)
            return moves
        if self.mode == "think":
            moves = [_hold(p, self.rng.uniform(*c["think"]["interval"]))]
            if self.rng.random() < c["think"]["look_chance"]:
                look = Pose(p.x, p.y, kin.clamp_heading(self.geom, p.heading + self.rng.choice([-1, 1]) * c["think"]["look_angle"]))
                moves += [Move(look, c["think"]["look_time"]), _hold(look, 0.25), Move(p, c["think"]["look_time"])]
            else:
                moves += self._twitch(p)
            return moves
        if self.mode == "talk":
            return self._talk_jitter()
        return [_hold(p, 0.1)]  # listen / hold: stay still, check again soon

    def _weighted(self, weights: dict[str, float]) -> str:
        r = self.rng.random() * sum(weights.values())
        for k, w in weights.items():
            r -= w
            if r <= 0:
                return k
        return next(iter(weights))

    def _safe_pose(self, x: float, y: float, heading: float) -> Pose | None:
        x, y = kin.clamp_to_rectangle(self.geom, x, y)
        if not self.servos.can_reach(x, y):
            return None
        return Pose(x, y, kin.clamp_heading(self.geom, heading))

    def _twitch(self, p: Pose, n_moves: int | None = None) -> list[Move]:
        c = self.cfg["twitch"]
        n = n_moves or self.rng.randint(*c["moves"])
        moves = []
        for _ in range(n - 1):
            dist = self.rng.uniform(*c["distance"])
            ang = self.rng.uniform(0, 2 * math.pi)
            q = self._safe_pose(p.x + dist * math.cos(ang), p.y + dist * math.sin(ang),
                                p.heading + self.rng.uniform(-c["heading"], c["heading"]))
            if q:
                moves.append(Move(q, c["move_time"]))
        moves.append(Move(Pose(p.x, p.y, p.heading), c["move_time"]))  # end back where we started
        return moves

    def _groom(self, p: Pose, duration: float | None = None) -> list[Move]:
        c = self.cfg["groom"]
        total = duration or c["duration"]
        moves, t, side = [], 0.0, 1
        while t < total:
            h = kin.clamp_heading(self.geom, p.heading + side * self.rng.uniform(0.5, 1.0) * c["heading"])
            moves.append(Move(Pose(p.x, p.y, h), c["move_time"]))
            side, t = -side, t + c["move_time"]
        moves.append(Move(Pose(p.x, p.y, p.heading), c["move_time"]))
        return moves

    def _turn(self, p: Pose) -> list[Move]:
        c = self.cfg["turn"]
        h = p.heading + self.rng.choice([-1, 1]) * self.rng.uniform(*c["angle"])
        if not (self.geom.heading_min <= h <= self.geom.heading_max):
            h = p.heading - (h - p.heading)  # turn the other way instead
        return [Move(Pose(p.x, p.y, kin.clamp_heading(self.geom, h)), c["duration"])]

    def _dart(self, p: Pose, settle: bool = True) -> list[Move]:
        """Zip to a new spot anywhere in the safe area, facing roughly where it's going.

        Targets are picked evenly over the whole area (at distance[0]–distance[1] cm
        from here), so the fly roams everywhere and doesn't get stuck in a corner.
        The trip time comes from the speed setting, so long darts take a bit longer.
        """
        c = self.cfg["dart"]
        g = self.geom
        lo, hi = c["distance"]
        best = None  # fallback: the farthest reachable spot we saw
        target = None
        for _ in range(60):
            tx, ty = self.rng.uniform(g.x_min, g.x_max), self.rng.uniform(g.y_min, g.y_max)
            d = math.hypot(tx - p.x, ty - p.y)
            if d < 0.5 or not self.servos.can_reach(tx, ty):
                continue
            if lo <= d <= hi:
                target = (tx, ty, d)
                break
            if best is None or (d > best[2] and d <= hi):
                best = (tx, ty, d)
        target = target or best
        if target is None:
            return [Move(self.home_pose, 0.3, "smooth")]
        tx, ty, d = target
        ux, uy = (tx - p.x) / d, (ty - p.y) / d
        heading = kin.heading_of_vector(ux, uy) + self.rng.gauss(0, c["heading_noise"] / 2)
        if not (g.heading_min <= heading <= g.heading_max):
            # Flying "downward": a fly would just turn its head, so mirror toward up.
            heading = kin.wrap180(180 - heading) if heading > 0 else kin.wrap180(-180 - heading)
        heading = kin.clamp_heading(g, heading)
        duration = max(c["min_duration"], d / self.rng.uniform(*c["speed"]))
        moves = [Move(Pose(tx, ty, heading), duration)]
        if settle:
            moves.append(_hold(moves[0].target, self.rng.uniform(*c["settle"])))
        return moves

    def _dart_chain(self, p: Pose) -> list[Move]:
        """Idle zipping: 1–3 darts in a row with only a quick pause between them."""
        c = self.cfg["dart"]
        moves: list[Move] = []
        here = p
        n = self.rng.randint(*c.get("chain", [1, 1]))
        for i in range(n):
            hop = self._dart(here, settle=False)
            moves += hop
            here = hop[-1].target
            last = i == n - 1
            moves.append(_hold(here, self.rng.uniform(*(c["settle"] if last else c["chain_pause"]))))
        return moves

    def _talk_jitter(self) -> list[Move]:
        c = self.cfg["talk"]
        a = self._talk_anchor
        loud = self._loudness
        thr = c["loudness_threshold"]
        if loud < thr:
            # Quiet between words: drift back to the anchor and hold.
            if abs(self.pose.x - a.x) + abs(self.pose.y - a.y) > 0.01:
                return [Move(a, c["jitter_move_time"]), _hold(a, 0.03)]
            return [_hold(a, 0.03)]
        k = min(1.0, (loud - thr) / max(1e-3, 1.0 - thr))  # 0..1 above the threshold
        lo, hi = c["jitter_distance"]
        dist = lo + (hi - lo) * k
        ang = self.rng.uniform(0, 2 * math.pi)
        q = self._safe_pose(a.x + dist * math.cos(ang), a.y + dist * math.sin(ang),
                            a.heading + self.rng.uniform(-1, 1) * c["jitter_heading"] * (0.5 + 0.5 * k))
        interval = self.rng.uniform(*c["interval"])
        if q is None:
            return [_hold(a, interval)]
        mt = c["jitter_move_time"]
        return [Move(q, mt), _hold(q, max(0.0, interval - mt))]
