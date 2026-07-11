"""HTTP views: episode CRUD, RSS feeds, and token-protected audio streaming.

Token tiers:
  * Master Token (config.yaml) — works everywhere.
  * Show.secure_token — works for that show's feed and its episodes' audio.

/episodes and /rss are Master-only (legacy compatibility). /feeds/<slug>.xml and
/audio/<id>.mp3 accept the Master Token OR the relevant Show's token.
"""

from __future__ import annotations

from django.conf import settings
from django.http import (
    FileResponse,
    HttpResponse,
    HttpResponseRedirect,
    JsonResponse,
)
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_http_methods

import django_rq

from rss_feed import build_rss

from .auth import is_authenticated, is_authenticated_for_show
from .models import Episode, Show, Source
from .tasks import fetch_source, generate_briefing, process_episode

DEFAULT_SHOW_SLUG = "default"


@require_http_methods(["GET"])
def health(request):
    """Unauthenticated health check."""
    return JsonResponse({"status": "ok"})


def _denied():
    return JsonResponse({"detail": "Invalid or missing token"}, status=403)


def _require_master(request):
    """Return None if the Master Token is present, else a 403 JsonResponse."""
    if not is_authenticated(request):
        return _denied()
    return None


def _get_default_show() -> Show | None:
    return Show.objects.filter(slug=DEFAULT_SHOW_SLUG).first()


def _render_show_feed(show: Show) -> HttpResponse:
    """Build the RSS document for a single show and wrap it in a response."""
    cfg = settings.HARK_CONFIG
    episodes_qs = (
        Episode.objects.filter(show=show, status="ready").order_by("-created_at")
    )
    xml = build_rss(
        list(episodes_qs),
        cfg.rss,
        title=show.title,
        description=show.description or cfg.rss.description,
        enclosure_token=show.secure_token,
    )
    return HttpResponse(xml, content_type="application/rss+xml")


@csrf_exempt
@require_http_methods(["GET", "POST"])
def episodes(request):
    """GET: list episodes (optional ?status= filter). POST: create + enqueue.

    Master-token only. POST accepts an optional ``show_id``; without it the
    episode is assigned to the default show.
    """
    denied = _require_master(request)
    if denied:
        return denied

    if request.method == "GET":
        qs = Episode.objects.all()
        status = request.GET.get("status")
        if status:
            qs = qs.filter(status=status)
        return JsonResponse([ep.to_dict() for ep in qs], safe=False)

    # POST — multipart/form-data with one of source_url, source_text, or file.
    title = request.POST.get("title") or "Untitled"
    source_url = request.POST.get("source_url") or None
    source_text = request.POST.get("source_text") or None
    summarize = request.POST.get("summarize", "false").lower() in ("1", "true", "yes", "on")

    # Resolve the target show: explicit show_id, else the default show.
    show_id = request.POST.get("show_id")
    if show_id:
        show = Show.objects.filter(pk=show_id).first()
        if show is None:
            return JsonResponse({"detail": f"Show {show_id} not found"}, status=400)
    else:
        show = _get_default_show()
        if show is None:
            return JsonResponse(
                {"detail": "Default show is missing; run migrations"}, status=500
            )

    pdf_text = None
    upload = request.FILES.get("file")
    if upload is not None:
        data = upload.read()
        if not data:
            return JsonResponse({"detail": "Uploaded file is empty"}, status=400)
        from extractor import extract_pdf_text

        pdf_text = extract_pdf_text(data)
        if not pdf_text.strip():
            return JsonResponse(
                {"detail": "Could not extract any text from the PDF"}, status=400
            )

    resolved_text = source_text or pdf_text
    if not source_url and not resolved_text:
        return JsonResponse(
            {"detail": "Provide one of: source_url, source_text, or a PDF file"},
            status=400,
        )

    episode = Episode.objects.create(
        show=show,
        title=title,
        source_url=source_url,
        source_text=resolved_text,
        summarize=summarize,
        status="queued",
    )

    queue = django_rq.get_queue("default")
    queue.enqueue(process_episode, episode.pk, job_id=f"episode-{episode.pk}")

    return JsonResponse(episode.to_dict(), status=201)


@require_http_methods(["GET"])
def episode_detail(request, episode_id: int):
    denied = _require_master(request)
    if denied:
        return denied
    episode = Episode.objects.filter(pk=episode_id).first()
    if episode is None:
        return JsonResponse({"detail": "Episode not found"}, status=404)
    return JsonResponse(episode.to_dict())


@csrf_exempt
@require_http_methods(["POST"])
def source_fetch(request, source_id: int):
    """Enqueue RSS ingestion for a source. Master-token only."""
    denied = _require_master(request)
    if denied:
        return denied
    source = Source.objects.filter(pk=source_id).first()
    if source is None:
        return JsonResponse({"detail": "Source not found"}, status=404)

    queue = django_rq.get_queue("default")
    queue.enqueue(fetch_source, source.pk, job_id=f"fetch-source-{source.pk}")
    return JsonResponse(
        {"status": "enqueued", "source_id": source.pk}, status=202
    )


@csrf_exempt
@require_http_methods(["POST"])
def show_briefing(request, show_id: int):
    """Enqueue briefing generation for a show. Master-token only."""
    denied = _require_master(request)
    if denied:
        return denied
    show = Show.objects.filter(pk=show_id).first()
    if show is None:
        return JsonResponse({"detail": "Show not found"}, status=404)

    # No deterministic job_id: each request should be able to enqueue a fresh
    # briefing run (unlike fetch, which is naturally idempotent via dedupe).
    queue = django_rq.get_queue("default")
    queue.enqueue(generate_briefing, show.pk)
    return JsonResponse({"status": "enqueued", "show_id": show.pk}, status=202)


@require_http_methods(["GET"])
def rss(request):
    """Legacy feed: the default show's RSS, authenticated by the Master Token."""
    denied = _require_master(request)
    if denied:
        return denied
    show = _get_default_show()
    if show is None:
        return JsonResponse({"detail": "Default show not found"}, status=404)
    return _render_show_feed(show)


@require_http_methods(["GET"])
def feed_rss(request, slug: str):
    """A specific show's RSS feed.

    Auth: the show's own ``secure_token`` OR the Master Token. The show is
    looked up before auth so the token can be checked against it; a missing
    show returns 404 only after auth to avoid leaking which slugs exist.
    """
    show = Show.objects.filter(slug=slug).first()
    if show is None or not is_authenticated_for_show(request, show):
        # Use a generic 403 for both wrong-token and unknown-slug so the
        # endpoint doesn't reveal which shows exist to an unauthenticated caller.
        return _denied()
    return _render_show_feed(show)


@require_http_methods(["GET", "HEAD"])
def episode_audio(request, episode_id: int):
    """Stream a ready episode's MP3.

    Auth: the episode's ``Show.secure_token`` OR the Master Token.

    Local storage: stream the file from disk with byte-range support (required
    by Apple Podcasts and other podcatchers for streaming/seeking). S3/Storj:
    redirect to the stored public URL.
    """
    cfg = settings.HARK_CONFIG
    episode = Episode.objects.filter(pk=episode_id).select_related("show").first()

    # Authenticate against the episode's show (or master). If the episode is
    # missing we can't know its show, so fall back to master-only auth and
    # return the auth result first to avoid leaking existence.
    if episode is None:
        if not is_authenticated(request):
            return _denied()
        return JsonResponse({"detail": "Episode not found"}, status=404)

    if not is_authenticated_for_show(request, episode.show):
        return _denied()

    if episode.status != "ready":
        return JsonResponse({"detail": "Episode audio not ready"}, status=404)
    if not episode.object_key:
        return JsonResponse({"detail": "Episode has no stored audio"}, status=404)

    if cfg.storage.backend == "local":
        from storage import local_audio_path
        from ranged_response import RangedFileResponse

        try:
            path = local_audio_path(episode.object_key, cfg.storage)
        except (FileNotFoundError, ValueError):
            return JsonResponse({"detail": "Audio file not found"}, status=404)
        return RangedFileResponse(
            request, open(path, "rb"), content_type="audio/mpeg", filename=f"{episode.pk}.mp3"
        )

    # S3/Storj fallback for this batch.
    if not episode.audio_url:
        return JsonResponse({"detail": "Audio file not found"}, status=404)
    return HttpResponseRedirect(episode.audio_url)
