"""Fly on the Wall — the full demo.

    python main.py                    full demo (mic on the Pi, voice on the laptop)
    python main.py --no-servos        print servo targets instead of moving servos
    python main.py --text             type instead of talking; replies are printed
    python main.py --push-to-talk     press Enter to start/stop recording
    python main.py --speaker local    play the voice on the Pi instead of the laptop
    python main.py --no-camera        the fly is blind (no photos sent to Claude)

The loop:  wake → greet → listen → think → talk (sentence by sentence) → listen …
Ctrl+C sends the fly home and exits.
"""

from __future__ import annotations

import argparse
import queue
import threading
import time
from typing import Any

import numpy as np
from dotenv import load_dotenv

import persona
from audio import make_mic, make_speaker
from audio.base import Speaker, fake_envelope, loudness_envelope
from config import PROJECT_DIR, load_config
from motion.choreo import Choreographer
from motion.servos import FlyServos

ENVELOPE_FRAME_MS = 20
_DONE = object()  # marks the end of a reply in the pipeline queue


class Fly:
    def __init__(self, cfg: dict[str, Any], args: argparse.Namespace):
        self.cfg = cfg
        self.args = args
        self.text_mode = args.text

        # Motion first, so the fly is home before anything else happens.
        self.servos = FlyServos(cfg, mock=args.no_servos)
        self.motion = Choreographer(cfg, self.servos)
        self.motion.start()
        self.motion.home().wait(5)

        # Voice
        self.tts = None
        if not self.text_mode:
            from tts import TextToSpeech

            self.tts = TextToSpeech(cfg)
        self.speaker: Speaker = make_speaker(cfg, args.speaker or cfg["audio"]["speaker"], text_only=self.text_mode)

        # Ears
        self.mic = None
        self.stt = None
        self.ptt = None
        if not self.text_mode:
            from stt import SpeechToText
            from vad import PushToTalk

            self.stt = SpeechToText(cfg)
            self.mic = make_mic(cfg)
            self.mic.start()
            self.mic.mute()
            if args.push_to_talk:
                self.ptt = PushToTalk(cfg)

        # Eye
        from camera import Camera

        self.camera = Camera(cfg)
        if args.no_camera:
            self.camera.enabled = False
        self._photo = None  # the photo being taken for the current turn (a camera.PhotoJob)

        # Brain
        from llm import FlyBrain

        self.brain = FlyBrain(cfg)
        self.last_heard = time.monotonic()

        # Pre-generate the lines we may need when things go wrong.
        self.canned: dict[str, tuple[np.ndarray | None, int]] = {}
        for key, line in persona.FALLBACK_LINES.items():
            self.canned[key] = self.tts.cached(line) if self.tts else (None, 16000)

        # Quick reactions ("Ooh!") played the instant the person stops talking.
        self.reactions: list[tuple[str, np.ndarray, int]] = []
        if self.tts and cfg["listen"].get("react", False):
            for line in persona.REACTIONS:
                audio, sr = self.tts.cached(line)
                self.reactions.append((line, audio, sr))
        self._reaction = None  # playback handle of the reaction in progress
        self._last_reaction = -1

        # Hook for later: the camera wakes and re-greets.
        # import presence; presence.on_person_detected(self.greet)

    # ------------------------------------------------------------- the loop

    def run(self) -> None:
        self.motion.wake().wait(3)
        self.greet()
        while True:
            user_text, t_end = self.listen()
            if user_text is None:
                continue
            self.respond(user_text, t_end)

    def greet(self) -> None:
        """Say the opening line, one sentence at a time (so the fly darts between them)."""
        from llm import SentenceSplitter

        splitter = SentenceSplitter()
        parts = splitter.feed(persona.OPENING_LINE + " ") + splitter.flush()
        lines = []
        for part in parts:
            audio, sr = self.tts.cached(part) if self.tts else (None, 16000)
            lines.append((part, audio, sr))
        self.speak_lines(lines)
        self.brain.note_assistant_line(persona.OPENING_LINE)

    # ---------------------------------------------------------- listening

    def listen(self) -> tuple[str | None, float]:
        """Wait for the person to say something. Returns (text, time they stopped talking)."""
        patience = self.cfg["listen"]["still_patience_s"]
        reset_after = self.cfg["listen"]["reset_history_after_s"]

        if self.text_mode:
            self.motion.idle()
            try:
                text = input("YOU: ").strip()
            except EOFError:
                raise KeyboardInterrupt
            self._photo = self.camera.start()
            self.last_heard = time.monotonic()
            return (text or None), time.monotonic()

        from stt import is_meaningful
        from vad import record_utterance

        assert self.mic is not None and self.stt is not None
        self.motion.listen()
        print("[listening]")
        def speech_started() -> None:
            """They started talking: snap a photo and open the API connection while they talk."""
            self._photo = self.camera.start()
            self.brain.warm_up_async()

        def freeze_and_start() -> None:
            self.motion.listen()  # stop idling so servo noise stays out of the mic
            speech_started()

        self._photo = None
        if self.ptt:
            utt = self.ptt.record(self.mic, on_speech_start=freeze_and_start)
        else:
            # Stay perfectly still for a while; if nobody answers, go back to idling
            # (still listening) and wait as long as it takes.
            utt = record_utterance(self.mic, self.cfg, wait_timeout=patience, on_speech_start=speech_started)
            if utt is None:
                self.motion.idle()
                while utt is None:
                    utt = record_utterance(self.mic, self.cfg, wait_timeout=5.0, on_speech_start=freeze_and_start)
                    if utt is None and self.brain.history and time.monotonic() - self.last_heard > reset_after:
                        print("[conversation] nobody around for a while — forgetting the conversation")
                        self.brain.reset()

        if utt is None:
            return None, time.monotonic()
        self.mic.mute()  # don't record while thinking and talking
        self.motion.think()
        self._react()  # "Ooh!" right away, while we transcribe and ask Claude
        t0 = time.monotonic()
        text = self.stt.transcribe(utt.audio, utt.sample_rate)
        print(f"YOU: {text}   [{utt.seconds:.1f}s of audio, transcribed in {time.monotonic() - t0:.2f}s]")
        if not is_meaningful(text, self.cfg["listen"]["min_words"]):
            self.motion.confused().wait(2)
            if self._reaction is not None:  # don't let the mic hear our own "Ooh!"
                self._reaction.finished.wait(self._reaction.duration_s + 1.0)
                self._reaction = None
            self.mic.unmute(after_s=self.speaker.tail_s)
            return None, utt.ended_at
        self.last_heard = time.monotonic()
        return text, utt.ended_at

    def _react(self) -> None:
        """Play a quick pre-made reaction without waiting for it (it hides the thinking time)."""
        if not self.reactions:
            return
        import random

        i = random.choice([k for k in range(len(self.reactions)) if k != self._last_reaction] or [0])
        self._last_reaction = i
        text, audio, sr = self.reactions[i]
        if self.speaker.is_live():
            print(f"FLY: {text}", flush=True)
        self._reaction = self.speaker.play(audio, sr, text)

    # -------------------------------------------------------- responding

    def respond(self, user_text: str, t_end: float) -> None:
        """Think, then speak the reply one sentence at a time."""
        self.motion.think()
        timing = {"end_of_speech": t_end, "transcript": time.monotonic()}
        ready = self._start_pipeline(user_text, timing)
        self.speak_lines(self._iter_queue(ready), timing=timing)

    def _start_pipeline(self, user_text: str, timing: dict[str, float]) -> queue.Queue:
        """Claude → sentences → Piper, in two background threads.

        While sentence N plays, sentence N+1 is already being generated.
        """
        sentences: queue.Queue = queue.Queue()
        ready: queue.Queue = queue.Queue()

        photo = self._photo.result(timeout=1.5) if self._photo else None
        self._photo = None
        timing["photo"] = 1.0 if photo else 0.0

        def llm_worker() -> None:
            from llm import LLMError, RefusalError

            try:
                for s in self.brain.reply_sentences(user_text, photo):
                    timing.setdefault("first_sentence", time.monotonic())
                    sentences.put(s)
            except LLMError as e:
                print(f"[llm] {e}")
                sentences.put(("canned", "network"))
            except RefusalError:
                sentences.put(("canned", "refusal"))
            except Exception as e:  # noqa: BLE001
                print(f"[llm] unexpected error: {e!r}")
                sentences.put(("canned", "network"))
            sentences.put(_DONE)

        def tts_worker() -> None:
            while True:
                s = sentences.get()
                if s is _DONE:
                    ready.put(_DONE)
                    return
                if isinstance(s, tuple):  # a canned fallback line
                    key = s[1]
                    audio, sr = self.canned[key]
                    text = persona.FALLBACK_LINES[key]
                    ready.put((text, audio, sr))
                    continue
                if self.tts:
                    audio, sr = self.tts.synth(s)
                else:
                    audio, sr = None, 16000
                ready.put((s, audio, sr))

        threading.Thread(target=llm_worker, daemon=True).start()
        threading.Thread(target=tts_worker, daemon=True).start()
        return ready

    def _iter_queue(self, q: queue.Queue):
        timeout = self.cfg["llm"]["timeout_s"] + 10
        while True:
            try:
                item = q.get(timeout=timeout)
            except queue.Empty:
                print("[pipeline] timed out waiting for a reply")
                audio, sr = self.canned["network"]
                yield (persona.FALLBACK_LINES["network"], audio, sr)
                return
            if item is _DONE:
                return
            yield item

    def speak_lines(self, lines, timing: dict[str, float] | None = None) -> None:
        """Play sentences one by one: jitter while talking, dart between sentences."""
        start_timeout = self.cfg["audio"]["remote"]["start_timeout"]
        if self.mic:
            self.mic.mute()
        if self._reaction is not None:  # let the "Ooh!" finish before the real reply starts
            self._reaction.finished.wait(self._reaction.duration_s + 1.0)
            self._reaction = None
        first = True
        for text, audio, sr in lines:
            self.motion.talk_start()
            if self.speaker.is_live():
                print(f"FLY: {text}", flush=True)  # the print-only speakers print it themselves
            handle = self.speaker.play(audio, sr, text)
            if not handle.started.wait(start_timeout):
                print("[speaker] no 'started' from the laptop — using estimated timing")
                handle.mark_started()
            if first and timing is not None:
                timing["first_audio"] = time.monotonic()
                self._log_timing(timing)
            first = False
            self._feed_loudness(handle, audio, sr, text)
            if not handle.finished.wait(handle.duration_s + 3.0):
                print("[speaker] no 'finished' from the laptop — moving on")
            self.motion.loudness(0.0)
            self.motion.sentence_end().wait(2.0)  # the dart + beat between thoughts
        if self.mic:
            self.mic.unmute(after_s=self.speaker.tail_s)

    def _feed_loudness(self, handle, audio, sr, text) -> None:
        """Stream the sentence's loudness to the motion thread, in step with playback."""
        if audio is not None and len(audio):
            env = loudness_envelope(audio, sr, ENVELOPE_FRAME_MS)
        else:
            env = fake_envelope(text, handle.duration_s, ENVELOPE_FRAME_MS)
        frame = ENVELOPE_FRAME_MS / 1000.0
        t0 = handle.started_at or time.monotonic()
        for i, value in enumerate(env):
            if handle.finished.is_set():
                break
            delay = t0 + i * frame - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self.motion.loudness(float(value))

    @staticmethod
    def _log_timing(t: dict[str, float]) -> None:
        e = t["end_of_speech"]
        parts = [f"transcript +{t['transcript'] - e:.2f}s"]
        if "first_sentence" in t:
            parts.append(f"first sentence +{t['first_sentence'] - e:.2f}s")
        parts.append(f"first audio +{t['first_audio'] - e:.2f}s")
        if "photo" in t:
            parts.append("with photo" if t["photo"] else "no photo")
        print("[timing] end of speech → " + " → ".join(parts))

    # ---------------------------------------------------------- shutdown

    def shutdown(self) -> None:
        print("\n[shutdown] going home…")
        try:
            self.motion.home().wait(3)
        finally:
            self.motion.stop()
            self.servos.release_all()
            if self.mic:
                self.mic.stop()
            self.speaker.close()
        print("[shutdown] bye!")


def main() -> None:
    p = argparse.ArgumentParser(description="Fly on the Wall demo")
    p.add_argument("--no-servos", action="store_true", help="mock servos (print positions instead)")
    p.add_argument("--text", action="store_true", help="type instead of talking; print replies")
    p.add_argument("--push-to-talk", action="store_true", help="press Enter to start/stop recording")
    p.add_argument("--no-camera", action="store_true", help="don't use the camera (the fly is blind)")
    p.add_argument("--speaker", choices=["remote", "local"], help="where the voice plays (default from config.yaml)")
    p.add_argument("--config", default=str(PROJECT_DIR / "config.yaml"))
    args = p.parse_args()

    load_dotenv(PROJECT_DIR / ".env")
    cfg = load_config(args.config)
    fly = Fly(cfg, args)
    try:
        fly.run()
    except KeyboardInterrupt:
        pass
    finally:
        fly.shutdown()


if __name__ == "__main__":
    main()
