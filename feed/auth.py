"""Secure-token authentication shared by the RSS, episodes, and audio views.

Accepts the token via the ``?token=`` query parameter or an
``Authorization: Bearer <token>`` header, compared in constant time.

Two tiers of token:
  * The Master Token — ``settings.HARK_CONFIG.rss.secure_token`` — grants access
    to everything (all shows, all episodes, the legacy /rss feed, /episodes).
  * A Show's ``secure_token`` — grants access to that show's feed and its
    episodes' audio only.
"""

from __future__ import annotations

import secrets

from django.conf import settings


def extract_token(request) -> str | None:
    """Pull the candidate token from the query string or Bearer header."""
    token = request.GET.get("token")
    if token:
        return token
    auth = request.headers.get("Authorization", "")
    scheme, _, value = auth.partition(" ")
    if scheme.lower() == "bearer" and value.strip():
        return value.strip()
    return None


def master_token() -> str:
    return settings.HARK_CONFIG.rss.secure_token


def token_matches_any(candidate: str | None, valid_tokens) -> bool:
    """Constant-time check that ``candidate`` equals one of ``valid_tokens``.

    Every valid token is compared (no short-circuit) so a match late in the list
    doesn't take measurably longer than an early one. Empty/None candidates and
    empty valid tokens never match.
    """
    if not candidate:
        return False
    matched = False
    for valid in valid_tokens:
        if valid and secrets.compare_digest(candidate, valid):
            matched = True
    return matched


def is_authenticated(request) -> bool:
    """True iff the request carries the Master Token. (Master-only endpoints.)"""
    return token_matches_any(extract_token(request), [master_token()])


def is_authenticated_for_show(request, show) -> bool:
    """True iff the request carries the Master Token OR ``show``'s own token."""
    return token_matches_any(
        extract_token(request), [master_token(), show.secure_token]
    )
