"""Hear the elevator itself: the beep it makes each time it passes a floor.

What the beep is, measured on two recordings made in the cabin and at the landing on
13 December 2026: a stack of tones 375 Hz apart (1875, 2250, 2625, 3000, 3375 Hz...),
loudest at 2250, 2625 and 3000 Hz, about a quarter of a second long. While the cabin
moves there is one every 2.3 seconds.

The detector looks for that stack and nothing else, so voices, the doors, and the other
tones of the elevator do not set it off. It found every beep in both recordings (2 and 4)
and nothing else. Two recordings from a phone are little to go on: check it again with
the Pi's own microphone.

Try it on a recording (a .wav file, any sample rate, mono or stereo):
    python fly_integration/elevator_sounds.py my_recording.wav
"""

from __future__ import annotations

import sys
import threading
import time
import wave

import numpy as np

F0 = 375.0                      # the beep's tones are this far apart
MAIN = (6, 7, 8)                # 2250, 2625, 3000 Hz: the loudest ones
ALL = (5, 6, 7, 8, 9)           # 1875 ... 3375 Hz


class BeepDetector:
    """Feed it microphone frames; it says when a floor beep starts."""

    def __init__(self, sample_rate: int = 16000, frame_ms: int = 30, min_ms: int = 120, refractory_s: float = 1.0):
        self.sr = sample_rate
        self.hop = sample_rate * frame_ms // 1000
        self.win = np.hanning(2 * self.hop).astype(np.float32)
        f = np.fft.rfftfreq(2 * self.hop, 1 / sample_rate)
        self._peak = {h: (f >= h * F0 - 30) & (f <= h * F0 + 30) for h in ALL}                     # on a tone
        self._gap = {h: (abs(f - (h - .5) * F0) <= 50) | (abs(f - (h + .5) * F0) <= 50) for h in ALL}   # between tones
        self._floor = (f > 1500) & (f < 4000)
        self.prev = np.zeros(self.hop, dtype=np.float32)
        self.need = max(2, round(min_ms / frame_ms))    # this many frames in a row
        self.refractory = refractory_s
        self.run = self.miss = 0
        self.fired = False
        self.seconds = 0.0                              # how much audio it has heard
        self.last = -1e9
        self.beeps: list[float] = []                    # when each beep started, in seconds of audio heard
        self.clock: list[float] = []                    # the same moments by time.monotonic()
        self._lock = threading.Lock()

    def _looks_like_the_beep(self, X: np.ndarray) -> bool:
        ratio = {h: X[self._peak[h]].max() / (X[self._gap[h]].mean() + 1e-6) for h in ALL}
        strength = np.mean([X[self._peak[h]].max() for h in MAIN]) / (np.median(X[self._floor]) + 1e-6)
        return sum(ratio[h] > 4 for h in MAIN) >= 2 and sum(ratio[h] > 2.5 for h in ALL) >= 4 and strength > 8

    def feed(self, frame: np.ndarray) -> bool:
        """One frame of int16 samples. True at the moment a beep is recognised."""
        x = np.asarray(frame, dtype=np.float32).ravel()
        if len(x) != self.hop:
            return False
        X = np.abs(np.fft.rfft(np.concatenate([self.prev, x]) * self.win))
        self.prev = x
        self.seconds += len(x) / self.sr
        if self._looks_like_the_beep(X):
            self.run, self.miss = self.run + 1, 0
            if self.run >= self.need and not self.fired and self.seconds - self.last > self.refractory:
                self.fired, self.last = True, self.seconds
                with self._lock:
                    self.beeps.append(round(self.seconds - self.run * len(x) / self.sr, 2))
                    self.clock.append(time.monotonic())
                return True
        else:
            self.miss += 1
            if self.miss > 1:                           # one odd frame inside a beep is forgiven
                self.run, self.fired = 0, False
        return False

    def since(self, t0: float) -> list[float]:
        """Beeps heard since `t0` (a time.monotonic() value), as seconds after t0."""
        with self._lock:
            return [round(c - t0, 1) for c in self.clock if c >= t0]


def tap(mic, detector: BeepDetector) -> None:
    """Let the detector hear every frame of Fly on the Wall's microphone, even while the fly talks.

    Fly on the Wall throws microphone audio away while the fly is speaking, so that it does not
    hear itself. The beep is still worth hearing then, so the detector listens just before that.
    Nothing in Fly on the Wall is edited: this wraps the one function that receives the frames.
    """
    push = mic._push

    def push_and_listen(frame):
        try:
            detector.feed(frame)
        except Exception:  # noqa: BLE001  never let this break the microphone
            pass
        push(frame)

    mic._push = push_and_listen


def beeps_in(samples: np.ndarray, sample_rate: int = 16000, frame_ms: int = 30) -> list[float]:
    """All the beeps in a recording, as seconds from its start."""
    d = BeepDetector(sample_rate, frame_ms)
    for i in range(0, len(samples) - d.hop + 1, d.hop):
        d.feed(samples[i:i + d.hop])
    return d.beeps


def read_wav(path: str) -> tuple[np.ndarray, int]:
    with wave.open(path, "rb") as w:
        sr, ch, n = w.getframerate(), w.getnchannels(), w.getnframes()
        x = np.frombuffer(w.readframes(n), dtype=np.int16).astype(np.float32)
    if ch > 1:
        x = x.reshape(-1, ch).mean(axis=1)
    if sr != 16000:                                     # bring it to what the Pi's microphone gives
        t_new = np.arange(0, len(x) / sr, 1 / 16000)
        x = np.interp(t_new, np.arange(len(x)) / sr, x)
    return x.astype(np.int16), 16000


if __name__ == "__main__":
    if len(sys.argv) < 2:
        sys.exit("usage: python fly_integration/elevator_sounds.py recording.wav")
    audio, rate = read_wav(sys.argv[1])
    found = beeps_in(audio, rate)
    print(f"{len(audio) / rate:.1f} s of audio, {len(found)} floor beep{'s' if len(found) != 1 else ''}"
          + (": at " + ", ".join(f"{b:.1f} s" for b in found) if found else ""))
    if len(found) > 1:
        print("seconds between beeps:", ", ".join(f"{b - a:.1f}" for a, b in zip(found, found[1:])))
