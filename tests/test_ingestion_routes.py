"""Tests for the fetch + briefing POST routes and their RSS visibility."""

from __future__ import annotations

import pytest

import feed.views as views
from feed.models import Episode, Source

pytestmark = pytest.mark.django_db


@pytest.fixture
def capture_enqueue(monkeypatch):
    calls = []

    class _FakeQueue:
        def enqueue(self, func, *args, **kwargs):
            calls.append({"func": func.__name__, "args": args, "kwargs": kwargs})

    monkeypatch.setattr(views.django_rq, "get_queue", lambda name: _FakeQueue())
    return calls


@pytest.fixture
def rss_source(make_show):
    show = make_show(slug="tech")
    return Source.objects.create(
        show=show, source_type="rss", name="Tech", url="https://f.example/rss"
    )


# --- /sources/<id>/fetch -----------------------------------------------------

def test_fetch_requires_master_token(client, rss_source):
    assert client.post(f"/sources/{rss_source.pk}/fetch").status_code == 403


def test_fetch_enqueues_job(client, master_token, rss_source, capture_enqueue):
    resp = client.post(f"/sources/{rss_source.pk}/fetch?token={master_token}")
    assert resp.status_code == 202
    assert resp.json()["source_id"] == rss_source.pk
    assert capture_enqueue[0]["func"] == "fetch_source"
    assert capture_enqueue[0]["args"] == (rss_source.pk,)


def test_fetch_unknown_source_404(client, master_token, capture_enqueue):
    resp = client.post(f"/sources/99999/fetch?token={master_token}")
    assert resp.status_code == 404
    assert capture_enqueue == []


# --- /shows/<id>/briefings ---------------------------------------------------

def test_briefing_requires_master_token(client, make_show):
    show = make_show(slug="tech")
    assert client.post(f"/shows/{show.pk}/briefings").status_code == 403


def test_briefing_enqueues_job(client, master_token, make_show, capture_enqueue):
    show = make_show(slug="tech")
    resp = client.post(f"/shows/{show.pk}/briefings?token={master_token}")
    assert resp.status_code == 202
    assert resp.json()["show_id"] == show.pk
    assert capture_enqueue[0]["func"] == "generate_briefing"
    assert capture_enqueue[0]["args"] == (show.pk,)


def test_briefing_show_token_rejected(client, master_token, make_show, capture_enqueue):
    """These management routes are master-only; a show token must not work."""
    show = make_show(slug="tech", token="show-token-0123456789ab")
    resp = client.post(f"/shows/{show.pk}/briefings?token={show.secure_token}")
    assert resp.status_code == 403
    assert capture_enqueue == []


# --- Briefing episode shows up in the show's RSS feed ------------------------

def test_briefing_episode_appears_in_feed_with_source_links(
    client, master_token, make_show, settings
):
    settings.HARK_CONFIG.rss.link = "http://testserver"
    show = make_show(slug="tech", token="show-token-0123456789ab")
    Episode.objects.create(
        show=show,
        title="Daily Briefing",
        summary="Sources in this briefing:\n\n- Item A — https://a.example/a",
        status="ready",
        object_key="episodes/1.mp3",
        file_size_bytes=10,
    )

    resp = client.get(f"/feeds/tech.xml?token={show.secure_token}")
    assert resp.status_code == 200
    body = resp.content.decode()
    assert "Daily Briefing" in body
    assert "https://a.example/a" in body  # source link in show notes
