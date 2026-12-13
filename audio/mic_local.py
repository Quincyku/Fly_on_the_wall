"""The USB mic plugged into the Pi."""

from __future__ import annotations

import numpy as np
import sounddevice as sd

from audio.base import Mic, resample


def find_device(want: str | int | None, kind: str) -> int | None:
    """Turn a device name fragment (e.g. "USB") or index into an index. None = default."""
    if want is None or want == "":
        return None
    if isinstance(want, int) or str(want).isdigit():
        return int(want)
    channels_key = "max_input_channels" if kind == "input" else "max_output_channels"
    for i, d in enumerate(sd.query_devices()):
        if str(want).lower() in d["name"].lower() and d[channels_key] > 0:
            return i
    names = [d["name"] for d in sd.query_devices() if d[channels_key] > 0]
    raise RuntimeError(f"No {kind} device matching {want!r}. Available: {names}")


class LocalMic(Mic):
    """Reads the mic continuously and hands out 30 ms frames at 16 kHz."""

    def __init__(self, device: str | int | None = None, sample_rate: int = 16000, frame_ms: int = 30):
        super().__init__(sample_rate, frame_ms)
        self.device = find_device(device, "input")
        self._stream: sd.InputStream | None = None
        self._buf = np.zeros(0, dtype=np.int16)
        self._hw_rate = sample_rate

    def start(self) -> None:
        # Many USB mics only do 44.1/48 kHz. Try 16 kHz first, otherwise use the
        # mic's own rate and resample ourselves.
        for rate in (self.sample_rate, None):
            try:
                hw = rate or int(sd.query_devices(self.device, "input")["default_samplerate"])
                self._stream = sd.InputStream(
                    device=self.device, channels=1, samplerate=hw, dtype="int16",
                    blocksize=int(hw * self.frame_ms / 1000), callback=self._callback,
                )
                self._hw_rate = hw
                self._stream.start()
                name = sd.query_devices(self._stream.device)["name"]
                print(f"[mic] listening on '{name}' at {hw} Hz")
                return
            except Exception as e:  # noqa: BLE001
                last_error = e
        raise RuntimeError(f"Could not open the mic: {last_error}")

    def _callback(self, indata, frames, time_info, status) -> None:  # runs on the audio thread
        samples = indata[:, 0].copy()
        if self._hw_rate != self.sample_rate:
            samples = resample(samples, self._hw_rate, self.sample_rate)
        self._buf = np.concatenate([self._buf, samples])
        n = self.frame_samples
        while len(self._buf) >= n:
            self._push(self._buf[:n])
            self._buf = self._buf[n:]

    def stop(self) -> None:
        if self._stream:
            self._stream.stop()
            self._stream.close()
            self._stream = None
