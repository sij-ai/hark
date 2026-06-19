"""Tests for RSS feed generation."""

from __future__ import annotations

import datetime
from types import SimpleNamespace
from xml.etree import ElementTree as ET

from config import RSSConfig
from rss_feed import _format_rfc2822, build_rss


def _episode(**overrides):
    base = dict(
        id=1,
        title="Episode One",
        summary="A summary",
        source_url="https://example.com/a",
        audio_url="https://cdn.example.com/episodes/1.mp3",
        object_key="episodes/1.mp3",
        file_size_bytes=12345,
        duration_seconds=3661,  # 1:01:01
        status="ready",
        created_at=datetime.datetime(2026, 1, 2, 3, 4, 5, tzinfo=datetime.UTC),
    )
    base.update(overrides)
    return SimpleNamespace(**base)


def _cfg(**overrides):
    base = dict(secure_token="tok", link="http://testserver", private_audio_urls=True)
    base.update(overrides)
    return RSSConfig(**base)


def test_valid_xml_and_required_channel_fields():
    xml = build_rss([_episode()], _cfg())
    root = ET.fromstring(xml)
    assert root.tag == "rss"
    channel = root.find("channel")
    assert channel.find("title").text == "My Private Podcast"
    assert channel.find("lastBuildDate").text.endswith("+0000")


def test_pubdate_is_rfc2822_utc():
    xml = build_rss([_episode()], _cfg())
    root = ET.fromstring(xml)
    pub = root.find("channel/item/pubDate").text
    assert pub == "Fri, 02 Jan 2026 03:04:05 +0000"


def test_private_audio_url_enclosure():
    xml = build_rss([_episode()], _cfg(private_audio_urls=True))
    root = ET.fromstring(xml)
    enc = root.find("channel/item/enclosure")
    assert enc.get("url") == "http://testserver/audio/1.mp3?token=tok"
    assert enc.get("type") == "audio/mpeg"
    assert enc.get("length") == "12345"


def test_public_audio_url_enclosure_when_disabled():
    xml = build_rss([_episode()], _cfg(private_audio_urls=False))
    root = ET.fromstring(xml)
    enc = root.find("channel/item/enclosure")
    assert enc.get("url") == "https://cdn.example.com/episodes/1.mp3"


def test_token_is_url_encoded():
    xml = build_rss([_episode()], _cfg(secure_token="a b/c&d"))
    root = ET.fromstring(xml)
    url = root.find("channel/item/enclosure").get("url")
    assert "a%20b%2Fc%26d" in url


def test_duration_formatting():
    xml = build_rss([_episode()], _cfg())
    root = ET.fromstring(xml)
    ns = {"itunes": "http://www.itunes.com/dtds/podcast-1.0.dtd"}
    dur = root.find("channel/item/itunes:duration", ns).text
    assert dur == "1:01:01"


def test_format_rfc2822_converts_aware_to_utc():
    # 12:00 in a +05:00 zone is 07:00 UTC.
    tz = datetime.timezone(datetime.timedelta(hours=5))
    dt = datetime.datetime(2026, 6, 1, 12, 0, 0, tzinfo=tz)
    assert _format_rfc2822(dt) == "Mon, 01 Jun 2026 07:00:00 +0000"
