"""Builds the revised resume download (FR-19)."""

import io
import re
from datetime import UTC, datetime

from docx import Document
from docx.shared import Pt

from app.schemas import ExportFormat
from app.services.parser import SECTION_ALIASES

MEDIA_TYPES: dict[str, str] = {
    "txt": "text/plain; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

# XML 1.0 rejects these characters, and python-docx raises on them.
# PDF extraction can leave them in resume text.
_XML_INVALID = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")

# A line that is only a known section name, as the parser recognizes it.
_HEADINGS = {alias for aliases in SECTION_ALIASES.values() for alias in aliases}
# A bullet marker followed by the bullet's text.
_BULLET = re.compile(r"^\s*[\u2022\u25aa\u25cf\u25e6\u2013*-]\s+(?P<text>\S.*)$")


def filename(fmt: ExportFormat) -> str:
    return f"resume-revised.{fmt}"


def build(text: str, fmt: ExportFormat) -> bytes:
    """Returns the file bytes for `text` in `fmt`. Raises ValueError on an unknown format."""
    if fmt == "txt":
        return text.encode("utf-8")
    if fmt == "docx":
        return _docx(text)
    raise ValueError(f"unsupported export format: {fmt!r}")


def _docx(text: str) -> bytes:
    """One paragraph per line, so blank lines between sections survive.

    The first line (usually the name) and lines that are only a section
    name are bold, and bullet lines become Word bullets. Every other line
    keeps its text exactly.
    """
    document = Document()
    # The default template says the author is "python-docx" and dates it 2013.
    now = datetime.now(UTC)
    document.core_properties.author = ""
    document.core_properties.created = now
    document.core_properties.modified = now
    document.styles["Normal"].paragraph_format.space_after = Pt(2)

    clean = _XML_INVALID.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    first = True
    for line in clean.split("\n"):
        bullet = _BULLET.match(line)
        if bullet:
            document.add_paragraph(bullet["text"], style="List Bullet")
        elif line.strip().rstrip(":").lower() in _HEADINGS:
            paragraph = document.add_paragraph()
            paragraph.paragraph_format.space_before = Pt(10)
            run = paragraph.add_run(line)
            run.bold = True
            run.font.size = Pt(12)
        elif first and line.strip():
            run = document.add_paragraph().add_run(line)
            run.bold = True
            run.font.size = Pt(16)
        else:
            document.add_paragraph(line)
        first = first and not line.strip()
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
