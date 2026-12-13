"""The fly's eye: snaps a small photo with the Pi camera, for Claude to look at.

Uses the `rpicam-jpeg` command that comes with Raspberry Pi OS, so there's nothing
extra to install. A capture takes about 0.8 s, so main.py starts it the moment
someone starts talking; by the time they finish, the photo is ready.

Photos are written to RAM (/dev/shm), read back, and deleted right away. They are
only kept on disk if camera.save_last_photo is true (handy for checking the framing).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path
from typing import Any

PROJECT_DIR = Path(__file__).resolve().parent


class PhotoJob:
    """A photo being taken in the background. Call .result() to get the JPEG bytes (or None)."""

    def __init__(self, camera: "Camera"):
        self._camera = camera
        self._bytes: bytes | None = None
        self._done = threading.Event()
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self) -> None:
        try:
            self._bytes = self._camera.snap()
        finally:
            self._done.set()

    def result(self, timeout: float = 2.0) -> bytes | None:
        """Wait up to `timeout` seconds for the photo. None if it failed or took too long."""
        self._done.wait(timeout)
        return self._bytes


class Camera:
    def __init__(self, cfg: dict[str, Any]):
        c = cfg.get("camera", {})
        self.enabled = bool(c.get("enabled", True))
        self.width = int(c.get("width", 640))
        self.height = int(c.get("height", 480))
        self.quality = int(c.get("quality", 80))
        self.rotation = int(c.get("rotation", 0))
        self.hflip = bool(c.get("hflip", False))
        self.timeout_s = float(c.get("timeout_s", 4))
        self.save_last = bool(c.get("save_last_photo", False))
        self._lock = threading.Lock()  # the camera can only take one photo at a time
        if self.enabled and shutil.which("rpicam-jpeg") is None:
            print("[camera] rpicam-jpeg not found (not a Raspberry Pi?) — the fly won't see anything")
            self.enabled = False

    def start(self) -> PhotoJob | None:
        """Begin taking a photo in the background. Returns None if the camera is off."""
        return PhotoJob(self) if self.enabled else None

    def snap(self) -> bytes | None:
        """Take one photo now. Returns JPEG bytes, or None if the camera isn't working."""
        if not self.enabled:
            return None
        with self._lock:
            tmp_dir = "/dev/shm" if os.path.isdir("/dev/shm") else None
            fd, path = tempfile.mkstemp(suffix=".jpg", prefix="fly_", dir=tmp_dir)
            os.close(fd)
            cmd = [
                "rpicam-jpeg", "-n", "-t", "1",
                "--width", str(self.width), "--height", str(self.height),
                "-q", str(self.quality), "--rotation", str(self.rotation), "-o", path,
            ]
            if self.hflip:
                cmd.append("--hflip")
            try:
                subprocess.run(cmd, check=True, timeout=self.timeout_s,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                data = Path(path).read_bytes()
                if self.save_last:
                    (PROJECT_DIR / "last_photo.jpg").write_bytes(data)
                return data or None
            except (subprocess.SubprocessError, OSError) as e:
                print(f"[camera] couldn't take a photo: {e}")
                return None
            finally:
                try:
                    os.remove(path)
                except OSError:
                    pass
