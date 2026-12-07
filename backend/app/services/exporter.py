"""Builds the revised resume download (FR-19)."""

import io
import re
from datetime import UTC, datetime
from urllib.parse import quote

from docx import Document
from docx.shared import Pt

from app.schemas import ExportFormat
from app.services import ats_scorer, parser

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

# A bullet marker followed by the bullet's text.
_BULLET = re.compile(r"^\s*[\u2022\u25aa\u25cf\u25e6\u2013*-]\s+(?P<text>\S.*)$")

# Symbol and icon font glyphs sit in Unicode's private-use areas. The ATS
# unusual-symbols rule (parser.has_unusual_symbols) flags them.
_PRIVATE_USE = "\ue000-\uf8ff\U000f0000-\U000ffffd\U00100000-\U0010fffd"
# One at the start of a line is a pasted bullet, e.g. Word's Symbol-font bullet.
_SYMBOL_BULLET = re.compile(rf"^([ \t]*)[{_PRIVATE_USE}][ \t]*(?=\S)", re.MULTILINE)
# A glyph between two words stands for a separator, so it becomes a space
# ("Java\uf0b7Python" is two skills).
_SYMBOL_BETWEEN = re.compile(rf"(?<=\S)[{_PRIVATE_USE}]+(?=\S)")
# Any other one, a replacement character, an unmapped PDF glyph, or a control
# character, with one space before it so "Name \uf02a email" keeps one space.
_UNUSUAL = re.compile(
    rf"[ \t]?(?:[{_PRIVATE_USE}\ufffd\x00-\x08\x0b\x0c\x0e-\x1f]|{parser.CID_TOKEN.pattern})"
)

_MONTHS = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
]
# Picks the format a mixed resume is rewritten in. The most used format wins,
# and a tie goes to the earliest in this order.
_DATE_FORMAT_ORDER = ("month_name", "month_year_numeric", "year_month_numeric")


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


def clean_symbols(text: str) -> str:
    """Swaps pasted symbol-font bullets for "•" and drops other characters the
    ATS unusual-symbols rule flags. Every other character is kept."""
    text = _SYMBOL_BULLET.sub("\\1\u2022 ", text)
    text = _SYMBOL_BETWEEN.sub(" ", text)
    return _UNUSUAL.sub("", text)


def _parse_date(name: str, value: str) -> tuple[int, int]:
    """(month, year) from a match of one of the ATS date patterns."""
    if name == "month_name":
        word, year = value.split()
        return [m[:3].lower() for m in _MONTHS].index(word[:3].lower()) + 1, int(year)
    if name == "month_year_numeric":
        month, year = re.split(r"[/.]", value)
        return int(month), int(year)
    year, month = value.split("-")
    return int(month), int(year)


def unify_dates(text: str) -> str:
    """Rewrites every date in the resume's most used format, which clears the
    ATS mixed-date-formats rule. A resume with one format is returned unchanged."""
    # The ATS patterns, kept off full dates: "10/2024" inside "12/10/2024" or
    # "2019-12" inside "2019-12-05" is not a month and year.
    patterns = {
        name: re.compile(rf"(?<!\d)(?<!\d[/.]){p.pattern}(?![/.]\d|-\d{{1,2}}(?![\d/.]))", p.flags)
        for name, p in ats_scorer.MixedDateFormatsRule.DATE_PATTERNS.items()
    }
    counts = {name: len(patterns[name].findall(text)) for name in _DATE_FORMAT_ORDER}
    if sum(1 for count in counts.values() if count) <= 1:
        return text
    target = max(_DATE_FORMAT_ORDER, key=lambda name: counts[name])

    # A resume that spells months out ("June 2025") keeps spelling them out.
    # "May" is both forms, so it counts for neither.
    words = [n.split()[0] for n in patterns["month_name"].findall(text)]
    full = sum(len(w) > 3 for w in words) >= sum(len(w) == 3 and w.lower() != "may" for w in words)

    def render(month: int, year: int) -> str:
        if target == "month_name":
            word = _MONTHS[month - 1]
            return f"{word if full else word[:3]} {year}"
        if target == "month_year_numeric":
            return f"{month:02d}/{year}"
        return f"{year}-{month:02d}"

    for name in _DATE_FORMAT_ORDER:
        if name != target:
            text = patterns[name].sub(lambda m, n=name: render(*_parse_date(n, m.group())), text)
    return text


def add_contact(text: str, email: str | None = None, phone: str | None = None) -> str:
    """Puts an "email | phone" line under the first line, which is usually the name."""
    line = " | ".join(value for value in (email, phone) if value)
    if not line:
        return text
    lines = text.split("\n")
    first = next((i for i, existing in enumerate(lines) if existing.strip()), None)
    if first is None:
        return line
    lines.insert(first + 1, line)
    return "\n".join(lines)


def prepare(text: str, email: str | None = None, phone: str | None = None) -> str:
    """The download text: symbols cleaned, dates in one format, contact added."""
    return add_contact(unify_dates(clean_symbols(text)), email, phone)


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
        elif parser.heading_section(line) is not None:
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
