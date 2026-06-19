"""Content extraction: HTML article text and PDF text.

HTML extraction prefers newspaper4k (article-aware boilerplate removal) and
falls back to trafilatura, then to a crude tag strip. None of these perform
their own network I/O — callers pass already-fetched bytes/HTML so the
SSRF-guarded fetch in summarizer.py stays the only network path.
"""

from __future__ import annotations

import io
import re


def _strip_tags(html: str) -> str:
    """Last-resort HTML-to-text: drop script/style, strip tags, collapse space."""
    text = re.sub(r"<script[^>]*>.*?</script>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<style[^>]*>.*?</style>", " ", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def extract_from_html(html: str, url: str = "") -> str:
    """Extract readable article text from raw HTML.

    Tries newspaper4k first, then trafilatura, then a plain tag strip. Returns
    the first non-empty result.
    """
    # 1. newspaper4k
    try:
        from newspaper import Article

        article = Article(url or "https://example.com/")
        article.download(input_html=html)
        article.parse()
        if article.text and article.text.strip():
            return article.text.strip()
    except Exception:
        pass

    # 2. trafilatura
    try:
        import trafilatura

        extracted = trafilatura.extract(html, url=url or None)
        if extracted and extracted.strip():
            return extracted.strip()
    except Exception:
        pass

    # 3. crude fallback
    return _strip_tags(html)


def extract_pdf_text(data: bytes) -> str:
    """Extract text from PDF bytes via pypdf, concatenating page text."""
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    parts = []
    for page in reader.pages:
        page_text = page.extract_text() or ""
        if page_text.strip():
            parts.append(page_text.strip())
    return "\n\n".join(parts).strip()
