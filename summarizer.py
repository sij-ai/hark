"""OpenRouter chat completions client for summarizing podcast source material."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urlparse

import httpx

SUMMARIZE_PROMPT = """You are a podcast script writer. Summarize the following content into a
concise, engaging podcast monologue. Keep it to roughly 3-5 minutes of spoken content
(about 450-750 words). Use a conversational tone suitable for text-to-speech narration.

DO NOT include stage directions, sound effects, or speaker labels. Output only the
spoken narration text.

Content to summarize:
---
{source_text}
---"""

# Prompt for synthesizing multiple source articles into one briefing script.
BRIEFING_PROMPT = """You are an AI podcast host. Synthesize the following source articles into a
single, cohesive audio briefing script. Merge overlapping stories. Mention source names
naturally. Do not invent facts. Output ONLY the spoken narration text.

Source articles:
---
{source_text}
---"""


async def summarize_text(
    text: str,
    api_key: str,
    model: str = "anthropic/claude-sonnet-4-20250514",
    base_url: str = "https://openrouter.ai/api/v1",
    max_tokens: int = 4096,
    prompt_template: str = SUMMARIZE_PROMPT,
) -> str:
    """Send text to OpenRouter and return a podcast script.

    Args:
        text: The source content to summarize.
        api_key: OpenRouter API key.
        model: Model identifier (defaults to Claude Sonnet 4).
        base_url: OpenRouter base URL.
        max_tokens: Max tokens for the completion.
        prompt_template: A format string with a ``{source_text}`` placeholder.
            Defaults to the single-article summarization prompt; pass
            ``BRIEFING_PROMPT`` to synthesize multiple articles instead.

    Returns:
        The generated script text.

    Raises:
        httpx.HTTPError: If the API request fails.
    """
    prompt = prompt_template.format(source_text=text[:15000])

    async with httpx.AsyncClient(timeout=120.0) as client:
        response = await client.post(
            f"{base_url}/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "messages": [
                    {"role": "user", "content": prompt},
                ],
                "max_tokens": max_tokens,
            },
        )
        response.raise_for_status()
        data = response.json()
        return data["choices"][0]["message"]["content"].strip()


class UnsafeURLError(ValueError):
    """Raised when a URL targets a disallowed scheme or non-public address."""


def _assert_public_host(host: str) -> None:
    """Resolve a hostname and reject it if any address is non-public.

    Guards against SSRF: blocks loopback, private, link-local (incl. the cloud
    metadata endpoint 169.254.169.254), reserved, and multicast ranges.
    """
    if not host:
        raise UnsafeURLError("URL has no host")

    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror as exc:
        raise UnsafeURLError(f"Could not resolve host {host!r}: {exc}") from exc

    for info in infos:
        ip_str = info[4][0]
        ip = ipaddress.ip_address(ip_str)
        if (
            ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_reserved
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise UnsafeURLError(
                f"Host {host!r} resolves to non-public address {ip_str}"
            )


def _validate_url(url: str) -> None:
    """Validate scheme and host of a URL, raising UnsafeURLError if disallowed."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        raise UnsafeURLError(f"Unsupported URL scheme: {parsed.scheme!r}")
    _assert_public_host(parsed.hostname or "")


async def fetch_url(url: str, max_redirects: int = 5) -> httpx.Response:
    """Fetch a URL with SSRF protection.

    Validates the scheme and resolved IP of the initial URL and every redirect
    target before connecting. Redirects are followed manually so each hop is
    re-validated (httpx's automatic following would skip the guard).

    Raises:
        UnsafeURLError: If the URL or any redirect target is disallowed.
        httpx.HTTPError: On transport errors or non-2xx final responses.
    """
    current = url
    async with httpx.AsyncClient(timeout=30.0, follow_redirects=False) as client:
        for _ in range(max_redirects + 1):
            _validate_url(current)
            response = await client.get(
                current,
                headers={"User-Agent": "PersonalPodcast/1.0"},
            )
            if response.is_redirect:
                location = response.headers.get("location")
                if not location:
                    break
                current = str(response.url.join(location))
                continue
            response.raise_for_status()
            return response
        raise UnsafeURLError(f"Too many redirects fetching {url!r}")


async def fetch_article_text(url: str) -> str:
    """Fetch a URL (SSRF-guarded) and return its raw text/HTML body.

    HTML-to-text extraction is performed by the caller via
    ``extractor.extract_from_html``; this function only handles the network
    fetch and returns the response body as text.
    """
    response = await fetch_url(url)
    return response.text