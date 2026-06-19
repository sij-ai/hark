"""Tests for the Django admin actions that enqueue RQ jobs."""

from __future__ import annotations

import pytest

import feed.admin as feed_admin
from feed.admin import ShowAdmin, SourceAdmin
from feed.models import Episode, Show, Source, SourceItem

pytestmark = pytest.mark.django_db


@pytest.fixture
def capture_enqueue(monkeypatch):
    calls = []

    class _FakeQueue:
        def enqueue(self, func, *args, **kwargs):
            calls.append({"func": func.__name__, "args": args, "kwargs": kwargs})

    monkeypatch.setattr(feed_admin.django_rq, "get_queue", lambda name: _FakeQueue())
    return calls


class _FakeRequest:
    """Minimal request stand-in that records messages added by the action."""

    def __init__(self):
        self.messages = []


@pytest.fixture
def record_messages(monkeypatch):
    """Capture message_user calls so we can assert a success message was shown."""
    shown = []

    def _fake_message_user(self, request, message, *args, **kwargs):
        shown.append({"message": message, "level": kwargs.get("level")})

    monkeypatch.setattr(SourceAdmin, "message_user", _fake_message_user)
    monkeypatch.setattr(ShowAdmin, "message_user", _fake_message_user)
    return shown


def test_fetch_action_enqueues_rss_source(capture_enqueue, record_messages, make_show):
    show = make_show(slug="tech")
    src = Source.objects.create(show=show, source_type="rss", name="R", url="http://x/rss")

    admin = SourceAdmin(Source, None)
    admin.fetch_selected_sources(_FakeRequest(), Source.objects.filter(pk=src.pk))

    assert capture_enqueue[0]["func"] == "fetch_source"
    assert capture_enqueue[0]["args"] == (src.pk,)
    assert record_messages and "1 source" in record_messages[-1]["message"]


def test_fetch_action_routes_email_source_to_poll(capture_enqueue, record_messages, make_show):
    show = make_show(slug="mail")
    src = Source.objects.create(show=show, source_type="email", name="Inbox")

    admin = SourceAdmin(Source, None)
    admin.fetch_selected_sources(_FakeRequest(), Source.objects.filter(pk=src.pk))

    assert capture_enqueue[0]["func"] == "poll_email_source"
    assert capture_enqueue[0]["args"] == (src.pk,)


def test_fetch_action_handles_multiple(capture_enqueue, record_messages, make_show):
    show = make_show(slug="tech")
    Source.objects.create(show=show, source_type="rss", name="A", url="http://x/a")
    Source.objects.create(show=show, source_type="email", name="B")

    admin = SourceAdmin(Source, None)
    admin.fetch_selected_sources(_FakeRequest(), Source.objects.all())

    funcs = sorted(c["func"] for c in capture_enqueue)
    assert funcs == ["fetch_source", "poll_email_source"]
    assert "2 source" in record_messages[-1]["message"]


def test_generate_briefings_action(capture_enqueue, record_messages, make_show):
    show = make_show(slug="tech")

    admin = ShowAdmin(Show, None)
    admin.generate_briefings(_FakeRequest(), Show.objects.filter(pk=show.pk))

    assert capture_enqueue[0]["func"] == "generate_briefing"
    assert capture_enqueue[0]["args"] == (show.pk,)
    assert "1 show" in record_messages[-1]["message"]
