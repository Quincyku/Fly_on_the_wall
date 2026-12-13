"""Camera presence detection — NOT built in v0. This is the hook for later.

Plan: watch the camera, and when a person walks into the frame, call every
function registered with on_person_detected(). main.py will use that to wake
the fly and say the opening line again.
"""

from __future__ import annotations

from typing import Callable

_callbacks: list[Callable[[], None]] = []


def on_person_detected(callback: Callable[[], None]) -> None:
    """Register a function to call when someone appears in front of the camera."""
    _callbacks.append(callback)


def start() -> None:
    """TODO: open the camera and run detection in a background thread."""


def _notify() -> None:
    for cb in _callbacks:
        cb()
