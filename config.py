"""Configuration loader for Hark.

Reads config.yaml into a typed Config object. Imported by Django settings at
startup, so a validation failure here halts the whole app (web and worker).

Database credentials are NOT read from here — Postgres connection details come
from environment variables in hark_project/settings.py so they can differ per
deployment without editing config.yaml.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

# Tokens that must never be accepted — placeholders shipped in example configs.
_BANNED_TOKENS = {
    "",
    "changeme",
    "change-me-to-a-long-random-string",
}
MIN_TOKEN_LENGTH = 16


@dataclass
class RSSConfig:
    secure_token: str = "changeme"
    title: str = "My Private Podcast"
    description: str = "Your personal AI-generated podcast feed"
    link: str = "http://localhost:8000"
    language: str = "en-us"
    image_url: str = ""
    author: str = "Personal Podcast"
    # When true, enclosure URLs point at the app's token-protected /audio route
    # and the media directory is NOT served publicly. Default and recommended.
    private_audio_urls: bool = True


@dataclass
class StorjConfig:
    endpoint_url: str = ""
    access_key: str = ""
    secret_key: str = ""
    bucket: str = "podcast"
    region: str = "us-east-1"
    public_base_url: str = ""  # Override for public audio URLs (defaults to endpoint_url/bucket)


@dataclass
class StorageConfig:
    backend: str = "s3"  # "s3" or "local"
    local_dir: str = "./media"
    public_base_url: str = ""  # Absolute base for local audio URLs, e.g. http://host:8000/media


@dataclass
class RedisConfig:
    url: str = "redis://localhost:6379/0"


@dataclass
class OpenRouterConfig:
    api_key: str = ""
    model: str = "anthropic/claude-sonnet-4-20250514"
    base_url: str = "https://openrouter.ai/api/v1"
    max_tokens: int = 4096


@dataclass
class ElevenLabsConfig:
    api_key: str = ""
    voice_id: str = "21m00Tcm4TlvDq8ikWAM"
    model_id: str = "eleven_multilingual_v2"


@dataclass
class EmailConfig:
    """IMAP (ingestion) + SMTP (receipts) settings. All optional.

    ``imap_configured`` / ``smtp_configured`` report whether enough fields are
    present to attempt a connection, so jobs can skip gracefully when not set.
    """

    imap_host: str = ""
    imap_port: int = 993
    imap_user: str = ""
    imap_pass: str = ""
    imap_folder: str = "INBOX"
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_pass: str = ""
    from_address: str = ""

    @property
    def imap_configured(self) -> bool:
        return bool(self.imap_host and self.imap_user and self.imap_pass)

    @property
    def smtp_configured(self) -> bool:
        return bool(self.smtp_host and self.from_address)


@dataclass
class Config:
    rss: RSSConfig = field(default_factory=RSSConfig)
    storj: StorjConfig = field(default_factory=StorjConfig)
    storage: StorageConfig = field(default_factory=StorageConfig)
    redis: RedisConfig = field(default_factory=RedisConfig)
    openrouter: OpenRouterConfig = field(default_factory=OpenRouterConfig)
    elevenlabs: ElevenLabsConfig = field(default_factory=ElevenLabsConfig)
    email: EmailConfig = field(default_factory=EmailConfig)


def _validate(config: Config) -> None:
    """Validate a Config, raising ValueError on any unsafe/invalid setting."""
    token = config.rss.secure_token
    if token in _BANNED_TOKENS or len(token) < MIN_TOKEN_LENGTH:
        raise ValueError(
            "rss.secure_token is insecure: it must not be a default/placeholder "
            f"value and must be at least {MIN_TOKEN_LENGTH} characters. "
            "Generate one with: python -c \"import secrets; print(secrets.token_urlsafe(32))\""
        )

    if config.storage.backend not in ("s3", "local"):
        raise ValueError(
            f"storage.backend must be 's3' or 'local', got {config.storage.backend!r}"
        )

    if config.storage.backend == "s3":
        missing = [
            name
            for name, value in (
                ("storj.endpoint_url", config.storj.endpoint_url),
                ("storj.access_key", config.storj.access_key),
                ("storj.secret_key", config.storj.secret_key),
            )
            if not value
        ]
        if missing:
            raise ValueError(
                f"storage.backend is 's3' but these are unset: {', '.join(missing)}"
            )
    elif config.storage.backend == "local":
        # public_base_url is only needed when the media dir is served publicly,
        # i.e. when private audio routing is disabled.
        if not config.rss.private_audio_urls and not config.storage.public_base_url:
            raise ValueError(
                "storage.backend is 'local' with rss.private_audio_urls=false, "
                "but storage.public_base_url is unset"
            )


def load_config(path: str | Path = "config.yaml") -> Config:
    """Load and validate configuration from a YAML file.

    Raises:
        FileNotFoundError: If the config file is missing.
        ValueError: If required fields are empty, insecure, or invalid.
    """
    config_path = Path(path)
    if not config_path.exists():
        raise FileNotFoundError(f"Config file not found: {config_path}")

    with open(config_path, "r") as f:
        raw: dict[str, Any] = yaml.safe_load(f) or {}

    config = Config(
        rss=RSSConfig(
            secure_token=str(raw.get("rss", {}).get("secure_token", "changeme")),
            title=str(raw.get("rss", {}).get("title", "My Private Podcast")),
            description=str(raw.get("rss", {}).get("description", "")),
            link=str(raw.get("rss", {}).get("link", "http://localhost:8000")),
            language=str(raw.get("rss", {}).get("language", "en-us")),
            image_url=str(raw.get("rss", {}).get("image_url", "")),
            author=str(raw.get("rss", {}).get("author", "Personal Podcast")),
            private_audio_urls=bool(
                raw.get("rss", {}).get("private_audio_urls", True)
            ),
        ),
        storj=StorjConfig(
            endpoint_url=str(raw.get("storj", {}).get("endpoint_url", "")),
            access_key=str(raw.get("storj", {}).get("access_key", "")),
            secret_key=str(raw.get("storj", {}).get("secret_key", "")),
            bucket=str(raw.get("storj", {}).get("bucket", "podcast")),
            region=str(raw.get("storj", {}).get("region", "us-east-1")),
            public_base_url=str(raw.get("storj", {}).get("public_base_url", "")),
        ),
        storage=StorageConfig(
            backend=str(raw.get("storage", {}).get("backend", "s3")).lower(),
            local_dir=str(raw.get("storage", {}).get("local_dir", "./media")),
            public_base_url=str(raw.get("storage", {}).get("public_base_url", "")),
        ),
        redis=RedisConfig(
            url=str(raw.get("redis", {}).get("url", "redis://localhost:6379/0")),
        ),
        openrouter=OpenRouterConfig(
            api_key=str(raw.get("openrouter", {}).get("api_key", "")),
            model=str(raw.get("openrouter", {}).get("model", "anthropic/claude-sonnet-4-20250514")),
            base_url=str(raw.get("openrouter", {}).get("base_url", "https://openrouter.ai/api/v1")),
            max_tokens=int(raw.get("openrouter", {}).get("max_tokens", 4096)),
        ),
        elevenlabs=ElevenLabsConfig(
            api_key=str(raw.get("elevenlabs", {}).get("api_key", "")),
            voice_id=str(raw.get("elevenlabs", {}).get("voice_id", "21m00Tcm4TlvDq8ikWAM")),
            model_id=str(raw.get("elevenlabs", {}).get("model_id", "eleven_multilingual_v2")),
        ),
        email=EmailConfig(
            imap_host=str(raw.get("email", {}).get("imap_host", "")),
            imap_port=int(raw.get("email", {}).get("imap_port", 993)),
            imap_user=str(raw.get("email", {}).get("imap_user", "")),
            imap_pass=str(raw.get("email", {}).get("imap_pass", "")),
            imap_folder=str(raw.get("email", {}).get("imap_folder", "INBOX")),
            smtp_host=str(raw.get("email", {}).get("smtp_host", "")),
            smtp_port=int(raw.get("email", {}).get("smtp_port", 587)),
            smtp_user=str(raw.get("email", {}).get("smtp_user", "")),
            smtp_pass=str(raw.get("email", {}).get("smtp_pass", "")),
            from_address=str(raw.get("email", {}).get("from_address", "")),
        ),
    )

    _validate(config)
    return config
