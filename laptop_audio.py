"""Runs on the LAPTOP: the fly's speaker for v0.

Connects to the Pi, plays each sentence the Pi sends, and tells the Pi when
each sentence starts and finishes so the fly's motion lines up with the voice.

Setup (once):   pip install sounddevice numpy websockets
Run:            python laptop_audio.py --pi fly.local
Other options:  python laptop_audio.py --list-devices
                python laptop_audio.py --pi 192.168.1.42 --output "MacBook Pro Speakers"

Only needs sounddevice, numpy and websockets. Works on macOS.
"""

from __future__ import annotations

import argparse
import asyncio
import base64
import json
import queue
import threading
import time

import numpy as np
import sounddevice as sd
from websockets.asyncio.client import connect


def resample(x: np.ndarray, src: int, dst: int) -> np.ndarray:
    if src == dst or len(x) == 0:
        return x
    n = int(round(len(x) * dst / src))
    return np.interp(np.linspace(0, 1, n, endpoint=False), np.linspace(0, 1, len(x), endpoint=False), x).astype(np.float32)


def pick_output(name_or_index: str | None) -> int | None:
    if name_or_index is None:
        return None
    if name_or_index.isdigit():
        return int(name_or_index)
    for i, d in enumerate(sd.query_devices()):
        if name_or_index.lower() in d["name"].lower() and d["max_output_channels"] > 0:
            return i
    raise SystemExit(f"No output device matching {name_or_index!r}. Try --list-devices.")


class Player:
    """Plays queued sentences in order on its own thread."""

    def __init__(self, device: int | None, send_event):
        self.device = device
        self.send_event = send_event
        self.q: queue.Queue = queue.Queue()
        threading.Thread(target=self._run, daemon=True).start()

    def clear(self) -> None:
        while not self.q.empty():
            try:
                self.q.get_nowait()
            except queue.Empty:
                break

    def _run(self) -> None:
        while True:
            sid, rate, samples, text = self.q.get()
            out_rate = int(sd.query_devices(self.device, "output")["default_samplerate"])
            audio = resample(samples.astype(np.float32) / 32768.0, rate, out_rate).reshape(-1, 1)
            try:
                stream = sd.OutputStream(device=self.device, samplerate=out_rate, channels=1, dtype="float32", latency="low")
                stream.start()
                t0 = time.monotonic()
                # Bluetooth speakers/headphones can lag ~1 s. Report "started" when
                # the sound is actually heard, so the fly's jitter lines up.
                threading.Timer(stream.latency, self.send_event, args=("started", sid)).start()
                print(f"  ▶ {text}   (output latency {stream.latency * 1000:.0f} ms)")
                stream.write(audio)
                # write() returns once the last chunk is queued. Wait until it has
                # actually been heard, then close without the slow "drain".
                remaining = t0 + len(audio) / out_rate + stream.latency - time.monotonic()
                if remaining > 0:
                    time.sleep(remaining)
                stream.abort()
                stream.close()
            except Exception as e:  # noqa: BLE001
                print(f"  playback error: {e}")
            self.send_event("finished", sid)


async def run(pi: str, port: int, device: int | None) -> None:
    loop = asyncio.get_running_loop()
    current = {"ws": None}

    def send_event(event: str, sid: int) -> None:  # called from the player thread
        ws = current["ws"]
        if ws is not None:
            asyncio.run_coroutine_threadsafe(ws.send(json.dumps({"event": event, "id": sid})), loop)

    player = Player(device, send_event)
    url = f"ws://{pi}:{port}"
    while True:
        print(f"Waiting for the Pi at {url} …")
        try:
            async with connect(url, max_size=None, ping_interval=5, ping_timeout=10, open_timeout=5) as ws:
                current["ws"] = ws
                print("Connected to the Pi. The fly's voice will play here. (Ctrl+C to quit)")
                async for raw in ws:
                    msg = json.loads(raw)
                    if msg.get("type") == "sentence":
                        samples = np.frombuffer(base64.b64decode(msg["samples"]), dtype="<i2")
                        player.q.put((msg["id"], int(msg["sample_rate"]), samples, msg.get("text", "")))
        except (OSError, asyncio.TimeoutError) as e:
            print(f"  can't reach the Pi yet ({e.__class__.__name__}). Retrying in 2 s.")
        except Exception as e:  # noqa: BLE001  (connection closed etc.)
            print(f"  lost connection to the Pi ({e.__class__.__name__}). Reconnecting…")
        current["ws"] = None
        player.clear()
        await asyncio.sleep(2)


def main() -> None:
    p = argparse.ArgumentParser(description="Laptop speaker for the Fly on the Wall demo")
    p.add_argument("--pi", help="the Pi's hostname or IP, e.g. fly.local")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--output", help="output device name (part of it is fine) or index")
    p.add_argument("--list-devices", action="store_true", help="list audio devices and exit")
    args = p.parse_args()

    if args.list_devices:
        print(sd.query_devices())
        return
    if not args.pi:
        p.error("--pi is required (for example: --pi fly.local)")
    try:
        asyncio.run(run(args.pi, args.port, pick_output(args.output)))
    except KeyboardInterrupt:
        print("\nBye.")


if __name__ == "__main__":
    main()
