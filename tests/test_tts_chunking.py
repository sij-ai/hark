"""Tests for TTS text chunking (no network)."""

from __future__ import annotations

from tts import TTS_CHAR_LIMIT, split_into_chunks


def test_empty_text_returns_empty_list():
    assert split_into_chunks("") == []
    assert split_into_chunks("   ") == []


def test_short_text_single_chunk():
    text = "Hello world. This is short."
    assert split_into_chunks(text) == [text]


def test_all_chunks_within_limit():
    sentence = "This is a test sentence about podcasts and audio generation. "
    text = sentence * 300  # well over the limit
    chunks = split_into_chunks(text)
    assert len(chunks) > 1
    assert all(len(c) <= TTS_CHAR_LIMIT for c in chunks)


def test_splits_on_sentence_boundaries():
    a = "A" * 3000
    b = "B" * 3000
    text = f"{a}. {b}. Done now."
    chunks = split_into_chunks(text, limit=4000)
    # The two long sentences should land in separate chunks, not be merged.
    assert len(chunks) >= 2
    assert all(len(c) <= 4000 for c in chunks)


def test_oversized_single_sentence_hard_split():
    # One sentence with no boundaries, longer than the limit.
    text = "word " * 2000  # ~10000 chars, no sentence-ending punctuation
    chunks = split_into_chunks(text, limit=1000)
    assert all(len(c) <= 1000 for c in chunks)
    assert len(chunks) >= 2


def test_no_content_lost_roughly():
    text = ("Sentence number one is here. " * 400).strip()
    chunks = split_into_chunks(text)
    # Rejoining should preserve all the alphabetic content (whitespace may shift).
    rejoined = "".join(chunks).replace(" ", "")
    assert rejoined == text.replace(" ", "")
