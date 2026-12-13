"""A speaker plugged into the Pi, e.g. a MAX98357A I2S amplifier.

The output stream stays open the whole time and plays silence between
sentences. I2S amps like the MAX98357A "pop" every time the audio clock
starts or stops, so opening a fresh stream per sentence would click.

`started` fires when the first sample of a sentence reaches the speaker and
`finished` when the last one has played (both include the output latency),
same as the laptop speaker, so motion stays in sync.
"""

from __future__ import annotations

import queue
import threading
import time

import numpy as np
import sounddevice as sd

from audio.base import PlaybackHandle, Speaker, resample
from audio.mic_local import find_device

CHUNK_S = 0.02  # write audio in 20 ms pieces


class LocalSpeaker(Speaker):
    def __init__(self, device: str | int | None = None, tail_s: float = 0.15, volume: float = 1.0):
        self.device = find_device(device, "output")
        self.tail_s = tail_s
        self.volume = float(volume)
        info = sd.query_devices(self.device, "output")
        self.rate = int(info["default_samplerate"])
        self._q: queue.Queue = queue.Queue()
        self._stream = self._open(min(2, int(info["max_output_channels"])) or 1)
        print(f"[speaker] local output '{info['name']}' at {self.rate} Hz, {self.channels} channel(s)")
        self._running = True
        threading.Thread(target=self._run, name="speaker", daemon=True).start()

    def _open(self, max_channels: int) -> sd.OutputStream:
        # Some I2S drivers only accept stereo, so try mono first, then stereo.
        last = None
        for ch in sorted({1, max_channels}):
            try:
                s = sd.OutputStream(device=self.device, samplerate=self.rate, channels=ch, dtype="float32", latency="low")
                s.start()
                self.channels = ch
                return s
            except Exception as e:  # noqa: BLE001
                last = e
        raise RuntimeError(f"Could not open the speaker: {last}")

    def play(self, audio: np.ndarray | None, sample_rate: int, text: str) -> PlaybackHandle:
        if audio is None:
            audio = np.zeros(int(sample_rate * 0.5), dtype=np.int16)
        h = PlaybackHandle(len(audio) / sample_rate, text)
        data = resample(audio.astype(np.float32) / 32768.0, sample_rate, self.rate) * self.volume
        self._q.put((h, np.clip(data, -1.0, 1.0).astype(np.float32)))
        return h

    def _run(self) -> None:
        n = int(self.rate * CHUNK_S)
        silence = np.zeros((n, self.channels), dtype=np.float32)
        while self._running:
            try:
                h, data = self._q.get_nowait()
            except queue.Empty:
                self._stream.write(silence)  # keeps the amp's clock running: no pops
                continue
            latency = self._stream.latency
            threading.Timer(latency, h.mark_started).start()
            for i in range(0, len(data), n):
                chunk = data[i : i + n]
                if len(chunk) < n:
                    chunk = np.pad(chunk, (0, n - len(chunk)))
                self._stream.write(np.repeat(chunk.reshape(-1, 1), self.channels, axis=1))
            # write() returns once queued; the tail is still in the buffer.
            threading.Timer(latency, h.mark_finished).start()

    def close(self) -> None:
        self._running = False
        time.sleep(0.05)
        try:
            self._stream.stop()
            self._stream.close()
        except Exception:  # noqa: BLE001
            pass
