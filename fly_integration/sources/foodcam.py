"""The foodcam. NOT CONNECTED YET: see README.md, section "Foodcam".

Nothing about the foodcam can be read from the public internet, so this file only
defines where it will plug in. Whatever route is chosen (the email list, the Slack
channel, the camera), its job is to write one small file when food is put out:

    state/foodcam.json    {"put_out_at": 1797200000}      (seconds, as time.time() gives)

The fly then mentions the foodcam only while that time is less than 10 minutes ago.
To try it by hand:   python -m fly_integration.sources.foodcam --now
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path


class FoodcamSource:
    def __init__(self, state_path: str | Path, fresh_s: float = 600):
        self.state_path, self.fresh_s = Path(state_path), fresh_s

    def minutes_ago(self, now: float | None = None) -> float | None:
        try:
            put = float(json.loads(self.state_path.read_text(encoding="utf-8"))["put_out_at"])
        except (OSError, ValueError, KeyError, TypeError):
            return None
        return ((time.time() if now is None else now) - put) / 60

    def fact(self, now: float | None = None) -> str | None:
        m = self.minutes_ago(now)
        if m is None or m < 0 or m * 60 > self.fresh_s:
            return None
        return "food was put out at the foodcam " + ("just now" if m < 1 else f"{round(m)} minutes ago")

    def mark_now(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps({"put_out_at": time.time()}), encoding="utf-8")


if __name__ == "__main__":
    src = FoodcamSource(Path(__file__).resolve().parents[1] / "state" / "foodcam.json")
    if "--now" in sys.argv:
        src.mark_now()
    print(src.fact() or "nothing fresh at the foodcam")
