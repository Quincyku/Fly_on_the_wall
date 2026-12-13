"""Speech-to-text with faster-whisper, running locally on the Pi."""

from __future__ import annotations

from typing import Any

import numpy as np


class SpeechToText:
    def __init__(self, cfg: dict[str, Any]):
        from faster_whisper import WhisperModel

        s = cfg["stt"]
        self.beam_size = int(s["beam_size"])
        print(f"[stt] loading Whisper '{s['model']}' (first run downloads it)…")
        self.model = WhisperModel(s["model"], device="cpu", compute_type=s["compute_type"], cpu_threads=int(s["threads"]))
        # Warm-up so the first real transcription isn't slow.
        self.transcribe(np.zeros(16000, dtype=np.int16), 16000)

    def transcribe(self, audio: np.ndarray, sample_rate: int = 16000) -> str:
        """int16 mono audio at 16 kHz → text."""
        x = audio.astype(np.float32) / 32768.0
        segments, _ = self.model.transcribe(
            x, language="en", beam_size=self.beam_size, vad_filter=False, condition_on_previous_text=False,
            without_timestamps=True,  # we only need the words; this is ~15% faster
        )
        return " ".join(seg.text.strip() for seg in segments).strip()


# Whisper sometimes "hears" these in silence or noise.
_NOISE_PHRASES = {"you", "thank you.", "thanks for watching!", "thank you", "bye.", "."}


def is_meaningful(text: str, min_words: int = 2) -> bool:
    """False for empty transcripts, Whisper's usual noise hallucinations, or too few words."""
    t = text.strip().lower()
    if not t or t in _NOISE_PHRASES or t.startswith("[") or t.startswith("("):
        return False
    return len(t.split()) >= min_words
