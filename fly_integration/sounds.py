"""The fly's sounds that are not words. Made here with numpy, so there are no audio files to carry.

Replace `elevator_music` with a real recording when there is one: return int16 samples and a sample rate.
"""

from __future__ import annotations

import numpy as np

SR = 22050


def _note(freq: float, seconds: float, volume: float = 0.25) -> np.ndarray:
    t = np.arange(int(SR * seconds)) / SR
    wave = np.sin(2 * np.pi * freq * t) + 0.3 * np.sin(4 * np.pi * freq * t)     # a soft, slightly reedy tone
    fade = np.minimum(1.0, np.minimum(t / 0.02, (seconds - t) / 0.12))            # no clicks
    return volume * wave * np.clip(fade, 0.0, 1.0)


def elevator_music(seconds: float = 6.0) -> tuple[np.ndarray, int]:
    """A slow, pleasant loop of eight notes, in the spirit of elevator music."""
    c, d, e, g, a, b = 261.63, 293.66, 329.63, 392.00, 440.00, 493.88
    tune = [(c, .45), (e, .45), (g, .45), (b, .45), (a, .45), (g, .45), (e, .45), (d, .75)]
    out: list[np.ndarray] = []
    total = 0.0
    while total < seconds:
        for f, s in tune:
            out.append(_note(f, s) + _note(f / 2, s, 0.12))
            total += s
            if total >= seconds:
                break
    x = np.concatenate(out)
    x[-int(SR * 0.4):] *= np.linspace(1, 0, int(SR * 0.4))                        # fade out
    return (x * 32767).astype(np.int16), SR


def chirp() -> tuple[np.ndarray, int]:
    """The short sound that can go with the first movement (a variable to test)."""
    x = np.concatenate([_note(880, 0.09, 0.3), _note(1320, 0.12, 0.3)])
    return (x * 32767).astype(np.int16), SR
