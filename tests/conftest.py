"""Shared pytest fixtures for the Django test suite.

Ensures the project root is importable (for the framework-agnostic root modules
like tts/summarizer/audio) and provides helpers for writing temp config files.
No fixture here touches the network, Redis, S3, OpenRouter, or ElevenLabs.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# A valid, secure (>=16 char, non-default) token for tests.
TEST_TOKEN = "test-secret-token-0123456789"

VALID_CONFIG_YAML = f"""\
rss:
  secure_token: "{TEST_TOKEN}"
  title: "Test Podcast"
  description: "A test feed"
  link: "http://testserver"
  language: "en-us"
  author: "Tester"
  private_audio_urls: true

storage:
  backend: "local"
  local_dir: "./media"
  public_base_url: ""
"""


@pytest.fixture
def write_config(tmp_path):
    """Return a function that writes YAML to a temp file and returns its path."""

    def _write(yaml_text: str, name: str = "config.yaml") -> str:
        p = tmp_path / name
        p.write_text(yaml_text)
        return str(p)

    return _write


@pytest.fixture
def master_token(settings):
    """Set the configured master token and return it."""
    settings.HARK_CONFIG.rss.secure_token = TEST_TOKEN
    return TEST_TOKEN


@pytest.fixture
def default_show(db):
    """The 'default' show (created by the data migration; ensured here too)."""
    from feed.models import Show

    show, _ = Show.objects.get_or_create(
        slug="default", defaults={"title": "Default Show"}
    )
    return show


@pytest.fixture
def make_show(db):
    """Factory: create a Show with a known token."""
    from feed.models import Show

    created = []

    def _make(slug="my-show", title="My Show", token="show-token-0123456789abc"):
        show = Show.objects.create(slug=slug, title=title, secure_token=token)
        created.append(show)
        return show

    return _make
