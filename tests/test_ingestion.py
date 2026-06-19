"""Tests for RSS ingestion (fetch_source) and briefing generation.

All external I/O — feedparser network parse, article fetch/extract, the
OpenRouter LLM call, and ElevenLabs TTS — is mocked. Nothing touches the
network, Redis, or any real service.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest

import feed.tasks as tasks
from feed.models import Episode, Source, SourceItem

pytestmark = pytest.mark.django_db


def _entry(link, title, summary=""):
    return SimpleNamespace(link=link, title=title, summary=summary)


@pytest.fixture
def rss_source(make_show):
    show = make_show(slug="tech")
    return Source.objects.create(
        show=show, source_type="rss", name="Tech Feed", url="https://feed.example/rss"
    )


def _patch_feed(monkeypatch, entries):
    monkeypatch.setattr(
        "feedparser.parse", lambda url: SimpleNamespace(entries=entries)
    )


def _patch_article(monkeypatch, text="Extracted article body."):
    async def _fake_fetch(url):
        return f"<html><body>{text}</body></html>"

    monkeypatch.setattr("summarizer.fetch_article_text", _fake_fetch)
    monkeypatch.setattr("extractor.extract_from_html", lambda html, url: text)


# --- fetch_source ------------------------------------------------------------

def test_fetch_source_creates_items(rss_source, monkeypatch):
    _patch_feed(monkeypatch, [
        _entry("https://a.example/1", "Story One"),
        _entry("https://a.example/2", "Story Two"),
    ])
    _patch_article(monkeypatch, "Body text here.")

    result = tasks.fetch_source(rss_source.pk)

    assert result["status"] == "ok"
    assert result["created"] == 2
    items = SourceItem.objects.filter(source=rss_source).order_by("url")
    assert [i.title for i in items] == ["Story One", "Story Two"]
    assert all(i.content_text == "Body text here." for i in items)
    assert all(len(i.content_hash) == 64 for i in items)


def test_fetch_source_dedupes_by_hash(rss_source, monkeypatch):
    _patch_article(monkeypatch)
    _patch_feed(monkeypatch, [_entry("https://a.example/1", "Story One")])
    first = tasks.fetch_source(rss_source.pk)
    assert first["created"] == 1

    # Second run with the same entry creates nothing new.
    second = tasks.fetch_source(rss_source.pk)
    assert second["created"] == 0
    assert second["skipped"] == 1
    assert SourceItem.objects.filter(source=rss_source).count() == 1


def test_fetch_source_hashes_title_when_link_missing(rss_source, monkeypatch):
    _patch_article(monkeypatch)
    _patch_feed(monkeypatch, [_entry("", "Linkless Story")])
    result = tasks.fetch_source(rss_source.pk)
    assert result["created"] == 1
    item = SourceItem.objects.get(source=rss_source)
    assert item.title == "Linkless Story"
    # Hash is derived from the title; matches _hash_entry's basis.
    assert item.content_hash == tasks._hash_entry("", "Linkless Story")


def test_fetch_source_skips_non_rss(make_show):
    show = make_show(slug="mail")
    src = Source.objects.create(show=show, source_type="email", name="Inbox")
    result = tasks.fetch_source(src.pk)
    assert result["status"] == "skipped"
    assert SourceItem.objects.count() == 0


def test_fetch_source_tolerates_article_fetch_failure(rss_source, monkeypatch):
    _patch_feed(monkeypatch, [_entry("https://a.example/1", "S", summary="feed summary")])

    async def _boom(url):
        raise RuntimeError("network down")

    monkeypatch.setattr("summarizer.fetch_article_text", _boom)

    result = tasks.fetch_source(rss_source.pk)
    assert result["created"] == 1
    item = SourceItem.objects.get(source=rss_source)
    # Falls back to the feed-provided summary rather than aborting.
    assert item.content_text == "feed summary"


# --- generate_briefing -------------------------------------------------------

def _patch_llm_and_tts(monkeypatch, settings, tmp_path, script="Synthesized script."):
    settings.HARK_CONFIG.storage.backend = "local"
    settings.HARK_CONFIG.storage.local_dir = str(tmp_path / "media")
    settings.HARK_CONFIG.storage.public_base_url = ""

    captured = {}

    async def _fake_summarize(text, **kwargs):
        captured["text"] = text
        captured["prompt_template"] = kwargs.get("prompt_template")
        return script

    async def _fake_tts(text, **kwargs):
        captured["narration"] = text
        return [b"AUDIO"]

    monkeypatch.setattr("summarizer.summarize_text", _fake_summarize)
    monkeypatch.setattr("tts.generate_tts_chunked", _fake_tts)
    monkeypatch.setattr("audio.combine_mp3_chunks", lambda parts: (b"".join(parts), 5, 5))
    return captured


def _make_items(show, n, source):
    items = []
    for i in range(n):
        items.append(
            SourceItem.objects.create(
                show=show,
                source=source,
                title=f"Item {i}",
                url=f"https://a.example/{i}",
                content_text=f"Body {i}",
                content_hash=f"hash{i}",
            )
        )
    return items


def test_generate_briefing_creates_ready_episode(rss_source, settings, tmp_path, monkeypatch):
    show = rss_source.show
    captured = _patch_llm_and_tts(monkeypatch, settings, tmp_path)
    _make_items(show, 3, rss_source)

    result = tasks.generate_briefing(show.pk)

    assert result["status"] == "ready"
    assert result["item_count"] == 3
    ep = Episode.objects.get(pk=result["episode_id"])
    assert ep.status == "ready"
    assert ep.show_id == show.pk
    assert ep.object_key
    # Briefing prompt was used, not the default summarizer prompt.
    from summarizer import BRIEFING_PROMPT

    assert captured["prompt_template"] == BRIEFING_PROMPT
    # Narration sent to TTS is the synthesized script.
    assert captured["narration"] == "Synthesized script."


def test_generate_briefing_summary_lists_sources(rss_source, settings, tmp_path, monkeypatch):
    show = rss_source.show
    _patch_llm_and_tts(monkeypatch, settings, tmp_path)
    _make_items(show, 2, rss_source)

    result = tasks.generate_briefing(show.pk)
    ep = Episode.objects.get(pk=result["episode_id"])
    # Show notes contain each source item's title and URL.
    assert "Item 0" in ep.summary
    assert "https://a.example/0" in ep.summary
    assert "Item 1" in ep.summary


def test_generate_briefing_marks_items_briefed(rss_source, settings, tmp_path, monkeypatch):
    show = rss_source.show
    _patch_llm_and_tts(monkeypatch, settings, tmp_path)
    _make_items(show, 2, rss_source)

    tasks.generate_briefing(show.pk)
    assert SourceItem.objects.filter(show=show, is_briefed=True).count() == 2

    # A second run finds no new items.
    second = tasks.generate_briefing(show.pk)
    assert second["status"] == "skipped"


def test_generate_briefing_caps_at_limit(rss_source, settings, tmp_path, monkeypatch):
    show = rss_source.show
    _patch_llm_and_tts(monkeypatch, settings, tmp_path)
    _make_items(show, tasks.BRIEFING_ITEM_LIMIT + 5, rss_source)

    result = tasks.generate_briefing(show.pk)
    assert result["item_count"] == tasks.BRIEFING_ITEM_LIMIT
    # Leftover items remain un-briefed for a future run.
    assert SourceItem.objects.filter(show=show, is_briefed=False).count() == 5


def test_generate_briefing_no_items_is_graceful(make_show, settings):
    show = make_show(slug="empty")
    result = tasks.generate_briefing(show.pk)
    assert result["status"] == "skipped"
    assert not Episode.objects.filter(show=show).exists()
