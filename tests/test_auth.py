"""Tests for token auth across the RSS, episodes, feeds, and audio views.

Uses pytest-django's client and DB. The HARK_CONFIG master token is overridden
per test via the ``master_token`` fixture. No external services are hit.
"""

from __future__ import annotations

import pytest

from conftest import TEST_TOKEN
from feed.models import Episode

pytestmark = pytest.mark.django_db


@pytest.fixture
def ready_episode(tmp_path, settings, default_show):
    """A ready episode (in the default show) backed by a real local MP3."""
    media = tmp_path / "media"
    (media / "episodes").mkdir(parents=True)
    (media / "episodes" / "1.mp3").write_bytes(b"ID3-fake-mp3-bytes")

    settings.HARK_CONFIG.storage.local_dir = str(media)
    settings.HARK_CONFIG.storage.backend = "local"
    settings.HARK_CONFIG.rss.secure_token = TEST_TOKEN

    return Episode.objects.create(
        show=default_show,
        title="Ready Ep",
        status="ready",
        object_key="episodes/1.mp3",
        audio_url="http://testserver/media/episodes/1.mp3",
    )


# --- Legacy /rss (master only) ----------------------------------------------

def test_rss_rejects_missing_token(client, default_show):
    assert client.get("/rss").status_code == 403


def test_rss_rejects_wrong_token(client, default_show):
    assert client.get("/rss?token=wrong").status_code == 403


def test_rss_accepts_query_token(client, master_token, default_show):
    resp = client.get(f"/rss?token={master_token}")
    assert resp.status_code == 200
    assert resp["Content-Type"].startswith("application/rss+xml")


def test_rss_accepts_bearer_header(client, master_token, default_show):
    resp = client.get("/rss", HTTP_AUTHORIZATION=f"Bearer {master_token}")
    assert resp.status_code == 200


def test_rss_show_token_does_not_work_on_legacy_route(client, master_token, default_show):
    """The legacy /rss is master-only; the show's own token must not open it."""
    default_show.secure_token = "not-the-master-tok-xyz"
    default_show.save(update_fields=["secure_token"])
    resp = client.get(f"/rss?token={default_show.secure_token}")
    assert resp.status_code == 403


# --- /episodes (master only) -------------------------------------------------

def test_episodes_list_requires_token(client):
    assert client.get("/episodes").status_code == 403


def test_health_is_open(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


# --- /feeds/<slug>.xml (show token OR master) --------------------------------

def test_feed_accepts_show_token(client, make_show):
    show = make_show(slug="tech", title="Tech News")
    resp = client.get(f"/feeds/tech.xml?token={show.secure_token}")
    assert resp.status_code == 200
    assert resp["Content-Type"].startswith("application/rss+xml")
    assert "Tech News" in resp.content.decode()


def test_feed_accepts_master_token(client, master_token, make_show):
    make_show(slug="tech", title="Tech News")
    resp = client.get(f"/feeds/tech.xml?token={master_token}")
    assert resp.status_code == 200


def test_feed_rejects_other_show_token(client, master_token, make_show):
    make_show(slug="tech", title="Tech News", token="tech-token-0123456789ab")
    other = make_show(slug="biz", title="Biz", token="biz-token-0123456789abc")
    resp = client.get(f"/feeds/tech.xml?token={other.secure_token}")
    assert resp.status_code == 403


def test_feed_unknown_slug_is_403(client, master_token):
    # Generic 403 (not 404) so slugs aren't enumerable by unauthenticated callers.
    assert client.get("/feeds/nope.xml?token=whatever").status_code == 403


# --- /audio/<id>.mp3 (episode's show token OR master) ------------------------

def test_audio_requires_token(client, ready_episode):
    assert client.get(f"/audio/{ready_episode.pk}.mp3").status_code == 403


def test_audio_streams_local_with_master_token(client, ready_episode):
    resp = client.get(f"/audio/{ready_episode.pk}.mp3?token={TEST_TOKEN}")
    assert resp.status_code == 200
    assert resp["Content-Type"] == "audio/mpeg"
    assert b"".join(resp.streaming_content) == b"ID3-fake-mp3-bytes"


def test_audio_streams_with_show_token(client, tmp_path, settings, make_show):
    media = tmp_path / "media"
    (media / "episodes").mkdir(parents=True)
    (media / "episodes" / "9.mp3").write_bytes(b"SHOW-AUDIO")
    settings.HARK_CONFIG.storage.local_dir = str(media)
    settings.HARK_CONFIG.storage.backend = "local"
    settings.HARK_CONFIG.rss.secure_token = TEST_TOKEN

    show = make_show(slug="tech", token="tech-token-0123456789ab")
    ep = Episode.objects.create(
        show=show, title="E", status="ready", object_key="episodes/9.mp3"
    )
    resp = client.get(f"/audio/{ep.pk}.mp3?token={show.secure_token}")
    assert resp.status_code == 200
    assert b"".join(resp.streaming_content) == b"SHOW-AUDIO"


def test_audio_rejects_other_show_token(client, ready_episode, make_show):
    other = make_show(slug="other", token="other-token-0123456789a")
    resp = client.get(f"/audio/{ready_episode.pk}.mp3?token={other.secure_token}")
    assert resp.status_code == 403


def test_audio_404_when_not_ready(client, master_token, default_show):
    ep = Episode.objects.create(
        show=default_show, title="Pending", status="queued", object_key="episodes/2.mp3"
    )
    resp = client.get(f"/audio/{ep.pk}.mp3?token={master_token}")
    assert resp.status_code == 404


def test_audio_404_for_missing_episode(client, master_token):
    resp = client.get(f"/audio/99999.mp3?token={master_token}")
    assert resp.status_code == 404
