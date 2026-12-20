"""Typst compile: document data + assets → PDF (docs/API_FLOW.md §6.7 step 6).

The template and its data are written to a temporary folder, which is also Typst's root, so the template
can read nothing outside it. Only the fonts bundled with Typst are used: the same PDF on every machine.
"""

from __future__ import annotations

import json
import re
import shutil
import tempfile
from importlib import resources
from pathlib import Path
from typing import Any

MAX_NAME = 80
_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]+')
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


class BuildError(Exception):
    """Typst could not build the PDF."""


def template_text() -> str:
    return (resources.files("vectorscout.documents") / "templates" / "doc.typ").read_text(encoding="utf-8")


def file_name(title: str) -> str:
    """A safe file name for the title (Windows rules included), without the extension."""
    name = " ".join(_UNSAFE.sub(" ", title).split()).strip(" .")[:MAX_NAME].strip(" .")
    if not name or name.lower() in _RESERVED:
        name = f"document {name}".strip()
    return name


def free_path(folder: Path, title: str) -> Path:
    """`<title>.pdf`, or `<title> (2).pdf` and so on: an earlier document is never overwritten."""
    base = file_name(title)
    path = folder / f"{base}.pdf"
    n = 2
    while path.exists():
        path = folder / f"{base} ({n}).pdf"
        n += 1
    return path


def build_pdf(data: dict[str, Any], assets: dict[str, Path], out_file: Path) -> int:
    """Write the PDF to `out_file` and return its page count. Raises BuildError."""
    import typst

    with tempfile.TemporaryDirectory(prefix="vectorscout-doc-") as tmp:
        root = Path(tmp)
        main = root / "main.typ"
        main.write_text(template_text(), encoding="utf-8")
        (root / "doc.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        for name, path in assets.items():
            shutil.copyfile(path, root / name)
        try:
            pdf = typst.compile(str(main), root=str(root), ignore_system_fonts=True)
            pages = typst.query(str(main), "<page-count>", field="value", root=str(root),
                                ignore_system_fonts=True)
        except typst.TypstError as exc:
            raise BuildError(str(exc).strip().splitlines()[0] if str(exc).strip() else "Typst failed") from exc
    out_file.parent.mkdir(parents=True, exist_ok=True)
    partial = out_file.with_name(out_file.name + ".part")
    partial.write_bytes(pdf)
    partial.replace(out_file)
    return int(json.loads(pages)[0]) if isinstance(pages, str) else int(pages[0])
