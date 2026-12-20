"""Images published with sources, for `doc` (PLAN.md §3.11).

The bytes come from the fetch layer (robots.txt and host limits apply); this module only checks them and
keeps a PNG copy in the user's documents folder, so the same image is fetched once. Images are for the
user's own documents, always captioned with their source and a link; VectorScout never re-hosts them.
"""

from __future__ import annotations

import hashlib
import io
from collections.abc import Callable
from pathlib import Path

MAX_SIDE = 1600  # pixels; larger images are scaled down (a page is ~1200 px wide at 170 dpi)
MAX_PIXELS = 40_000_000  # refuse anything that would decode to more (decompression bombs)


class BrokenImage(Exception):
    """The bytes are not an image VectorScout can place."""


def _name(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:24] + ".png"


def to_png(data: bytes) -> bytes:
    """Check the image and re-encode it as PNG (Typst then needs no other decoder). Raises BrokenImage."""
    from PIL import Image

    try:
        with Image.open(io.BytesIO(data)) as probe:
            width, height = probe.size
            if width * height > MAX_PIXELS or not width or not height:
                raise BrokenImage(f"image too large ({width}×{height} pixels)")
            probe.verify()
        with Image.open(io.BytesIO(data)) as img:
            img.seek(0)  # the first frame of an animation
            img = img.convert("RGBA" if "A" in img.getbands() or img.mode == "P" else "RGB")
            img.thumbnail((MAX_SIDE, MAX_SIDE))
            buffer = io.BytesIO()
            img.save(buffer, format="PNG", optimize=True)
            return buffer.getvalue()
    except BrokenImage:
        raise
    except Exception as exc:  # Pillow raises many kinds for bad data
        raise BrokenImage(f"not a readable image ({exc.__class__.__name__})") from exc


class ImageCache:
    def __init__(self, folder: Path) -> None:
        self.folder = folder

    def cached(self, url: str) -> Path | None:
        path = self.folder / _name(url)
        return path if path.is_file() else None

    def get(self, url: str, fetch: Callable[[str], bytes]) -> Path:
        """The image as a local PNG: from the cache, or fetched once. Raises BrokenImage or the fetch error."""
        found = self.cached(url)
        if found is not None:
            return found
        png = to_png(fetch(url))
        self.folder.mkdir(parents=True, exist_ok=True)
        path = self.folder / _name(url)
        tmp = path.with_suffix(".tmp")
        tmp.write_bytes(png)
        tmp.replace(path)
        return path
