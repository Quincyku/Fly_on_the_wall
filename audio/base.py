"""The Mic and Speaker interfaces, plus shared audio helpers.

Mic:     read(timeout) → one frame of int16 samples (or None). Has mute()/unmute()
         so the fly never hears itself (half duplex).
Speaker: play(audio, sample_rate, text) → PlaybackHandle with `started` and
         `finished` events, so motion can sync to what people actually hear.
"""

from __future__ import annotations

import itertools
import queue
import threading
import time
from abc import ABC, abstractmethod

import numpy as np


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def resample(samples: np.ndarray, src_rate: int, dst_rate: int) -> np.ndarray:
    """Simple linear resampling. Good enough for speech."""
    if src_rate == dst_rate or len(samples) == 0:
        return samples
    n_out = int(round(len(samples) * dst_rate / src_rate))
    x_old = np.linspace(0.0, 1.0, num=len(samples), endpoint=False)
    x_new = np.linspace(0.0, 1.0, num=n_out, endpoint=False)
    out = np.interp(x_new, x_old, samples.astype(np.float32))
    return out.astype(samples.dtype) if samples.dtype != np.float32 else out.astype(np.float32)


def loudness_envelope(samples: np.ndarray, sample_rate: int, frame_ms: int = 20) -> np.ndarray:
    """Loudness per frame, scaled so the loudest frame of this sentence is 1.0."""
    n = max(1, int(sample_rate * frame_ms / 1000))
    x = samples.astype(np.float32) / 32768.0
    frames = len(x) // n
    if frames == 0:
        return np.zeros(1, dtype=np.float32)
    rms = np.sqrt(np.mean(x[: frames * n].reshape(frames, n) ** 2, axis=1))
    peak = float(np.percentile(rms, 95)) or 1e-6
    return np.clip(rms / peak, 0.0, 1.0)


# ---------------------------------------------------------------------------
# Mic
# ---------------------------------------------------------------------------

class Mic(ABC):
    """A source of fixed-size int16 mono frames at `sample_rate`."""

    def __init__(self, sample_rate: int = 16000, frame_ms: int = 30):
        self.sample_rate = sample_rate
        self.frame_ms = frame_ms
        self.frame_samples = sample_rate * frame_ms // 1000
        self._q: queue.Queue[np.ndarray] = queue.Queue(maxsize=1000)
        self._muted = False
        self._muted_until = 0.0

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def stop(self) -> None: ...

    def mute(self) -> None:
        """Throw away mic audio from now on (the fly is about to talk)."""
        self._muted = True
        self.flush()

    def unmute(self, after_s: float = 0.0) -> None:
        """Start keeping mic audio again, `after_s` seconds from now."""
        self._muted_until = time.monotonic() + after_s
        self._muted = False

    def is_muted(self) -> bool:
        return self._muted or time.monotonic() < self._muted_until

    def flush(self) -> None:
        while not self._q.empty():
            try:
                self._q.get_nowait()
            except queue.Empty:
                break

    def _push(self, frame: np.ndarray) -> None:
        """Called by subclasses with each new frame."""
        if self.is_muted():
            return
        try:
            self._q.put_nowait(frame)
        except queue.Full:
            pass  # nobody is reading; drop it

    def read(self, timeout: float | None = None) -> np.ndarray | None:
        try:
            return self._q.get(timeout=timeout)
        except queue.Empty:
            return None


# ---------------------------------------------------------------------------
# Speaker
# ---------------------------------------------------------------------------

_ids = itertools.count(1)


class PlaybackHandle:
    """Tracks one sentence being played."""

    def __init__(self, duration_s: float, text: str = ""):
        self.id = next(_ids)
        self.duration_s = duration_s
        self.text = text
        self.started = threading.Event()
        self.finished = threading.Event()
        self.started_at: float | None = None

    def mark_started(self) -> None:
        if not self.started.is_set():
            self.started_at = time.monotonic()
            self.started.set()

    def mark_finished(self) -> None:
        self.mark_started()
        self.finished.set()


class Speaker(ABC):
    """Plays one sentence at a time and reports when it really starts/finishes."""

    tail_s: float = 0.15  # how long to keep the mic muted after the last sentence

    @abstractmethod
    def play(self, audio: np.ndarray | None, sample_rate: int, text: str) -> PlaybackHandle: ...

    def is_live(self) -> bool:
        """True if people will actually hear audio (False = printing instead)."""
        return True

    def close(self) -> None:
        pass


class PrintSpeaker(Speaker):
    """Prints the sentence instead of playing it, with estimated timing.

    Used for --text mode, and by the remote speaker when no laptop is connected,
    so the motion still runs and the demo never stalls.
    """

    tail_s = 0.0

    def __init__(self, seconds_per_word: float = 0.32, prefix: str = "FLY"):
        self.seconds_per_word = seconds_per_word
        self.prefix = prefix

    def estimate(self, audio: np.ndarray | None, sample_rate: int, text: str) -> float:
        if audio is not None and len(audio):
            return len(audio) / sample_rate
        return max(0.6, len(text.split()) * self.seconds_per_word)

    def play(self, audio: np.ndarray | None, sample_rate: int, text: str) -> PlaybackHandle:
        h = PlaybackHandle(self.estimate(audio, sample_rate, text), text)
        print(f"{self.prefix}: {text}", flush=True)
        h.mark_started()
        threading.Timer(h.duration_s, h.mark_finished).start()
        return h

    def is_live(self) -> bool:
        return False


def fake_envelope(text: str, duration_s: float, frame_ms: int = 20) -> np.ndarray:
    """A made-up loudness pattern (one bump per syllable-ish) for when there's no audio."""
    frames = max(1, int(duration_s * 1000 / frame_ms))
    t = np.arange(frames) * frame_ms / 1000.0
    syllables_per_s = 4.5
    env = 0.5 + 0.5 * np.sin(2 * np.pi * syllables_per_s * t + np.random.uniform(0, 6))
    gaps = np.random.uniform(0, 1, frames) < 0.08  # occasional pauses between words
    env[gaps] = 0.0
    return env.astype(np.float32)
