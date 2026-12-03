"""Builds the revised resume download (FR-19)."""

import io
import re
from datetime import UTC, datetime
from urllib.parse import quote

from docx import Document
from docx.shared import Pt

from app.schemas import ExportFormat
from app.services import parser

MEDIA_TYPES: dict[str, str] = {
    "txt": "text/plain; charset=utf-8",
    "docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    "pdf": "application/pdf",
}

# Longest filename stem kept from the uploaded resume.
MAX_STEM_LENGTH = 100

# XML 1.0 rejects these characters, and python-docx raises on them.
# PDF extraction can leave them in resume text.
_XML_INVALID = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")

# A line that is only a known section name, as the parser recognizes it.
_HEADINGS = {alias for aliases in parser.SECTION_ALIASES.values() for alias in aliases}
# A bullet marker followed by the bullet's text.
_BULLET = re.compile(r"^\s*[\u2022\u25aa\u25cf\u25e6\u2013*-]\s+(?P<text>\S.*)$")


# Characters that would break a quoted header value or a saved file's name.
_UNSAFE_NAME = re.compile(r'[\x00-\x1f\x7f"\\/:*?<>|;]+')


class ExportUnavailable(Exception):
    """The format needs LibreOffice, and the conversion did not work."""


def filename(original: str | None, fmt: ExportFormat) -> str:
    """The uploaded file's name with "-revised" added, e.g. "Jane_Resume-revised.pdf"."""
    name = (original or "").replace("\\", "/").rsplit("/", 1)[-1]
    stem = name.rsplit(".", 1)[0] if "." in name else name
    stem = " ".join(_UNSAFE_NAME.sub(" ", stem).split())[:MAX_STEM_LENGTH].strip(" .")
    return f"{stem or 'resume'}-revised.{fmt}"


def content_disposition(name: str) -> str:
    """An attachment header that keeps a non-ASCII name (RFC 6266)."""
    fallback = name.encode("ascii", "replace").decode("ascii").replace("?", "_")
    header = f'attachment; filename="{fallback}"'
    if fallback != name:
        header += f"; filename*=UTF-8''{quote(name, safe='')}"
    return header


def build(text: str, fmt: ExportFormat) -> bytes:
    """Returns the file bytes for `text` in `fmt`.

    Raises ExportUnavailable when a PDF cannot be made, and ValueError on an
    unknown format.
    """
    if fmt == "txt":
        return text.encode("utf-8")
    if fmt == "docx":
        return _docx(text)
    if fmt == "pdf":
        # The PDF is the .docx rendered by LibreOffice, so both look the same.
        pdf = parser.convert_docx_to_pdf(_docx(text))
        if pdf is None:
            raise ExportUnavailable
        return pdf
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
