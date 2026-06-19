"""Tests for the SMTP briefing receipt sent at the end of generate_briefing.

Uses Django's in-memory (locmem) email backend so mail.outbox can be inspected;
no real SMTP connection is made. LLM and TTS are mocked.
"""

from __future__ import annotations

import pytest
from django.core import mail

import feed.tasks as tasks
from feed.models import Episode, Source, SourceItem

pytestmark = pytest.mark.django_db


def _patch_llm_and_tts(monkeypatch, settings, tmp_path, script="Synthesized briefing script."):
    settings.HARK_CONFIG.storage.backend = "local"
    settings.HARK_CONFIG.storage.local_dir = str(tmp_path / "media")
    settings.HARK_CONFIG.storage.public_base_url = ""

    async def _fake_summarize(text, **kwargs):
        return script

    async def _fake_tts(text, **kwargs):
        return [b"AUDIO"]

    monkeypatch.setattr("summarizer.summarize_text", _fake_summarize)
    monkeypatch.setattr("tts.generate_tts_chunked", _fake_tts)
    monkeypatch.setattr("audio.combine_mp3_chunks", lambda parts: (b"".join(parts), 5, 5))


@pytest.fixture
def locmem_email(settings):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.DEFAULT_FROM_EMAIL = "hark@example.com"
    # Mark SMTP "configured" so the receipt code path runs.
    settings.HARK_CONFIG.email.smtp_host = "smtp.example.com"
    settings.HARK_CONFIG.email.from_address = "hark@example.com"
    mail.outbox = []
    return settings


@pytest.fixture
def show_with_source(make_show):
    show = make_show(slug="tech")
    src = Source.objects.create(show=show, source_type="rss", name="TechFeed", url="http://x/rss")
    SourceItem.objects.create(
        show=show, source=src, title="Story A", url="https://a.example/a",
        content_text="Body A", content_hash="ha",
    )
    return show


def test_receipt_sent_when_notification_email_set(
    show_with_source, locmem_email, monkeypatch, tmp_path, settings
):
    _patch_llm_and_tts(monkeypatch, settings, tmp_path)
    show_with_source.notification_email = "owner@example.com"
    show_with_source.save(update_fields=["notification_email"])

    result = tasks.generate_briefing(show_with_source.pk)

    assert result["status"] == "ready"
    assert result["receipt_sent"] is True
    assert len(mail.outbox) == 1
    msg = mail.outbox[0]
    assert msg.to == ["owner@example.com"]
    assert msg.subject == "Daily Briefing"  # the episode title
    # Body contains both the cited sources and the full transcript.
    assert "Story A" in msg.body
    assert "https://a.example/a" in msg.body
    assert "Synthesized briefing script." in msg.body


def test_no_receipt_when_notification_email_blank(
    show_with_source, locmem_email, monkeypatch, tmp_path, settings
):
    _patch_llm_and_tts(monkeypatch, settings, tmp_path)
    # notification_email left blank (default)
    result = tasks.generate_briefing(show_with_source.pk)
    assert result["receipt_sent"] is False
    assert len(mail.outbox) == 0


def test_no_receipt_when_smtp_not_configured(
    show_with_source, monkeypatch, tmp_path, settings
):
    settings.EMAIL_BACKEND = "django.core.mail.backends.locmem.EmailBackend"
    settings.HARK_CONFIG.email.smtp_host = ""  # not configured
    settings.HARK_CONFIG.email.from_address = ""
    mail.outbox = []
    _patch_llm_and_tts(monkeypatch, settings, tmp_path)
    show_with_source.notification_email = "owner@example.com"
    show_with_source.save(update_fields=["notification_email"])

    result = tasks.generate_briefing(show_with_source.pk)
    assert result["receipt_sent"] is False
    assert len(mail.outbox) == 0


def test_briefing_succeeds_even_if_email_raises(
    show_with_source, locmem_email, monkeypatch, tmp_path, settings
):
    _patch_llm_and_tts(monkeypatch, settings, tmp_path)
    show_with_source.notification_email = "owner@example.com"
    show_with_source.save(update_fields=["notification_email"])

    def _boom(*args, **kwargs):
        raise RuntimeError("smtp down")

    monkeypatch.setattr("django.core.mail.send_mail", _boom)

    result = tasks.generate_briefing(show_with_source.pk)
    # The briefing itself still succeeds; only the receipt failed.
    assert result["status"] == "ready"
    assert result["receipt_sent"] is False
    ep = Episode.objects.get(pk=result["episode_id"])
    assert ep.status == "ready"
