"""Audio in and out. Use make_mic() / make_speaker(); nothing outside audio/ cares which one."""

from __future__ import annotations

from typing import Any

from audio.base import Mic, PrintSpeaker, Speaker


def make_mic(cfg: dict[str, Any]) -> Mic:
    from audio.mic_local import LocalMic  # only kind of mic in v0

    a = cfg["audio"]
    return LocalMic(device=a["mic_device"], sample_rate=a["mic_sample_rate"], frame_ms=a["frame_ms"])


def make_speaker(cfg: dict[str, Any], kind: str, text_only: bool = False) -> Speaker:
    """kind: 'local' (speaker on the Pi), 'remote' (laptop over Wi-Fi). text_only: just print."""
    spw = cfg["estimate"]["seconds_per_word"]
    if text_only:
        return PrintSpeaker(seconds_per_word=spw)
    a = cfg["audio"]
    if kind == "remote":
        from audio.speaker_remote import RemoteSpeaker

        return RemoteSpeaker(port=a["remote"]["port"], tail_s=a["tail_ms_remote"] / 1000, seconds_per_word=spw)
    if kind == "local":
        from audio.speaker_local import LocalSpeaker

        return LocalSpeaker(device=a["speaker_device"], tail_s=a["tail_ms_local"] / 1000, volume=a.get("speaker_volume", 1.0))
    raise ValueError(f"Unknown speaker kind: {kind!r} (use 'remote' or 'local')")
