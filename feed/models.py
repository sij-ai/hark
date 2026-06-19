"""Domain models for Hark.

A ``Show`` is a single podcast feed with its own access token. ``Source`` and
``SourceItem`` describe where a show's content comes from (RSS/email/web) — they
are data-modeling only in this batch; nothing ingests them yet. ``Episode`` is
the generated, narrated audio unit and now belongs to exactly one Show.
"""

from __future__ import annotations

import secrets

from django.db import models


def generate_show_token() -> str:
    """Return a secure random 32-char token for a Show."""
    # token_urlsafe(24) yields 32 URL-safe characters.
    return secrets.token_urlsafe(24)


class Show(models.Model):
    title = models.CharField(max_length=500)
    slug = models.SlugField(unique=True)
    description = models.TextField(blank=True, default="")
    secure_token = models.CharField(max_length=64, default=generate_show_token)
    # Optional address that receives an SMTP receipt when a briefing is generated.
    notification_email = models.CharField(max_length=254, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["title"]

    def __str__(self) -> str:
        return f"{self.title} ({self.slug})"


class Source(models.Model):
    SOURCE_TYPE_CHOICES = [
        ("rss", "RSS"),
        ("email", "Email"),
        ("web", "Web"),
    ]

    show = models.ForeignKey(Show, on_delete=models.CASCADE, related_name="sources")
    source_type = models.CharField(max_length=10, choices=SOURCE_TYPE_CHOICES)
    name = models.CharField(max_length=500)
    url = models.CharField(max_length=2000, blank=True, default="")
    enabled = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["name"]

    def __str__(self) -> str:
        return f"{self.name} [{self.source_type}]"


class SourceItem(models.Model):
    show = models.ForeignKey(Show, on_delete=models.CASCADE, related_name="source_items")
    source = models.ForeignKey(Source, on_delete=models.CASCADE, related_name="items")
    title = models.CharField(max_length=500)
    url = models.CharField(max_length=2000, blank=True, default="")
    content_text = models.TextField(blank=True, default="")
    # Hash of the item's content/url, used to dedupe ingested items.
    content_hash = models.CharField(max_length=64, db_index=True)
    # Set once the item has been folded into a briefing Episode, so it is not
    # included again. Simple, SQLite/Postgres-friendly alternative to a join table.
    is_briefed = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return self.title


class Episode(models.Model):
    STATUS_CHOICES = [
        ("queued", "Queued"),
        ("processing", "Processing"),
        ("ready", "Ready"),
        ("failed", "Failed"),
    ]

    show = models.ForeignKey(
        Show, on_delete=models.CASCADE, related_name="episodes"
    )
    title = models.CharField(max_length=500, default="Untitled")
    source_url = models.CharField(max_length=2000, null=True, blank=True)
    source_text = models.TextField(null=True, blank=True)
    summary = models.TextField(null=True, blank=True)
    summarize = models.BooleanField(default=False)
    audio_url = models.CharField(max_length=2000, null=True, blank=True)
    object_key = models.CharField(max_length=2000, null=True, blank=True)
    duration_seconds = models.IntegerField(null=True, blank=True)
    file_size_bytes = models.IntegerField(null=True, blank=True)
    status = models.CharField(
        max_length=20, choices=STATUS_CHOICES, default="queued", db_index=True
    )
    error_message = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Episode {self.pk}: {self.title} ({self.status})"

    def to_dict(self) -> dict:
        return {
            "id": self.pk,
            "show_id": self.show_id,
            "title": self.title,
            "source_url": self.source_url,
            "summary": self.summary,
            "summarize": self.summarize,
            "audio_url": self.audio_url,
            "object_key": self.object_key,
            "duration_seconds": self.duration_seconds,
            "file_size_bytes": self.file_size_bytes,
            "status": self.status,
            "error_message": self.error_message,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }
