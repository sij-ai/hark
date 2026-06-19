"""Tests for SSRF URL validation (DNS resolution is mocked — no network)."""

from __future__ import annotations

import pytest

import summarizer
from summarizer import UnsafeURLError, _validate_url


def _fake_getaddrinfo(ip: str):
    """Return a getaddrinfo replacement that always resolves to ``ip``."""

    def _resolver(host, *args, **kwargs):
        return [(2, 1, 6, "", (ip, 0))]

    return _resolver


def test_rejects_non_http_scheme():
    with pytest.raises(UnsafeURLError, match="scheme"):
        _validate_url("ftp://example.com/file")


def test_rejects_file_scheme():
    with pytest.raises(UnsafeURLError):
        _validate_url("file:///etc/passwd")


def test_rejects_missing_host():
    with pytest.raises(UnsafeURLError):
        _validate_url("http://")


def test_allows_public_ip(monkeypatch):
    monkeypatch.setattr(summarizer.socket, "getaddrinfo", _fake_getaddrinfo("93.184.216.34"))
    _validate_url("https://example.com/article")  # must not raise


@pytest.mark.parametrize(
    "ip",
    [
        "127.0.0.1",        # loopback
        "10.0.0.5",         # private
        "192.168.1.1",      # private
        "172.16.0.1",       # private
        "169.254.169.254",  # link-local / cloud metadata
        "0.0.0.0",          # unspecified
        "224.0.0.1",        # multicast
    ],
)
def test_rejects_non_public_addresses(monkeypatch, ip):
    monkeypatch.setattr(summarizer.socket, "getaddrinfo", _fake_getaddrinfo(ip))
    with pytest.raises(UnsafeURLError):
        _validate_url("https://malicious.example/")


def test_unresolvable_host_rejected(monkeypatch):
    import socket as _socket

    def _boom(host, *args, **kwargs):
        raise _socket.gaierror("name resolution failed")

    monkeypatch.setattr(summarizer.socket, "getaddrinfo", _boom)
    with pytest.raises(UnsafeURLError, match="resolve"):
        _validate_url("https://does-not-exist.invalid/")
