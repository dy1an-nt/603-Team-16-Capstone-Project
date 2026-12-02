"""Builds the revised resume download (FR-19)."""

import io
import re
from datetime import UTC, datetime

from docx import Document

from app.schemas import ExportFormat

MEDIA_TYPES: dict[str, str] = {
    "txt": "text/plain; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}

# XML 1.0 rejects these characters, and python-docx raises on them.
# PDF extraction can leave them in resume text.
_XML_INVALID = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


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
    """One paragraph per line, so blank lines between sections survive."""
    document = Document()
    # The default template says the author is "python-docx" and dates it 2013.
    now = datetime.now(UTC)
    document.core_properties.author = ""
    document.core_properties.created = now
    document.core_properties.modified = now
    clean = _XML_INVALID.sub("", text.replace("\r\n", "\n").replace("\r", "\n"))
    for line in clean.split("\n"):
        document.add_paragraph(line)
    buffer = io.BytesIO()
    document.save(buffer)
    return buffer.getvalue()
