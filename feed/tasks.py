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
import logging

from django.conf import settings
from django.db import transaction
from django_rq import job

from .models import Episode, Source, SourceItem

logger = logging.getLogger(__name__)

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


def _decode_header(raw: str | None) -> str:
    """Decode an RFC 2047 email header (e.g. a Subject) to a plain str."""
    from email.header import decode_header, make_header

    if not raw:
        return ""
    try:
        return str(make_header(decode_header(raw)))
    except Exception:
        return raw


def _extract_email_body(message) -> str:
    """Return readable text from an email.message.Message.

    Prefers a text/plain part; falls back to text/html run through the existing
    extractor. Walks multipart messages and skips attachments.
    """
    from extractor import extract_from_html

    def _part_text(part) -> str:
        charset = part.get_content_charset() or "utf-8"
        try:
            return part.get_payload(decode=True).decode(charset, errors="replace")
        except Exception:
            return ""

    plain_parts: list[str] = []
    html_parts: list[str] = []

    if message.is_multipart():
        for part in message.walk():
            if part.is_multipart():
                continue
            disposition = str(part.get("Content-Disposition") or "")
            if "attachment" in disposition.lower():
                continue
            ctype = part.get_content_type()
            if ctype == "text/plain":
                plain_parts.append(_part_text(part))
            elif ctype == "text/html":
                html_parts.append(_part_text(part))
    else:
        if message.get_content_type() == "text/html":
            html_parts.append(_part_text(message))
        else:
            plain_parts.append(_part_text(message))

    plain = "\n".join(p for p in plain_parts if p).strip()
    if plain:
        return plain
    html = "\n".join(p for p in html_parts if p).strip()
    if html:
        return extract_from_html(html).strip()
    return ""


@job
def poll_email_source(source_id: int) -> dict:
    """RQ job: ingest UNSEEN emails from an email Source's IMAP inbox.

    Connects with imaplib, searches the configured folder for unread messages,
    turns each into a SourceItem (subject as title, decoded body as content),
    dedupes by Message-ID (or Subject+Date), and marks the message SEEN so it is
    not reprocessed. Non-email sources and unconfigured/failed IMAP exit
    gracefully without raising — the worker keeps running.
    """
    import email
    import imaplib

    source = Source.objects.filter(pk=source_id).select_related("show").first()
    if source is None:
        return {"error": f"Source {source_id} not found"}
    if source.source_type != "email":
        return {"status": "skipped", "reason": "not an email source", "source_id": source_id}

    cfg = settings.HARK_CONFIG.email
    if not cfg.imap_configured:
        logger.warning("poll_email_source: IMAP is not configured; skipping")
        return {"status": "skipped", "reason": "imap not configured", "source_id": source_id}

    created = 0
    skipped = 0
    conn = None
    try:
        conn = imaplib.IMAP4_SSL(cfg.imap_host, cfg.imap_port)
        conn.login(cfg.imap_user, cfg.imap_pass)
        conn.select(cfg.imap_folder)

        typ, data = conn.search(None, "UNSEEN")
        if typ != "OK":
            return {"status": "ok", "source_id": source_id, "created": 0, "skipped": 0}

        msg_nums = data[0].split()
        for num in msg_nums:
            typ, msg_data = conn.fetch(num, "(RFC822)")
            if typ != "OK" or not msg_data or not msg_data[0]:
                continue
            message = email.message_from_bytes(msg_data[0][1])

            subject = _decode_header(message.get("Subject")) or "Untitled email"
            message_id = (message.get("Message-ID") or "").strip()
            date = (message.get("Date") or "").strip()
            basis = message_id or f"{subject}|{date}"
            content_hash = hashlib.sha256(basis.encode("utf-8")).hexdigest()

            if SourceItem.objects.filter(
                source=source, content_hash=content_hash
            ).exists():
                skipped += 1
                # Still mark seen so we don't keep fetching the same message.
                conn.store(num, "+FLAGS", "\\Seen")
                continue

            body = _extract_email_body(message)
            SourceItem.objects.create(
                show=source.show,
                source=source,
                title=subject[:500],
                url="",
                content_text=body,
                content_hash=content_hash,
            )
            created += 1
            conn.store(num, "+FLAGS", "\\Seen")

        return {
            "status": "ok",
            "source_id": source_id,
            "created": created,
            "skipped": skipped,
        }
    except (imaplib.IMAP4.error, OSError) as e:
        logger.exception("poll_email_source: IMAP error for source %s", source_id)
        return {"status": "failed", "source_id": source_id, "error": str(e)}
    finally:
        if conn is not None:
            try:
                conn.logout()
            except Exception:
                pass


def _briefing_summary(items: list[SourceItem]) -> str:
    """Markdown bullet list of the sources used, for the episode show notes."""
    lines = ["Sources in this briefing:", ""]
    for item in items:
        if item.url:
            lines.append(f"- {item.title} — {item.url}")
        else:
            lines.append(f"- {item.title}")
    return "\n".join(lines)


def _send_briefing_receipt(show, episode: Episode, script: str, summary: str) -> bool:
    """Email a briefing receipt to the show's notification_email, if set.

    Returns True if an email was sent. Failures (bad SMTP creds, network) are
    logged and swallowed so a briefing is never lost to a mail problem.
    """
    if not show.notification_email:
        return False
    if not settings.HARK_CONFIG.email.smtp_configured:
        logger.info("briefing receipt skipped: SMTP not configured")
        return False

    from django.core.mail import send_mail

    body = f"{summary}\n\n---\n\nTranscript:\n\n{script}"
    try:
        send_mail(
            subject=episode.title,
            message=body,
            from_email=settings.DEFAULT_FROM_EMAIL,
            recipient_list=[show.notification_email],
            fail_silently=False,
        )
        return True
    except Exception:
        logger.exception(
            "briefing receipt failed to send for show %s episode %s",
            show.pk,
            episode.pk,
        )
        return False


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

    summary = _briefing_summary(items)
    episode = Episode.objects.create(
        show_id=show_id,
        title="Daily Briefing",
        summary=summary,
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

    # Async receipt: email the transcript + cited sources to the show's owner.
    receipt_sent = _send_briefing_receipt(episode.show, episode, script, summary)

    return {
        "status": "ready",
        "show_id": show_id,
        "episode_id": episode.pk,
        "audio_url": audio_url,
        "item_count": len(items),
        "receipt_sent": receipt_sent,
    }
