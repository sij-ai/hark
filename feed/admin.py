"""Django admin registration for shows, sources, items, and episodes.

Admin actions enqueue the django-rq jobs so the whole ingestion → briefing loop
can be driven from the admin UI without manual POST/curl calls.
"""

from __future__ import annotations

from django.contrib import admin, messages

import django_rq

from .models import Episode, Show, Source, SourceItem
from .tasks import fetch_source, generate_briefing, poll_email_source


class SourceInline(admin.TabularInline):
    model = Source
    extra = 0
    fields = ("name", "source_type", "url", "enabled")
    show_change_link = True


@admin.register(Show)
class ShowAdmin(admin.ModelAdmin):
    list_display = ("id", "title", "slug", "notification_email", "created_at")
    prepopulated_fields = {"slug": ("title",)}
    search_fields = ("title", "slug")
    readonly_fields = ("created_at", "updated_at")
    inlines = [SourceInline]
    actions = ["generate_briefings"]

    @admin.action(description="Generate briefings for selected shows")
    def generate_briefings(self, request, queryset):
        queue = django_rq.get_queue("default")
        count = 0
        for show in queryset:
            queue.enqueue(generate_briefing, show.pk)
            count += 1
        self.message_user(
            request,
            f"Enqueued briefing generation for {count} show(s).",
            level=messages.SUCCESS,
        )


@admin.register(Source)
class SourceAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "show", "source_type", "enabled", "created_at")
    list_filter = ("source_type", "enabled", "show")
    search_fields = ("name", "url")
    readonly_fields = ("created_at", "updated_at")
    actions = ["fetch_selected_sources"]

    @admin.action(description="Fetch selected sources")
    def fetch_selected_sources(self, request, queryset):
        """Enqueue the right ingestion job per source type.

        RSS sources go to ``fetch_source``; email sources go to
        ``poll_email_source`` so an email Source can also be triggered here.
        """
        queue = django_rq.get_queue("default")
        count = 0
        for source in queryset:
            if source.source_type == "email":
                queue.enqueue(
                    poll_email_source, source.pk, job_id=f"poll-email-{source.pk}"
                )
            else:
                queue.enqueue(
                    fetch_source, source.pk, job_id=f"fetch-source-{source.pk}"
                )
            count += 1
        self.message_user(
            request,
            f"Enqueued fetch for {count} source(s).",
            level=messages.SUCCESS,
        )


@admin.register(SourceItem)
class SourceItemAdmin(admin.ModelAdmin):
    list_display = ("id", "title", "show", "source", "is_briefed", "created_at")
    list_filter = ("is_briefed", "show", "source")
    search_fields = ("title", "url", "content_hash")
    readonly_fields = ("created_at",)


@admin.register(Episode)
class EpisodeAdmin(admin.ModelAdmin):
    list_display = ("id", "title", "show", "status", "summarize", "duration_seconds", "created_at")
    list_filter = ("show", "status", "summarize")
    search_fields = ("title", "source_url")
    readonly_fields = ("created_at", "updated_at")
