"""Record one utterance from the mic.

Two ways to decide when someone is talking:
  * record_utterance(): automatic, using webrtcvad (voice activity detection).
  * PushToTalk: press Enter to start and Enter to stop.

PushToTalk is driven by two threading.Events (start / stop). Later, the
Hall-sensor pickup ("lift the fly to talk") can set the same events instead
of the keyboard.
"""

from __future__ import annotations

import collections
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np

from audio.base import Mic


@dataclass
class Utterance:
    audio: np.ndarray  # int16, mono, at mic.sample_rate
    sample_rate: int
    ended_at: float  # time.monotonic() when the person stopped talking

    @property
    def seconds(self) -> float:
        return len(self.audio) / self.sample_rate


def record_utterance(
    mic: Mic,
    cfg: dict[str, Any],
    wait_timeout: float | None = None,
    on_speech_start: Callable[[], None] | None = None,
) -> Utterance | None:
    """Wait for speech, record until ~0.8 s of silence (or 15 s), and return it.

    Returns None if nobody started talking within `wait_timeout` seconds,
    or if the "speech" was just a short blip.
    """
    import webrtcvad

    v = cfg["vad"]
    vad = webrtcvad.Vad(int(v["aggressiveness"]))
    fms = mic.frame_ms
    start_frames = max(1, v["start_speech_ms"] // fms)
    end_frames = max(1, v["end_silence_ms"] // fms)
    max_frames = int(v["max_utterance_s"] * 1000 / fms)
    pre_roll: collections.deque[np.ndarray] = collections.deque(maxlen=max(1, v["pre_roll_ms"] // fms))

    deadline = None if wait_timeout is None else time.monotonic() + wait_timeout
    voiced_run = 0
    recorded: list[np.ndarray] = []
    silence_run = 0
    speaking = False

    while True:
        if not speaking and deadline is not None and time.monotonic() > deadline:
            return None
        frame = mic.read(timeout=0.2)
        if frame is None:
            continue
        is_speech = vad.is_speech(frame.tobytes(), mic.sample_rate)

        if not speaking:
            pre_roll.append(frame)
            voiced_run = voiced_run + 1 if is_speech else 0
            if voiced_run >= start_frames:
                speaking = True
                recorded = list(pre_roll)
                if on_speech_start:
                    on_speech_start()
            continue

        recorded.append(frame)
        silence_run = 0 if is_speech else silence_run + 1
        if silence_run >= end_frames or len(recorded) >= max_frames:
            ended = time.monotonic()
            voiced_ms = (len(recorded) - silence_run) * fms
            if voiced_ms < v["min_utterance_ms"]:
                # Just a click or a cough. Go back to waiting.
                speaking, voiced_run, silence_run, recorded = False, 0, 0, []
                pre_roll.clear()
                continue
            return Utterance(np.concatenate(recorded), mic.sample_rate, ended)


class PushToTalk:
    """Press Enter to start recording, Enter again to stop.

    `start` and `stop` are plain Events, so any trigger (keyboard now, the
    Hall-sensor pickup later) can drive it.
    """

    def __init__(self, cfg: dict[str, Any]):
        self.cfg = cfg
        self.start = threading.Event()
        self.stop = threading.Event()

    def _keyboard(self) -> None:
        input("  [push-to-talk] press Enter to talk… ")
        self.start.set()
        input("  [push-to-talk] recording — press Enter to stop ")
        self.stop.set()

    def record(self, mic: Mic, on_speech_start: Callable[[], None] | None = None) -> Utterance | None:
        self.start.clear()
        self.stop.clear()
        threading.Thread(target=self._keyboard, daemon=True).start()
        self.start.wait()
        if on_speech_start:
            on_speech_start()
        mic.flush()
        frames: list[np.ndarray] = []
        max_frames = int(self.cfg["vad"]["max_utterance_s"] * 1000 / mic.frame_ms)
        while not self.stop.is_set() and len(frames) < max_frames:
            f = mic.read(timeout=0.1)
            if f is not None:
                frames.append(f)
        if not frames:
            return None
        return Utterance(np.concatenate(frames), mic.sample_rate, time.monotonic())
