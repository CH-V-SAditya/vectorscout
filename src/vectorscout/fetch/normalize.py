"""Canonical URLs, arXiv IDs, content hashes and HTML to text (PLAN.md §4.1, stage 6)."""

from __future__ import annotations

import hashlib
import html
import re
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

_ARXIV_NEW = re.compile(r"(\d{4}\.\d{4,5})(v\d+)?")
_ARXIV_OLD = re.compile(r"([a-z\-]+(?:\.[A-Z]{2})?/\d{7})(v\d+)?")
_TRACKING = re.compile(r"^(utm_\w+|fbclid|gclid|mc_cid|mc_eid|ref|ref_src)$", re.IGNORECASE)
_WS = re.compile(r"\s+")
_TAG = re.compile(r"<[^>]+>")


def clean_text(text: str | None) -> str:
    """Collapse whitespace (abstracts arrive with hard line breaks)."""
    return _WS.sub(" ", text or "").strip()


def html_to_text(raw: str | None) -> str:
    """Strip tags and decode entities. Enough for feed summaries; full pages use selectolax (P4)."""
    if not raw:
        return ""
    text = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", raw)
    text = re.sub(r"(?i)<br\s*/?>|</p>|</li>|</h\d>", "\n", text)
    return clean_text(html.unescape(_TAG.sub(" ", text)))


def arxiv_id(text: str | None) -> str | None:
    """The version-free arXiv ID in a URL or string, e.g. 'http://arxiv.org/abs/2407.15508v3' → '2407.15508'."""
    if not text:
        return None
    m = _ARXIV_NEW.search(text)
    if m:
        return m.group(1)
    m = _ARXIV_OLD.search(text)
    return m.group(1) if m else None


def arxiv_abs_url(identifier: str) -> str:
    """arXiv asks that users be linked to abstract pages."""
    return f"https://arxiv.org/abs/{identifier}"


def canonical_url(url: str) -> str:
    """https, lower-case host, no fragment, no tracking parameters, no trailing slash on paths.

    arXiv links of any form (pdf, versioned, export host) become the abstract page.
    """
    url = url.strip()
    parts = urlsplit(url)
    host = parts.hostname or ""
    if host.endswith("arxiv.org"):
        ident = arxiv_id(parts.path)
        if ident:
            return arxiv_abs_url(ident)
    scheme = "https" if parts.scheme in ("http", "https", "") else parts.scheme
    netloc = host.lower() + (f":{parts.port}" if parts.port and parts.port not in (80, 443) else "")
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query, keep_blank_values=True) if not _TRACKING.match(k)])
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((scheme, netloc, path, query, ""))


def content_hash(title: str, text: str | None) -> str:
    norm = clean_text(f"{title} {text or ''}").lower()
    return hashlib.sha256(norm.encode("utf-8")).hexdigest()


def doi_url(doi: str) -> str:
    return f"https://doi.org/{doi.strip()}"


def iso_utc(value: str | None) -> str | None:
    """Parse ISO-8601 or RFC 822 dates into ISO-8601 UTC ('2026-12-19T10:15:00.000Z')."""
    if not value:
        return None
    value = value.strip()
    dt: datetime | None = None
    try:
        dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        try:
            dt = parsedate_to_datetime(value)
        except (TypeError, ValueError):
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%S.") + f"{dt.microsecond // 1000:03d}Z"


def limit_key(host: str) -> str:
    """The rate-limit bucket for a host. arXiv counts every one of its hosts together."""
    host = host.lower()
    if host == "arxiv.org" or host.endswith(".arxiv.org"):
        return "arxiv.org"
    return host


def query_key(query: str) -> str:
    """Normalized search text: an identical query within 24 hours is not sent again."""
    return clean_text(query).lower()
