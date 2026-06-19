"""Tests for config loading, validation, and token hardening."""

from __future__ import annotations

import pytest

from config import MIN_TOKEN_LENGTH, load_config
from conftest import VALID_CONFIG_YAML


def test_loads_valid_config(write_config):
    cfg = load_config(write_config(VALID_CONFIG_YAML))
    assert cfg.storage.backend == "local"
    assert cfg.rss.private_audio_urls is True


def test_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        load_config(str(tmp_path / "nope.yaml"))


@pytest.mark.parametrize(
    "token",
    ["", "changeme", "change-me-to-a-long-random-string", "short", "0123456789abcde"],
)
def test_insecure_tokens_rejected(write_config, token):
    yaml_text = VALID_CONFIG_YAML.replace(
        'secure_token: "test-secret-token-0123456789"', f'secure_token: "{token}"'
    )
    with pytest.raises(ValueError, match="secure_token"):
        load_config(write_config(yaml_text))


def test_token_at_min_length_accepted(write_config):
    token = "x" * MIN_TOKEN_LENGTH
    yaml_text = VALID_CONFIG_YAML.replace(
        'secure_token: "test-secret-token-0123456789"', f'secure_token: "{token}"'
    )
    cfg = load_config(write_config(yaml_text))
    assert cfg.rss.secure_token == token


def test_private_audio_urls_defaults_true(write_config):
    yaml_text = VALID_CONFIG_YAML.replace("  private_audio_urls: true\n", "")
    cfg = load_config(write_config(yaml_text))
    assert cfg.rss.private_audio_urls is True


def test_private_audio_urls_can_be_disabled_with_public_base_url(write_config):
    yaml_text = VALID_CONFIG_YAML.replace(
        "  private_audio_urls: true", "  private_audio_urls: false"
    ).replace('public_base_url: ""', 'public_base_url: "http://testserver/media"')
    cfg = load_config(write_config(yaml_text))
    assert cfg.rss.private_audio_urls is False


def test_invalid_backend_rejected(write_config):
    yaml_text = VALID_CONFIG_YAML.replace('backend: "local"', 'backend: "ftp"')
    with pytest.raises(ValueError, match="backend"):
        load_config(write_config(yaml_text))


def test_local_private_does_not_require_public_base_url(write_config):
    # backend=local + private_audio_urls=true + empty public_base_url is OK now.
    cfg = load_config(write_config(VALID_CONFIG_YAML))
    assert cfg.storage.public_base_url == ""


def test_local_public_requires_public_base_url(write_config):
    yaml_text = VALID_CONFIG_YAML.replace(
        "  private_audio_urls: true", "  private_audio_urls: false"
    )
    with pytest.raises(ValueError, match="public_base_url"):
        load_config(write_config(yaml_text))


def test_s3_backend_requires_credentials(write_config):
    yaml_text = """\
rss:
  secure_token: "test-secret-token-0123456789"
storage:
  backend: "s3"
storj:
  endpoint_url: ""
  access_key: ""
  secret_key: ""
"""
    with pytest.raises(ValueError, match="unset"):
        load_config(write_config(yaml_text))
