"""Root URL configuration for hark_project.

The local media directory is served publicly ONLY when private audio routing is
disabled. When rss.private_audio_urls is true (the default), media is reachable
exclusively through the token-protected /audio/<id>.mp3 view.
"""

from __future__ import annotations

from django.conf import settings
from django.contrib import admin
from django.urls import include, path

urlpatterns = [
    path("admin/", admin.site.urls),
    path("django-rq/", include("django_rq.urls")),
    path("", include("feed.urls")),
]

_cfg = settings.HARK_CONFIG
if _cfg.storage.backend == "local" and not _cfg.rss.private_audio_urls:
    from django.views.static import serve

    media_root = settings.BASE_DIR / _cfg.storage.local_dir
    urlpatterns += [
        path(
            "media/<path:path>",
            serve,
            {"document_root": str(media_root)},
            name="media",
        ),
    ]
