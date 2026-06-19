"""Django admin registration for shows, sources, items, and episodes."""

from __future__ import annotations

from django.contrib import admin

from .models import Episode, Show, Source, SourceItem


class SourceInline(admin.TabularInline):
    model = Source
    extra = 0
    fields = ("name", "source_type", "url", "enabled")
    show_change_link = True


@admin.register(Show)
class ShowAdmin(admin.ModelAdmin):
    list_display = ("id", "title", "slug", "created_at")
    prepopulated_fields = {"slug": ("title",)}
    search_fields = ("title", "slug")
    readonly_fields = ("created_at", "updated_at")
    inlines = [SourceInline]


@admin.register(Source)
class SourceAdmin(admin.ModelAdmin):
    list_display = ("id", "name", "show", "source_type", "enabled", "created_at")
    list_filter = ("source_type", "enabled", "show")
    search_fields = ("name", "url")
    readonly_fields = ("created_at", "updated_at")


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
