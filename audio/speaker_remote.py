"""Pi side of the "laptop as speaker" bridge (v0).

The Pi runs a small WebSocket server. laptop_audio.py connects to it, plays
each sentence it receives, and sends back:

    {"event": "started",  "id": 7}    when the sentence actually starts playing
    {"event": "finished", "id": 7}    when it has finished

Messages from the Pi to the laptop:

    {"type": "sentence", "id": 7, "sample_rate": 16000, "samples": "<base64 int16>", "text": "..."}

If no laptop is connected, sentences are printed instead (with estimated
timing) so the demo never stalls.
"""

from __future__ import annotations

import asyncio
import base64
import json
import socket
import threading

import numpy as np
from websockets.asyncio.server import ServerConnection, serve

from audio.base import PlaybackHandle, PrintSpeaker, Speaker


class RemoteSpeaker(Speaker):
    def __init__(self, port: int = 8765, tail_s: float = 0.3, seconds_per_word: float = 0.32):
        self.port = port
        self.tail_s = tail_s
        self._fallback = PrintSpeaker(seconds_per_word, prefix="FLY (no laptop)")
        self._client: ServerConnection | None = None
        self._handles: dict[int, PlaybackHandle] = {}
        self._loop = asyncio.new_event_loop()
        self._ready = threading.Event()
        threading.Thread(target=self._thread_main, name="ws-server", daemon=True).start()
        self._ready.wait(timeout=5)

    # -- server thread -------------------------------------------------------

    def _thread_main(self) -> None:
        asyncio.set_event_loop(self._loop)
        self._loop.run_until_complete(self._serve())

    async def _serve(self) -> None:
        async with serve(self._handler, "0.0.0.0", self.port, max_size=2**20, ping_interval=5, ping_timeout=10):
            host = socket.gethostname()
            host = host if "." in host else host + ".local"
            print(f"[speaker] waiting for laptop… on the laptop run:  python laptop_audio.py --pi {host}")
            self._ready.set()
            await asyncio.Future()  # run forever

    async def _handler(self, ws: ServerConnection) -> None:
        if self._client is not None:
            print("[speaker] a second laptop connected; using the newest one")
            await self._client.close()
        self._client = ws
        print(f"[speaker] laptop connected from {ws.remote_address[0]}")
        try:
            async for raw in ws:
                try:
                    msg = json.loads(raw)
                except ValueError:
                    continue
                h = self._handles.get(msg.get("id"))
                if h is None:
                    continue
                if msg.get("event") == "started":
                    h.mark_started()
                elif msg.get("event") == "finished":
                    h.mark_finished()
                    self._handles.pop(h.id, None)
        except Exception:  # noqa: BLE001  (connection dropped)
            pass
        finally:
            if self._client is ws:
                self._client = None
                print("[speaker] laptop disconnected — waiting for laptop…")
                # Don't leave anyone waiting on sentences that will never finish.
                for h in list(self._handles.values()):
                    h.mark_finished()
                self._handles.clear()

    # -- called from the main thread ----------------------------------------

    def is_live(self) -> bool:
        return self._client is not None

    def play(self, audio: np.ndarray | None, sample_rate: int, text: str) -> PlaybackHandle:
        ws = self._client
        if ws is None or audio is None:
            return self._fallback.play(audio, sample_rate, text)
        h = PlaybackHandle(len(audio) / sample_rate, text)
        self._handles[h.id] = h
        payload = json.dumps({
            "type": "sentence",
            "id": h.id,
            "sample_rate": int(sample_rate),
            "samples": base64.b64encode(audio.astype("<i2").tobytes()).decode("ascii"),
            "text": text,
        })
        try:
            asyncio.run_coroutine_threadsafe(ws.send(payload), self._loop).result(timeout=5)
        except Exception as e:  # noqa: BLE001
            print(f"[speaker] couldn't send to laptop ({e}); printing instead")
            self._handles.pop(h.id, None)
            return self._fallback.play(audio, sample_rate, text)
        return h

    def close(self) -> None:
        ws = self._client
        if ws is not None:
            try:
                asyncio.run_coroutine_threadsafe(ws.close(), self._loop).result(timeout=2)
            except Exception:  # noqa: BLE001
                pass
