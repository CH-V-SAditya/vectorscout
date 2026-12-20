"""robots.txt rules (RFC 9309), checked before a site's feed is fetched.

- 2xx: the file's rules apply (our agent's group, else `*`).
- 4xx (including 403): the file is "unavailable"; everything may be fetched.
- 5xx or no answer: the site is "unreachable"; nothing is fetched this time.

Documented APIs (arXiv, Hugging Face, Semantic Scholar, Wikimedia) are used
under their own terms (PLAN.md §4.3) and are not checked here.
"""

from __future__ import annotations

from dataclasses import dataclass
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

AGENT = "VectorScout"
MAX_AGE_S = 24 * 3600


@dataclass(frozen=True)
class Rules:
    status: int | None
    body: str = ""

    @property
    def unreachable(self) -> bool:
        return self.status is None or self.status >= 500

    def _parser(self) -> RobotFileParser | None:
        if self.status is None or not 200 <= self.status < 300:
            return None
        parser = RobotFileParser()
        parser.parse(self.body.splitlines())
        return parser

    def allows(self, url: str) -> bool:
        if self.unreachable:
            return False
        parser = self._parser()
        return True if parser is None else parser.can_fetch(AGENT, url)

    def crawl_delay_ms(self) -> int | None:
        parser = self._parser()
        if parser is None:
            return None
        delay = parser.crawl_delay(AGENT)
        return int(float(delay) * 1000) if delay else None


def robots_url(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme or 'https'}://{parts.netloc}/robots.txt"
