"""django-rq background tasks.

Three jobs:
  * ``process_episode`` — turn a manually-created Episode into narrated audio.
  * ``fetch_source`` — ingest an RSS Source's entries into SourceItems.
  * ``generate_briefing`` — synthesize a Show's un-briefed SourceItems into a
    single briefing Episode.

The heavy lifting lives in the framework-agnostic root modules (extractor,
summarizer, tts, audio, storage); these tasks orchestrate them and persist state
via the Django ORM.
"""

from __future__ import annotations

import asyncio
import hashlib

from django.conf import settings
from django.db import transaction
from django_rq import job

from .models import Episode, Source, SourceItem

# Cap on how many items a single briefing folds together.
BRIEFING_ITEM_LIMIT = 10


def _object_key_for(episode: Episode) -> str:
    """Build a deterministic storage key for an episode's audio."""
    safe_title = "".join(
        c for c in (episode.title or "episode") if c.isalnum() or c in "._- "
    )[:60]
    safe_title = safe_title.strip().replace(" ", "_") or "episode"
    return f"episodes/{episode.pk}-{safe_title}.mp3"


def _synthesize_and_store(episode: Episode, narration: str) -> str:
    """Generate TTS for ``narration``, store the MP3, mark the episode ready.

    Sets duration/size/object_key/audio_url and status='ready', then saves.
    Returns the stored audio URL. Used by both manual episodes and briefings.
    """
    config = settings.HARK_CONFIG

    from tts import generate_tts_chunked

    audio_parts = asyncio.run(
        generate_tts_chunked(
            text=narration,
            api_key=config.elevenlabs.api_key,
            voice_id=config.elevenlabs.voice_id,
            model_id=config.elevenlabs.model_id,
        )
    )

    from audio import combine_mp3_chunks
    from storage import save_audio

    audio_bytes, duration_seconds, file_size_bytes = combine_mp3_chunks(audio_parts)
    episode.duration_seconds = duration_seconds
    episode.file_size_bytes = file_size_bytes

    object_key = _object_key_for(episode)
    audio_url = save_audio(
        data=audio_bytes,
        object_key=object_key,
        storage_config=config.storage,
        storj_config=config.storj,
        content_type="audio/mpeg",
    )
    episode.object_key = object_key
    episode.audio_url = audio_url
    episode.status = "ready"
    episode.save()
    return audio_url


@job
def process_episode(episode_id: int) -> dict:
    """RQ job: process a manually-created episode through the full pipeline.

    Steps:
        1. Load episode; skip if already ready (idempotent); mark 'processing'
        2. Fetch + extract article text if source_url is set (and not cached)
        3. Summarize via OpenRouter only if episode.summarize is set
        4. Generate TTS, combine, store the MP3, mark 'ready'
    """
    config = settings.HARK_CONFIG

    try:
        episode = Episode.objects.filter(pk=episode_id).first()
        if episode is None:
            return {"error": f"Episode {episode_id} not found"}

        # Step 1: Idempotency — a completed episode is never reprocessed.
        if episode.status == "ready":
            return {
                "status": "ready",
                "episode_id": episode_id,
                "audio_url": episode.audio_url,
                "skipped": True,
            }

        episode.status = "processing"
        episode.error_message = None
        episode.save(update_fields=["status", "error_message", "updated_at"])

        # Step 2: Resolve source text.
        source_text = episode.source_text
        if not source_text and episode.source_url:
            from extractor import extract_from_html
            from summarizer import fetch_article_text

            html = asyncio.run(fetch_article_text(episode.source_url))
            source_text = extract_from_html(html, episode.source_url)
            episode.source_text = source_text
            episode.save(update_fields=["source_text", "updated_at"])

        if not source_text or not source_text.strip():
            raise ValueError("No source text or URL provided for the episode")

        # Step 3: Summarize only when requested; otherwise narrate the full text.
        if episode.summarize:
            from summarizer import summarize_text

            narration = asyncio.run(
                summarize_text(
                    text=source_text,
                    api_key=config.openrouter.api_key,
                    model=config.openrouter.model,
                    base_url=config.openrouter.base_url,
                    max_tokens=config.openrouter.max_tokens,
                )
            )
            episode.summary = narration
            episode.save(update_fields=["summary", "updated_at"])
        else:
            narration = source_text

        # Step 4: TTS → combine → store → ready.
        audio_url = _synthesize_and_store(episode, narration)

        return {"status": "ready", "episode_id": episode_id, "audio_url": audio_url}

    except Exception as e:
        episode = Episode.objects.filter(pk=episode_id).first()
        if episode is not None:
            episode.status = "failed"
            episode.error_message = str(e)
            episode.save(update_fields=["status", "error_message", "updated_at"])
        return {"status": "failed", "episode_id": episode_id, "error": str(e)}


def _hash_entry(link: str, title: str) -> str:
    """SHA-256 of the entry's link (preferred) or title (fallback)."""
    basis = (link or title or "").strip()
    return hashlib.sha256(basis.encode("utf-8")).hexdigest()


@job
def fetch_source(source_id: int) -> dict:
    """RQ job: ingest an RSS source's entries into SourceItems.

    Parses ``source.url`` with feedparser. For each entry, dedupes by the
    SHA-256 of its link (or title), fetches + extracts the article text, and
    creates a SourceItem. Non-RSS sources exit immediately.
    """
    import feedparser

    from extractor import extract_from_html
    from summarizer import fetch_article_text

    source = Source.objects.filter(pk=source_id).select_related("show").first()
    if source is None:
        return {"error": f"Source {source_id} not found"}
    if source.source_type != "rss":
        return {"status": "skipped", "reason": "not an rss source", "source_id": source_id}

    parsed = feedparser.parse(source.url)
    created = 0
    skipped = 0
    for entry in parsed.entries:
        link = getattr(entry, "link", "") or ""
        title = getattr(entry, "title", "") or "Untitled"
        content_hash = _hash_entry(link, title)

        if SourceItem.objects.filter(source=source, content_hash=content_hash).exists():
            skipped += 1
            continue

        content_text = ""
        if link:
            try:
                html = asyncio.run(fetch_article_text(link))
                content_text = extract_from_html(html, link)
            except Exception:
                # A single unreachable/unsafe article shouldn't abort the run;
                # store the item with whatever summary the feed provided.
                content_text = getattr(entry, "summary", "") or ""

        SourceItem.objects.create(
            show=source.show,
            source=source,
            title=title[:500],
            url=link[:2000],
            content_text=content_text,
            content_hash=content_hash,
        )
        created += 1

    return {
        "status": "ok",
        "source_id": source_id,
        "created": created,
        "skipped": skipped,
    }


def _briefing_summary(items: list[SourceItem]) -> str:
    """Markdown bullet list of the sources used, for the episode show notes."""
    lines = ["Sources in this briefing:", ""]
    for item in items:
        if item.url:
            lines.append(f"- {item.title} — {item.url}")
        else:
            lines.append(f"- {item.title}")
    return "\n".join(lines)


@job
def generate_briefing(show_id: int) -> dict:
    """RQ job: synthesize a show's un-briefed SourceItems into one Episode.

    Selects up to ``BRIEFING_ITEM_LIMIT`` newest un-briefed items, makes a single
    OpenRouter call with the briefing prompt, generates TTS, stores the audio,
    and creates a ready Episode whose summary lists the sources used. The items
    are marked ``is_briefed`` so they aren't reused.
    """
    config = settings.HARK_CONFIG

    items = list(
        SourceItem.objects.filter(show_id=show_id, is_briefed=False).order_by(
            "-created_at"
        )[:BRIEFING_ITEM_LIMIT]
    )
    if not items:
        return {"status": "skipped", "reason": "no new items", "show_id": show_id}

    # Combine source texts, labeled by source name + title so the model can
    # mention them naturally.
    blocks = []
    for item in items:
        source_name = item.source.name if item.source_id else "Unknown source"
        body = item.content_text or item.title
        blocks.append(f"[{source_name}] {item.title}\n{body}")
    combined = "\n\n---\n\n".join(blocks)

    from summarizer import BRIEFING_PROMPT, summarize_text

    script = asyncio.run(
        summarize_text(
            text=combined,
            api_key=config.openrouter.api_key,
            model=config.openrouter.model,
            base_url=config.openrouter.base_url,
            max_tokens=config.openrouter.max_tokens,
            prompt_template=BRIEFING_PROMPT,
        )
    )

    episode = Episode.objects.create(
        show_id=show_id,
        title="Daily Briefing",
        summary=_briefing_summary(items),
        summarize=False,
        status="processing",
    )

    try:
        audio_url = _synthesize_and_store(episode, script)
    except Exception as e:
        episode.status = "failed"
        episode.error_message = str(e)
        episode.save(update_fields=["status", "error_message", "updated_at"])
        return {"status": "failed", "show_id": show_id, "error": str(e)}

    # Mark items briefed only after the episode is safely stored.
    with transaction.atomic():
        SourceItem.objects.filter(pk__in=[i.pk for i in items]).update(is_briefed=True)

    return {
        "status": "ready",
        "show_id": show_id,
        "episode_id": episode.pk,
        "audio_url": audio_url,
        "item_count": len(items),
    }
