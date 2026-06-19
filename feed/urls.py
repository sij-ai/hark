"""Feed app URL routes."""

from __future__ import annotations

from django.urls import path, re_path

from . import views

urlpatterns = [
    path("health", views.health, name="health"),
    path("rss", views.rss, name="rss"),
    path("episodes", views.episodes, name="episodes"),
    path("episodes/<int:episode_id>", views.episode_detail, name="episode-detail"),
    path("sources/<int:source_id>/fetch", views.source_fetch, name="source-fetch"),
    path("shows/<int:show_id>/briefings", views.show_briefing, name="show-briefing"),
    re_path(
        r"^feeds/(?P<slug>[-\w]+)\.xml$",
        views.feed_rss,
        name="feed-rss",
    ),
    re_path(
        r"^audio/(?P<episode_id>\d+)\.mp3$",
        views.episode_audio,
        name="episode-audio",
    ),
]
