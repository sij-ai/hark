"""Storj S3-compatible object storage uploads via boto3.

Handles uploading generated podcast audio files to Storj's S3-compatible gateway
and returns publicly accessible URLs.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import boto3
from botocore.config import Config as BotoConfig
from botocore.exceptions import ClientError

if TYPE_CHECKING:
    from config import StorageConfig, StorjConfig


def _build_s3_client(config: "StorjConfig"):
    """Create a boto3 S3 client configured for Storj."""
    return boto3.client(
        "s3",
        endpoint_url=config.endpoint_url,
        aws_access_key_id=config.access_key,
        aws_secret_access_key=config.secret_key,
        region_name=config.region,
        config=BotoConfig(
            signature_version="s3v4",
            retries={"max_attempts": 3, "mode": "standard"},
        ),
    )


def upload_file(
    file_path: str | Path,
    config: "StorjConfig",
    object_key: str | None = None,
    content_type: str = "audio/mpeg",
) -> str:
    """Upload a file to Storj and return its public URL.

    Args:
        file_path: Local path to the file to upload.
        config: Storj configuration from config.yaml.
        object_key: S3 object key (path within bucket). Defaults to the filename.
        content_type: MIME type of the file.

    Returns:
        The public URL of the uploaded file.

    Raises:
        FileNotFoundError: If the local file doesn't exist.
        ClientError: If the S3 upload fails.
    """
    path = Path(file_path)
    if not path.exists():
        raise FileNotFoundError(f"File not found: {file_path}")

    if object_key is None:
        object_key = path.name

    client = _build_s3_client(config)

    client.upload_file(
        Filename=str(path),
        Bucket=config.bucket,
        Key=object_key,
        ExtraArgs={"ContentType": content_type, "ACL": "public-read"},
    )

    return _build_public_url(config, object_key)


def upload_bytes(
    data: bytes,
    object_key: str,
    config: "StorjConfig",
    content_type: str = "audio/mpeg",
) -> str:
    """Upload raw bytes to Storj and return the public URL.

    Args:
        data: Raw file bytes to upload.
        object_key: S3 object key (path within bucket).
        config: Storj configuration.
        content_type: MIME type of the data.

    Returns:
        The public URL of the uploaded object.

    Raises:
        ClientError: If the S3 upload fails.
    """
    client = _build_s3_client(config)

    client.put_object(
        Bucket=config.bucket,
        Key=object_key,
        Body=data,
        ContentType=content_type,
        ACL="public-read",
    )

    return _build_public_url(config, object_key)


def _build_public_url(config: "StorjConfig", object_key: str) -> str:
    """Build the public URL for an object in Storj.

    Uses public_base_url if configured, otherwise constructs from endpoint + bucket.
    """
    if config.public_base_url:
        base = config.public_base_url.rstrip("/")
        return f"{base}/{object_key}"

    # Default: construct from endpoint_url + bucket
    endpoint = config.endpoint_url.rstrip("/")
    return f"{endpoint}/{config.bucket}/{object_key}"


def delete_file(object_key: str, config: "StorjConfig") -> bool:
    """Delete an object from Storj.

    Returns True if deleted, False if the object didn't exist.
    """
    client = _build_s3_client(config)
    try:
        client.delete_object(Bucket=config.bucket, Key=object_key)
        return True
    except ClientError:
        return False


def file_exists(object_key: str, config: "StorjConfig") -> bool:
    """Check whether an object exists in Storj."""
    client = _build_s3_client(config)
    try:
        client.head_object(Bucket=config.bucket, Key=object_key)
        return True
    except ClientError:
        return False


def save_local(data: bytes, object_key: str, config: "StorageConfig") -> str:
    """Write bytes to the local media directory and return a URL (may be empty).

    The file is written to ``<local_dir>/<object_key>``. When ``public_base_url``
    is set, a public URL is returned; otherwise (the common case under private
    audio routing, where the media dir is not served publicly) an empty string
    is returned — the /audio route serves the file by object_key instead.
    """
    dest = Path(config.local_dir) / object_key
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(data)
    if not config.public_base_url:
        return ""
    base = config.public_base_url.rstrip("/")
    return f"{base}/{object_key}"


def local_audio_path(object_key: str, config: "StorageConfig") -> Path:
    """Return the on-disk path for a locally-stored object.

    Only meaningful when ``backend == 'local'``. Guards against path traversal
    in ``object_key`` by ensuring the resolved path stays inside ``local_dir``.

    Raises:
        FileNotFoundError: If the resolved file does not exist.
        ValueError: If object_key escapes the media directory.
    """
    root = Path(config.local_dir).resolve()
    dest = (root / object_key).resolve()
    if root not in dest.parents and dest != root:
        raise ValueError(f"object_key escapes media directory: {object_key!r}")
    if not dest.is_file():
        raise FileNotFoundError(f"Audio file not found: {dest}")
    return dest


def save_audio(
    data: bytes,
    object_key: str,
    storage_config: "StorageConfig",
    storj_config: "StorjConfig",
    content_type: str = "audio/mpeg",
) -> str:
    """Persist audio via the configured backend and return its public URL."""
    if storage_config.backend == "local":
        return save_local(data, object_key, storage_config)
    return upload_bytes(
        data=data,
        object_key=object_key,
        config=storj_config,
        content_type=content_type,
    )