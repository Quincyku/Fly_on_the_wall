"""Say a test line on the Pi's speaker, to check the amp wiring and volume.

    python tools/speaker_test.py
    python tools/speaker_test.py "Bzzt, testing testing."
"""

from __future__ import annotations

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sounddevice as sd  # noqa: E402

from audio.speaker_local import LocalSpeaker  # noqa: E402
from config import load_config  # noqa: E402
from tts import TextToSpeech  # noqa: E402


def main() -> None:
    cfg = load_config()
    a = cfg["audio"]
    print("Output devices:")
    for i, d in enumerate(sd.query_devices()):
        if d["max_output_channels"] > 0:
            print(f"  [{i}] {d['name']}")
    text = sys.argv[1] if len(sys.argv) > 1 else "Hi! I'm the fly on the wall. Can you hear me?"
    speaker = LocalSpeaker(device=a["speaker_device"], tail_s=0.1, volume=a.get("speaker_volume", 1.0))
    audio, sr = TextToSpeech(cfg).synth(text)
    t0 = time.monotonic()
    h = speaker.play(audio, sr, text)
    h.started.wait(5)
    print(f"started after {time.monotonic() - t0:.2f}s")
    h.finished.wait(h.duration_s + 5)
    print(f"finished after {time.monotonic() - t0:.2f}s (sentence is {h.duration_s:.2f}s long)")
    time.sleep(0.3)
    speaker.close()


if __name__ == "__main__":
    main()
