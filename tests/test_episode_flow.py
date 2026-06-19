"""End-to-end episode creation + worker processing with external calls mocked."""

from __future__ import annotations

import pytest

import feed.tasks as tasks
from feed.models import Episode

pytestmark = pytest.mark.django_db


@pytest.fixture
def _fake_queue(monkeypatch):
    """Replace the RQ queue so enqueue is captured, not sent to Redis."""
    enqueued = {}

    class _FakeQueue:
        def enqueue(self, func, *args, **kwargs):
            enqueued["args"] = args
            enqueued["job_id"] = kwargs.get("job_id")

    import feed.views as views

    monkeypatch.setattr(views.django_rq, "get_queue", lambda name: _FakeQueue())
    return enqueued


def test_create_episode_defaults_to_default_show(
    client, master_token, default_show, _fake_queue
):
    resp = client.post(
        f"/episodes?token={master_token}",
        data={"title": "Hello", "source_text": "Some narration text."},
    )
    assert resp.status_code == 201
    data = resp.json()
    assert data["title"] == "Hello"
    assert data["status"] == "queued"
    assert data["show_id"] == default_show.pk
    assert _fake_queue["args"] == (data["id"],)
    assert _fake_queue["job_id"] == f"episode-{data['id']}"


def test_create_episode_with_explicit_show_id(
    client, master_token, default_show, make_show, _fake_queue
):
    show = make_show(slug="tech", title="Tech")
    resp = client.post(
        f"/episodes?token={master_token}",
        data={"source_text": "x", "show_id": str(show.pk)},
    )
    assert resp.status_code == 201
    assert resp.json()["show_id"] == show.pk


def test_create_episode_unknown_show_id_is_400(
    client, master_token, default_show, _fake_queue
):
    resp = client.post(
        f"/episodes?token={master_token}",
        data={"source_text": "x", "show_id": "99999"},
    )
    assert resp.status_code == 400


def test_create_episode_requires_a_source(client, master_token, default_show):
    resp = client.post(f"/episodes?token={master_token}", data={"title": "Empty"})
    assert resp.status_code == 400


def test_process_episode_runs_pipeline(settings, tmp_path, monkeypatch, default_show):
    """process_episode should move queued -> ready, mocking all external I/O."""
    media = tmp_path / "media"
    settings.HARK_CONFIG.storage.backend = "local"
    settings.HARK_CONFIG.storage.local_dir = str(media)
    settings.HARK_CONFIG.storage.public_base_url = ""

    ep = Episode.objects.create(
        show=default_show,
        title="Pipe", status="queued", summarize=False, source_text="Narrate this."
    )

    async def _fake_tts(text, **kwargs):
        return [b"AUDIOCHUNK"]

    # Patch the symbols where process_episode imports them (function-local imports).
    monkeypatch.setattr("tts.generate_tts_chunked", _fake_tts)
    monkeypatch.setattr("audio.combine_mp3_chunks", lambda parts: (b"".join(parts), 7, 10))

    result = tasks.process_episode(ep.pk)

    ep.refresh_from_db()
    assert result["status"] == "ready"
    assert ep.status == "ready"
    assert ep.duration_seconds == 7
    assert ep.object_key
    # File was written to local storage.
    assert (media / ep.object_key).is_file()


def test_process_episode_marks_failed_on_error(settings, tmp_path, monkeypatch, default_show):
    settings.HARK_CONFIG.storage.backend = "local"
    settings.HARK_CONFIG.storage.local_dir = str(tmp_path / "media")

    ep = Episode.objects.create(
        show=default_show, title="Boom", status="queued", source_text="x"
    )

    async def _boom(text, **kwargs):
        raise RuntimeError("tts down")

    monkeypatch.setattr("tts.generate_tts_chunked", _boom)

    result = tasks.process_episode(ep.pk)
    ep.refresh_from_db()
    assert result["status"] == "failed"
    assert ep.status == "failed"
    assert "tts down" in ep.error_message
