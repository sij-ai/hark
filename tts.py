"""ElevenLabs Text-to-Speech client.

Generates MP3 audio from podcast script text using the ElevenLabs API.
"""

from __future__ import annotations

import re

import httpx

ELEVENLABS_API_BASE = "https://api.elevenlabs.io/v1"

# ElevenLabs accepts at most 5000 characters per request.
TTS_CHAR_LIMIT = 5000

# A sentence boundary: sentence-ending punctuation (. ? !), optionally followed
# by a closing quotation mark, then whitespace, then a capital letter.
_SENTENCE_BOUNDARY = re.compile(r'(?<=[.?!])["”’\']?\s+(?=[A-Z])')


def split_into_chunks(text: str, limit: int = TTS_CHAR_LIMIT) -> list[str]:
    """Split text into chunks no longer than ``limit`` characters.

    Splits at sentence boundaries (sentence-ending punctuation optionally
    followed by a quote, then whitespace, then a capital letter) and greedily
    packs whole sentences into each chunk. A single sentence longer than the
    limit is hard-split as a last resort.
    """
    text = text.strip()
    if len(text) <= limit:
        return [text] if text else []

    sentences = _SENTENCE_BOUNDARY.split(text)

    chunks: list[str] = []
    current = ""
    for sentence in sentences:
        if not sentence:
            continue
        # Oversized single sentence: flush current, then hard-split it.
        if len(sentence) > limit:
            if current:
                chunks.append(current.strip())
                current = ""
            for i in range(0, len(sentence), limit):
                chunks.append(sentence[i : i + limit].strip())
            continue

        candidate = f"{current} {sentence}".strip() if current else sentence
        if len(candidate) <= limit:
            current = candidate
        else:
            chunks.append(current.strip())
            current = sentence

    if current.strip():
        chunks.append(current.strip())

    return [c for c in chunks if c]


async def generate_tts(
    text: str,
    api_key: str,
    voice_id: str = "21m00Tcm4TlvDq8ikWAM",
    model_id: str = "eleven_multilingual_v2",
) -> bytes:
    """Generate spoken audio from text using ElevenLabs TTS.

    Args:
        text: The text to convert to speech.
        api_key: ElevenLabs API key.
        voice_id: ElevenLabs voice ID.
        model_id: TTS model ID.

    Returns:
        Raw MP3 audio bytes.

    Raises:
        httpx.HTTPError: If the API request fails.
        ValueError: If the text is empty or too long.
    """
    if not text.strip():
        raise ValueError("Text must not be empty")

    if len(text) > TTS_CHAR_LIMIT:
        raise ValueError(
            f"Text length {len(text)} exceeds the {TTS_CHAR_LIMIT}-char limit; "
            "use generate_tts_chunked() for longer text"
        )

    url = f"{ELEVENLABS_API_BASE}/text-to-speech/{voice_id}"

    async with httpx.AsyncClient(timeout=120.0) as client:
        response = await client.post(
            url,
            headers={
                "xi-api-key": api_key,
                "Content-Type": "application/json",
                "Accept": "audio/mpeg",
            },
            json={
                "text": text,
                "model_id": model_id,
                "voice_settings": {
                    "stability": 0.5,
                    "similarity_boost": 0.75,
                },
            },
        )
        response.raise_for_status()
        return response.content


async def generate_tts_chunked(
    text: str,
    api_key: str,
    voice_id: str = "21m00Tcm4TlvDq8ikWAM",
    model_id: str = "eleven_multilingual_v2",
) -> list[bytes]:
    """Generate TTS audio for text of any length, returning one MP3 per chunk.

    Text within the limit yields a single-element list. Longer text is split at
    sentence boundaries (see ``split_into_chunks``) and each chunk is synthesized
    separately. Returning the per-chunk MP3 bytes lets the caller probe each
    chunk's duration before concatenation.
    """
    if not text.strip():
        raise ValueError("Text must not be empty")

    chunks = split_into_chunks(text)
    audio_parts: list[bytes] = []
    for chunk in chunks:
        audio_parts.append(
            await generate_tts(
                text=chunk,
                api_key=api_key,
                voice_id=voice_id,
                model_id=model_id,
            )
        )
    return audio_parts