"""Text-to-speech with Piper, one sentence at a time.

Also caches pre-generated lines (opening line, error lines) as .wav files in
assets/, so they play instantly and work even when Wi-Fi is down.
"""

from __future__ import annotations

import hashlib
import wave
from pathlib import Path
from typing import Any

import numpy as np

from audio.base import resample

PROJECT_DIR = Path(__file__).resolve().parent


class TextToSpeech:
    def __init__(self, cfg: dict[str, Any]):
        from piper import PiperVoice

        t = cfg["tts"]
        self.voice_path = PROJECT_DIR / t["voice_path"]
        if not self.voice_path.exists():
            raise FileNotFoundError(
                f"Piper voice not found at {self.voice_path}. See README.md → 'Download the voice'."
            )
        self.pitch_up = float(t.get("pitch_up", 1.0))
        self.length_scale = float(t.get("length_scale", 1.0))
        self.buzz_hz = float(t.get("buzz_hz", 0.0))
        self.buzz_depth = float(t.get("buzz_depth", 0.0))
        self.assets_dir = PROJECT_DIR / t["assets_dir"]
        self.assets_dir.mkdir(exist_ok=True)
        print(f"[tts] loading Piper voice {self.voice_path.name}")
        self.voice = PiperVoice.load(str(self.voice_path))
        self.sample_rate = int(self.voice.config.sample_rate)

    def synth(self, text: str) -> tuple[np.ndarray, int]:
        """Sentence → (int16 samples, sample rate)."""
        raw = self._piper(text)
        if self.pitch_up and abs(self.pitch_up - 1.0) > 1e-3:
            # Squeeze the audio: higher pitch and slightly faster. Cheap and fly-like.
            raw = resample(raw, int(self.sample_rate * self.pitch_up), self.sample_rate)
        if self.buzz_depth > 0 and self.buzz_hz > 0:
            raw = self._buzz(raw)
        return np.clip(raw, -32768, 32767).astype(np.int16), self.sample_rate

    def _buzz(self, audio: np.ndarray) -> np.ndarray:
        """Wing buzz: wobble the volume buzz_hz times a second (a fast tremolo).

        buzz_depth 0 = no effect, 0.3 = a light flutter, 0.6 = very buzzy.
        """
        t = np.arange(len(audio)) / self.sample_rate
        wobble = 1.0 - self.buzz_depth * (0.5 + 0.5 * np.sin(2 * np.pi * self.buzz_hz * t))
        out = audio.astype(np.float32) * wobble
        # Make up the lost loudness, but never past the original peak (that would crackle).
        peak_in, peak_out = float(np.abs(audio).max() or 1), float(np.abs(out).max() or 1)
        gain = min(1.0 / (1.0 - self.buzz_depth / 2), peak_in / peak_out)
        return out * gain

    def _piper(self, text: str) -> np.ndarray:
        # piper-tts 1.3+ API
        try:
            from piper import SynthesisConfig

            syn = SynthesisConfig(length_scale=self.length_scale)
            chunks = [c.audio_int16_array for c in self.voice.synthesize(text, syn_config=syn)]
            return np.concatenate(chunks) if chunks else np.zeros(0, dtype=np.int16)
        except ImportError:
            pass
        # Older piper-tts (1.2) API
        data = b"".join(self.voice.synthesize_stream_raw(text, length_scale=self.length_scale))
        return np.frombuffer(data, dtype=np.int16)

    # -- cached lines ------------------------------------------------------

    def cached(self, text: str) -> tuple[np.ndarray, int]:
        """Like synth(), but saved to assets/ the first time and reused after."""
        key = hashlib.sha1(f"{self.voice_path.name}|{self.pitch_up}|{self.length_scale}|{self.buzz_hz}|{self.buzz_depth}|{text}".encode()).hexdigest()[:12]
        path = self.assets_dir / f"line_{key}.wav"
        if path.exists():
            with wave.open(str(path), "rb") as w:
                return np.frombuffer(w.readframes(w.getnframes()), dtype=np.int16), w.getframerate()
        audio, sr = self.synth(text)
        with wave.open(str(path), "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(sr)
            w.writeframes(audio.tobytes())
        return audio, sr
