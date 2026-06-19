"""Tests for MP3 chunk concatenation (ffmpeg path + raw fallback)."""

from __future__ import annotations

import audio
from audio import combine_mp3_chunks


def test_empty_chunks():
    combined, duration, size = combine_mp3_chunks([])
    assert combined == b""
    assert duration == 0
    assert size == 0


def test_raw_fallback_when_ffmpeg_unavailable(monkeypatch):
    monkeypatch.setattr(audio, "_ffmpeg_available", lambda: False)
    # Duration probing is stubbed so we don't depend on real MP3 frames.
    monkeypatch.setattr(audio, "probe_mp3", lambda data: (3, len(data)))

    chunks = [b"AAAA", b"BBBB", b"CCCC"]
    combined, duration, size = combine_mp3_chunks(chunks)

    assert combined == b"AAAABBBBCCCC"  # raw byte join
    assert duration == 9  # 3 per chunk, summed
    assert size == len(combined)


def test_falls_back_when_ffmpeg_fails(monkeypatch):
    monkeypatch.setattr(audio, "_ffmpeg_available", lambda: True)
    monkeypatch.setattr(audio, "probe_mp3", lambda data: (1, len(data)))

    def _boom(chunks):
        raise RuntimeError("ffmpeg blew up")

    monkeypatch.setattr(audio, "_concat_with_ffmpeg", _boom)

    chunks = [b"XX", b"YY"]
    combined, duration, size = combine_mp3_chunks(chunks)

    # Job must not crash; raw concatenation is used instead.
    assert combined == b"XXYY"
    assert duration == 2
    assert size == 4


def test_uses_ffmpeg_result_when_available(monkeypatch):
    monkeypatch.setattr(audio, "_ffmpeg_available", lambda: True)
    monkeypatch.setattr(audio, "probe_mp3", lambda data: (5, len(data)))
    monkeypatch.setattr(audio, "_concat_with_ffmpeg", lambda chunks: b"REMUXED")

    combined, duration, size = combine_mp3_chunks([b"a", b"b"])
    assert combined == b"REMUXED"
    assert duration == 10
    assert size == len(b"REMUXED")
