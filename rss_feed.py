"""RSS 2.0 podcast feed XML builder.

Generates a valid podcast RSS feed compatible with Apple Podcasts and other
podcatchers, including <enclosure> tags pointing to Storj-hosted audio files.
"""

from __future__ import annotations

import datetime
from typing import TYPE_CHECKING
from urllib.parse import quote
from xml.etree import ElementTree as ET

if TYPE_CHECKING:
    from config import RSSConfig
    from feed.models import Episode


def _utcnow() -> datetime.datetime:
    """Timezone-aware current UTC time."""
    return datetime.datetime.now(datetime.UTC)


def _format_rfc2822(dt: datetime.datetime) -> str:
    """Format a datetime as an RFC 2822 UTC string for RSS pubDate.

    Aware datetimes are converted to UTC; naive datetimes (e.g. values read back
    from SQLite, which drops tzinfo) are assumed to already be UTC. Either way
    the emitted string carries the +0000 offset.
    """
    if dt.tzinfo is not None:
        dt = dt.astimezone(datetime.UTC)
    return dt.strftime("%a, %d %b %Y %H:%M:%S +0000")


def _enclosure_url(ep: "Episode", config: "RSSConfig", enclosure_token: str) -> str | None:
    """Resolve the enclosure URL for an episode.

    When ``private_audio_urls`` is set, point at the app's token-protected
    /audio route (derived from rss.link) so the stored object can stay private.
    ``enclosure_token`` is the token embedded in that URL — for a per-show feed
    this is the show's own token, so subscribers never see the master token.
    Otherwise use the episode's stored public ``audio_url``.
    """
    if config.private_audio_urls:
        base = config.link.rstrip("/")
        return f"{base}/audio/{ep.id}.mp3?token={quote(enclosure_token, safe='')}"
    return ep.audio_url


def build_rss(
    episodes: list["Episode"],
    config: "RSSConfig",
    *,
    title: str | None = None,
    description: str | None = None,
    enclosure_token: str | None = None,
) -> str:
    """Build a valid RSS 2.0 podcast XML feed.

    Args:
        episodes: Episode instances with status='ready'.
        config: RSS configuration from config.yaml (channel link/language/image
            and the private_audio_urls flag).
        title: Override the channel title (e.g. a specific Show's title).
            Defaults to ``config.title``.
        description: Override the channel description. Defaults to
            ``config.description``.
        enclosure_token: Token to embed in private /audio enclosure URLs.
            Defaults to ``config.secure_token`` (the master token), preserving
            legacy behavior; per-show feeds pass the show's own token.

    Returns:
        A string containing the RSS XML document.
    """
    channel_title = title if title is not None else config.title
    channel_description = description if description is not None else config.description
    token = enclosure_token if enclosure_token is not None else config.secure_token
    # Register iTunes namespace
    ITUNES_NS = "http://www.itunes.com/dtds/podcast-1.0.dtd"

    ET.register_namespace("itunes", ITUNES_NS)
    ET.register_namespace("content", "http://purl.org/rss/1.0/modules/content/")

    rss = ET.Element("rss", version="2.0")

    channel = ET.SubElement(rss, "channel")

    # --- Required channel elements ---
    ET.SubElement(channel, "title").text = channel_title
    ET.SubElement(channel, "link").text = config.link
    ET.SubElement(channel, "description").text = channel_description
    ET.SubElement(channel, "language").text = config.language
    ET.SubElement(channel, "lastBuildDate").text = _format_rfc2822(_utcnow())

    # --- iTunes channel elements ---
    ET.SubElement(channel, "{http://www.itunes.com/dtds/podcast-1.0.dtd}author").text = config.author
    ET.SubElement(channel, "{http://www.itunes.com/dtds/podcast-1.0.dtd}summary").text = channel_description
    ET.SubElement(channel, "{http://www.itunes.com/dtds/podcast-1.0.dtd}explicit").text = "no"

    ET.SubElement(
        channel, "{http://www.itunes.com/dtds/podcast-1.0.dtd}category",
        attrib={"text": "Technology"},
    )

    if config.image_url:
        ET.SubElement(channel, "{http://www.itunes.com/dtds/podcast-1.0.dtd}image").set(
            "href", config.image_url
        )

    # --- Episode items ---
    for ep in episodes:
        item = ET.SubElement(channel, "item")

        title_text = ep.title or "Untitled Episode"
        ET.SubElement(item, "title").text = title_text

        # GUID based on episode ID for uniqueness
        ET.SubElement(item, "guid", isPermaLink="false").text = f"episode-{ep.id}"

        pub_date = ep.created_at or _utcnow()
        ET.SubElement(item, "pubDate").text = _format_rfc2822(pub_date)

        description_text = ep.summary or title_text
        ET.SubElement(item, "description").text = description_text
        ET.SubElement(
            item, "{http://www.itunes.com/dtds/podcast-1.0.dtd}summary"
        ).text = description_text

        if ep.duration_seconds:
            hours = ep.duration_seconds // 3600
            minutes = (ep.duration_seconds % 3600) // 60
            seconds = ep.duration_seconds % 60
            duration_str = f"{hours:01d}:{minutes:02d}:{seconds:02d}"
            ET.SubElement(
                item, "{http://www.itunes.com/dtds/podcast-1.0.dtd}duration"
            ).text = duration_str

        ET.SubElement(
            item, "{http://www.itunes.com/dtds/podcast-1.0.dtd}explicit"
        ).text = "no"

        # --- Audio enclosure ---
        enclosure_url = _enclosure_url(ep, config, token)
        if enclosure_url:
            ET.SubElement(
                item, "enclosure",
                url=enclosure_url,
                length=str(ep.file_size_bytes or 0),
                type="audio/mpeg",
            )

        if ep.source_url:
            ET.SubElement(item, "link").text = ep.source_url

    # Pretty-print XML
    ET.indent(rss, space="  ")
    xml_declaration = '<?xml version="1.0" encoding="UTF-8"?>\n'
    return xml_declaration + ET.tostring(rss, encoding="unicode")