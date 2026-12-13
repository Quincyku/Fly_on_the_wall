"""Talk to Claude (streaming) and hand back complete sentences as soon as they're ready."""

from __future__ import annotations

import re
from typing import Any, Iterator

import persona


class LLMError(RuntimeError):
    """The API call failed (network, rate limit, server error…)."""


class RefusalError(RuntimeError):
    """The model declined to answer."""


# ---------------------------------------------------------------------------
# Sentence splitting
# ---------------------------------------------------------------------------

_ABBREVIATIONS = {
    "mr", "mrs", "ms", "dr", "prof", "sr", "jr", "st", "vs", "etc", "e.g", "i.e",
    "approx", "dept", "est", "no", "inc", "ltd", "co", "mt", "ft", "u.s", "a.m", "p.m",
}
# End punctuation, then any closing quotes/brackets, then whitespace.
_BOUNDARY = re.compile(r"[.!?]+[\"')\]]*\s+")


class SentenceSplitter:
    """Feed it streamed text; it returns sentences once they're definitely complete."""

    def __init__(self) -> None:
        self.buf = ""

    def feed(self, text: str) -> list[str]:
        self.buf += text
        out = []
        start = 0
        for m in _BOUNDARY.finditer(self.buf):
            candidate = self.buf[start : m.end()].strip()
            if self._is_real_end(self.buf[: m.start() + 1]):
                if candidate:
                    out.append(candidate)
                start = m.end()
        self.buf = self.buf[start:]
        return out

    def flush(self) -> list[str]:
        rest = self.buf.strip()
        self.buf = ""
        return [rest] if rest else []

    @staticmethod
    def _is_real_end(text_up_to_punct: str) -> bool:
        if not text_up_to_punct.endswith("."):
            return True  # ! and ? always end a sentence
        word = re.split(r"\s", text_up_to_punct[:-1].rstrip())[-1].lower().lstrip("(\"'")
        if word in _ABBREVIATIONS:
            return False
        if len(word) == 1 and word.isalpha():
            return False  # an initial, like "J. Smith"
        return True


# ---------------------------------------------------------------------------
# The model
# ---------------------------------------------------------------------------

def _keepalive_http(anthropic: Any) -> Any:
    """An HTTP client that keeps the API connection open for 2 minutes between requests.

    The SDK's default closes an idle connection after 5 s, so every elevator turn would
    pay for a fresh secure connection. Returns None (= SDK default) if this SDK is different.
    """
    try:
        try:
            import httpx2 as httpx  # newer SDKs
        except ImportError:
            import httpx  # older SDKs
        return anthropic.DefaultHttpxClient(limits=httpx.Limits(max_connections=10, keepalive_expiry=120))
    except Exception:  # noqa: BLE001
        return None


class FlyBrain:
    """Keeps the conversation history and streams replies from Claude."""

    def __init__(self, cfg: dict[str, Any]):
        import anthropic

        self.anthropic = anthropic
        c = cfg["llm"]
        self.model = c["model"]
        self.max_tokens = int(c["max_tokens"])
        self.effort = c.get("effort")
        self.thinking = c.get("thinking", "disabled")
        self.history_turns = int(c["history_turns"])
        self.max_sentences = int(c.get("max_sentences", 0))  # 0 = no limit
        self.client = anthropic.Anthropic(timeout=float(c["timeout_s"]), max_retries=1, http_client=_keepalive_http(anthropic))
        self.history: list[dict[str, str]] = []

    def warm_up_async(self) -> None:
        """Open the connection to the API in the background (call when someone starts talking).

        Setting up a secure connection takes a few hundred ms on a phone hotspot. Doing it
        while the person is still talking means the real request can start right away.
        This is a free call: it only looks up the model's info.
        """
        import threading

        def warm() -> None:
            try:
                self.client.with_options(max_retries=0, timeout=5).models.retrieve(self.model)
            except Exception:  # noqa: BLE001 — warming up is optional
                pass

        threading.Thread(target=warm, daemon=True).start()

    def reset(self) -> None:
        self.history = []

    def note_assistant_line(self, text: str) -> None:
        """Record something the fly said on its own (like the opening line)."""
        if self.history and self.history[-1]["role"] == "assistant":
            self.history[-1]["content"] += " " + text
        else:
            self.history.append({"role": "assistant", "content": text})

    def reply_sentences(self, user_text: str, photo: bytes | None = None) -> Iterator[str]:
        """Stream a reply to `user_text`, yielding one sentence at a time.

        `photo` (JPEG bytes) is what the fly sees right now. It's sent with this
        message only; the history keeps just the words, so later turns stay fast.

        Raises LLMError on network/API problems and RefusalError if the model declines.
        """
        messages = self._messages_with(user_text)
        if photo:
            import base64

            text = messages[-1]["content"]
            messages[-1]["content"] = [
                {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                             "data": base64.standard_b64encode(photo).decode("ascii")}},
                {"type": "text", "text": text},
            ]
        kwargs: dict[str, Any] = dict(
            model=self.model, max_tokens=self.max_tokens, system=persona.SYSTEM_PROMPT, messages=messages,
        )
        if self.effort:
            kwargs["output_config"] = {"effort": self.effort}
        if self.thinking:
            kwargs["thinking"] = {"type": self.thinking}

        splitter = SentenceSplitter()
        spoken: list[str] = []
        a = self.anthropic
        cut_short = False
        try:
            with self.client.messages.stream(**kwargs) as stream:
                for delta in stream.text_stream:
                    for s in splitter.feed(delta):
                        spoken.append(s)
                        yield s
                        if self.max_sentences and len(spoken) >= self.max_sentences:
                            cut_short = True  # enough for an elevator ride: stop listening to the rest
                            break
                    if cut_short:
                        break
                final = None if cut_short else stream.get_final_message()
            if not cut_short:
                for s in splitter.flush():
                    if self.max_sentences and len(spoken) >= self.max_sentences:
                        break
                    spoken.append(s)
                    yield s
        except a.APIConnectionError as e:  # includes timeouts
            raise LLMError(f"can't reach the API: {e}") from e
        except a.RateLimitError as e:
            raise LLMError("rate limited") from e
        except a.AuthenticationError as e:
            raise LLMError("bad ANTHROPIC_API_KEY (check your .env)") from e
        except a.APIStatusError as e:
            raise LLMError(f"API error {e.status_code}: {e.message}") from e

        if final is not None and final.stop_reason == "refusal" and not spoken:
            raise RefusalError("model declined")

        # Only remember the turn if it worked.
        self.history.append({"role": "user", "content": user_text})
        self.history.append({"role": "assistant", "content": " ".join(spoken) or "..."})
        self.history = self.history[-2 * self.history_turns :]

    def _messages_with(self, user_text: str) -> list[dict[str, Any]]:
        msgs = [dict(m) for m in self.history]
        # The API wants the conversation to start with the user. If the fly spoke
        # first (the opening line), put that inside a short first user turn.
        while msgs and msgs[0]["role"] == "assistant":
            first = msgs.pop(0)
            msgs.insert(0, {"role": "user", "content": f"(Someone just stepped into the elevator. You said: \"{first['content']}\")"})
            if len(msgs) > 1 and msgs[1]["role"] == "user":
                msgs[0]["content"] += " " + msgs.pop(1)["content"]
        if msgs and msgs[-1]["role"] == "user":
            msgs[-1]["content"] += " " + user_text
        else:
            msgs.append({"role": "user", "content": user_text})
        return msgs
