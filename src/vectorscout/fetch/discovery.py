"""Finding a site's feed for `source add <url>` (PLAN.md §4.2).

1. The URL is already a feed → use it.
2. Otherwise read the page once and look for <link rel="alternate"> feed tags.
3. Then try the common feed paths and the WordPress API.
"""

from __future__ import annotations

from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit

COMMON_PATHS = ("/feed", "/rss", "/feed.xml", "/atom.xml", "/rss.xml", "/index.xml")
FEED_TYPES = {"application/rss+xml": "rss", "application/atom+xml": "atom", "application/feed+json": None,
              "application/rdf+xml": "rss", "application/xml": "rss", "text/xml": "rss"}

# Checked and working (PLAN.md §4.4); `source add bair` is enough.
PRESETS: dict[str, tuple[str, str]] = {
    "bair": ("BAIR Blog", "https://bair.berkeley.edu/blog/feed.xml"),
    "google research": ("Google Research Blog", "https://research.google/blog/rss/"),
    "latent space": ("Latent Space", "https://www.latent.space/feed"),
    "import ai": ("Import AI", "https://importai.substack.com/feed"),
}


class _LinkFinder(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.links: list[tuple[str, str]] = []  # (href, type)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag != "link":
            return
        a = {k.lower(): (v or "") for k, v in attrs}
        rels = a.get("rel", "").lower().split()
        kind = a.get("type", "").lower().split(";")[0].strip()
        if "alternate" in rels and kind in FEED_TYPES and FEED_TYPES[kind] and a.get("href"):
            self.links.append((a["href"], kind))


def feed_links(html: str, base_url: str) -> list[str]:
    """Feed URLs announced in the page head, in page order, same-site ones first."""
    finder = _LinkFinder()
    try:
        finder.feed(html[:400_000])
    except Exception:  # noqa: BLE001 - a broken page simply announces nothing
        return []
    host = urlsplit(base_url).hostname
    urls = list(dict.fromkeys(urljoin(base_url, href) for href, _ in finder.links))
    urls = [u for u in urls if "comments" not in u.lower()]  # WordPress also announces a comments feed
    return sorted(urls, key=lambda u: urlsplit(u).hostname != host)


def candidate_urls(site_url: str) -> list[str]:
    parts = urlsplit(site_url)
    root = f"{parts.scheme or 'https'}://{parts.netloc}"
    base = root + parts.path.rstrip("/")
    paths = [base + p for p in COMMON_PATHS] if parts.path.strip("/") else []
    return list(dict.fromkeys(paths + [root + p for p in COMMON_PATHS]))


def normalize_site(text: str) -> str:
    """'kdnuggets.com' → 'https://kdnuggets.com'."""
    text = text.strip().strip("\"'")
    if "://" not in text:
        text = "https://" + text
    return text


def preset(name: str) -> tuple[str, str] | None:
    return PRESETS.get(name.strip().strip("\"'").lower())
