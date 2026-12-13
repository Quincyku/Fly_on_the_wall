"""Checks for splitting streamed replies into sentences."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from llm import SentenceSplitter  # noqa: E402


def split_streamed(text, chunk=3):
    s = SentenceSplitter()
    out = []
    for i in range(0, len(text), chunk):
        out += s.feed(text[i : i + chunk])
    return out + s.flush()


def test_basic_split():
    assert split_streamed("Oh hey! What's up? I'm a fly.") == ["Oh hey!", "What's up?", "I'm a fly."]


def test_abbreviations_and_numbers_do_not_split():
    out = split_streamed("Dr. Smith ate 3.5 sandwiches. Wow, J. Doe too!")
    assert out == ["Dr. Smith ate 3.5 sandwiches.", "Wow, J. Doe too!"]


def test_quotes_stay_with_their_sentence():
    assert split_streamed('He said "buzz off." Rude!') == ['He said "buzz off."', "Rude!"]
