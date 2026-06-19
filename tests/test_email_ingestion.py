"""Tests for IMAP email ingestion (poll_email_source) with imaplib mocked."""

from __future__ import annotations

from email.message import EmailMessage

import pytest

import feed.tasks as tasks
from feed.models import Source, SourceItem

pytestmark = pytest.mark.django_db


def _make_message(subject, body, message_id, html=False):
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = "sender@example.com"
    msg["Message-ID"] = message_id
    msg["Date"] = "Mon, 01 Jun 2026 12:00:00 +0000"
    if html:
        # HTML-only message (no text/plain part) so the HTML extractor path runs.
        msg.set_content(f"<html><body><p>{body}</p></body></html>", subtype="html")
    else:
        msg.set_content(body)
    return msg.as_bytes()


class FakeIMAP:
    """Stand-in for imaplib.IMAP4_SSL backed by an in-memory mailbox.

    messages: dict of num(bytes) -> raw RFC822 bytes. Tracks SEEN flags so tests
    can assert messages were marked read.
    """

    def __init__(self, messages):
        self._messages = messages
        self.seen = set()
        self.logged_in = False
        self.selected_folder = None

    def login(self, user, password):
        self.logged_in = True
        return ("OK", [b"ok"])

    def select(self, folder):
        self.selected_folder = folder
        return ("OK", [b"1"])

    def search(self, charset, *criteria):
        # Return all not-yet-seen message numbers as UNSEEN.
        unseen = b" ".join(n for n in self._messages if n not in self.seen)
        return ("OK", [unseen])

    def fetch(self, num, parts):
        return ("OK", [(b"%s (RFC822)" % num, self._messages[num])])

    def store(self, num, flags, value):
        if "\\Seen" in value:
            self.seen.add(num)
        return ("OK", [b"ok"])

    def logout(self):
        return ("BYE", [b"bye"])


@pytest.fixture
def email_source(make_show):
    show = make_show(slug="mail")
    return Source.objects.create(show=show, source_type="email", name="Inbox")


@pytest.fixture
def configure_imap(settings):
    cfg = settings.HARK_CONFIG.email
    cfg.imap_host = "imap.example.com"
    cfg.imap_user = "user@example.com"
    cfg.imap_pass = "secret"
    cfg.imap_folder = "INBOX"
    return cfg


def _install_fake_imap(monkeypatch, fake):
    monkeypatch.setattr("imaplib.IMAP4_SSL", lambda host, port: fake)


def test_skips_non_email_source(make_show, configure_imap):
    show = make_show(slug="rss")
    src = Source.objects.create(show=show, source_type="rss", name="R", url="http://x")
    result = tasks.poll_email_source(src.pk)
    assert result["status"] == "skipped"


def test_skips_when_imap_not_configured(email_source, settings):
    settings.HARK_CONFIG.email.imap_host = ""  # not configured
    result = tasks.poll_email_source(email_source.pk)
    assert result["status"] == "skipped"
    assert "imap" in result["reason"]


def test_ingests_unseen_messages(email_source, configure_imap, monkeypatch):
    messages = {
        b"1": _make_message("First mail", "Body one.", "<id-1@example.com>"),
        b"2": _make_message("Second mail", "Body two.", "<id-2@example.com>"),
    }
    fake = FakeIMAP(messages)
    _install_fake_imap(monkeypatch, fake)

    result = tasks.poll_email_source(email_source.pk)

    assert result["status"] == "ok"
    assert result["created"] == 2
    items = SourceItem.objects.filter(source=email_source).order_by("title")
    assert [i.title for i in items] == ["First mail", "Second mail"]
    assert "Body one." in items[0].content_text
    # Both messages were marked SEEN on the server.
    assert fake.seen == {b"1", b"2"}


def test_extracts_html_body(email_source, configure_imap, monkeypatch):
    messages = {b"1": _make_message("HTML mail", "Hello from HTML", "<h1@example.com>", html=True)}
    _install_fake_imap(monkeypatch, FakeIMAP(messages))

    tasks.poll_email_source(email_source.pk)
    item = SourceItem.objects.get(source=email_source)
    # EmailMessage with set_content + add_alternative yields a plain part first;
    # either way the readable text is present and tags are stripped.
    assert "Hello from HTML" in item.content_text
    assert "<p>" not in item.content_text


def test_dedupes_by_message_id(email_source, configure_imap, monkeypatch):
    messages = {b"1": _make_message("Dupe", "Body.", "<dupe@example.com>")}
    _install_fake_imap(monkeypatch, FakeIMAP(messages))
    tasks.poll_email_source(email_source.pk)

    # Second poll: same Message-ID arrives again as a different message number.
    messages2 = {b"5": _make_message("Dupe", "Body.", "<dupe@example.com>")}
    fake2 = FakeIMAP(messages2)
    _install_fake_imap(monkeypatch, fake2)
    result = tasks.poll_email_source(email_source.pk)

    assert result["created"] == 0
    assert result["skipped"] == 1
    assert SourceItem.objects.filter(source=email_source).count() == 1
    # The duplicate is still marked seen so it stops being fetched.
    assert fake2.seen == {b"5"}


def test_imap_error_fails_gracefully(email_source, configure_imap, monkeypatch):
    import imaplib

    class _BoomIMAP(FakeIMAP):
        def login(self, user, password):
            raise imaplib.IMAP4.error("auth failed")

    _install_fake_imap(monkeypatch, _BoomIMAP({}))
    result = tasks.poll_email_source(email_source.pk)
    assert result["status"] == "failed"
    assert "auth failed" in result["error"]
