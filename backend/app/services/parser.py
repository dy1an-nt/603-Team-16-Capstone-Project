"""Resume text extraction and section splitting (FR-6, FR-8)."""

import io
import logging
import re
import subprocess
import tempfile
import zipfile
from pathlib import Path

import pdfplumber
from docx import Document
from docx.oxml.ns import qn

from app.config import get_settings

logger = logging.getLogger(__name__)

SECTION_ALIASES: dict[str, list[str]] = {
    "summary": [
        "summary",
        "professional summary",
        "profile",
        "objective",
        "about me",
    ],
    "education": ["education", "academic background"],
    "experience": [
        "experience",
        "work experience",
        "professional experience",
        "employment",
    ],
    "projects": ["projects", "personal projects", "academic projects"],
    "skills": [
        "skills",
        "technical skills",
        "core competencies",
        "additional skills",
    ],
    "additional": ["additional"],
}

# A heading may put a few words before the section name, as in "Relevant
# Skills" or "SELECTED TECHNICAL PROJECTS".
MAX_HEADING_QUALIFIERS = 3
# Short words a title-case heading may leave lowercase.
_HEADING_SMALL_WORDS = {"and", "of", "&", "/"}

# Top and bottom share of a page treated as the header or footer area.
HEADER_FOOTER_BAND = 0.08

# Words closer than this (in points) belong to the same run of text, so a
# column gutter has to be at least this wide.
MIN_GUTTER_WIDTH = 12

# Share of lines allowed to cross a gutter, e.g. a centered name or a
# full-width summary above two columns.
MAX_GUTTER_CROSSING = 0.15

# Lines each side needs before a page counts as multi-column.
MIN_COLUMN_LINES = 5

LIBREOFFICE_TIMEOUT_SECONDS = 30

# pdfplumber writes "(cid:N)" for a glyph its font gives no Unicode for. Some
# resume generators draw bullets as code 127 in plain Helvetica. Any other
# code stays as is and counts as an unusual symbol.
CID_TOKEN = re.compile(r"\(cid:\d+\)")
CID_REPLACEMENTS = {"(cid:127)": "\u2022"}

# Characters that start a bullet line, so the line begins a new item.
BULLET_STARTS = "\u2022\u25aa\u25e6\u25cf\u2023\u2219\u00b7-*\u2013"

# A job or school line, e.g. "Company | Title" or "2023 - Present". Never
# joined to the line above.
ENTRY_LINE = re.compile(r"\||\b(?:19|20)\d{2}\s*[-\u2013\u2014]")


def _empty_metadata() -> dict:
    return {
        "page_count": None,
        "has_multiple_columns": False,
        "has_tables": False,
        "has_header_footer_text": False,
        "has_header_footer_images": False,
        "has_images": False,
        "has_unusual_symbols": False,
    }


def _group_lines(words: list[dict]) -> list[list[dict]]:
    """Group pdfplumber words into text lines by their vertical position."""

    lines: list[list[dict]] = []

    for word in sorted(words, key=lambda w: (w["top"], w["x0"])):
        if lines and abs(word["top"] - lines[-1][0]["top"]) <= 2:
            lines[-1].append(word)
        else:
            lines.append([word])

    return lines


def _line_runs(line: list[dict]) -> list[tuple[float, float]]:
    """Merge a line's words into runs separated by gaps of MIN_GUTTER_WIDTH or more."""

    runs: list[tuple[float, float]] = []

    for word in sorted(line, key=lambda w: w["x0"]):
        if runs and word["x0"] - runs[-1][1] < MIN_GUTTER_WIDTH:
            runs[-1] = (runs[-1][0], max(runs[-1][1], word["x1"]))
        else:
            runs.append((word["x0"], word["x1"]))

    return runs


def _has_column_gutter(words: list[dict], page_width: float, page_height: float) -> bool:
    """Find a vertical gap that most lines never cross, with text on both sides.

    Single-column resumes with right-aligned dates do not match, because their
    full-width bullet lines cross every candidate gutter.
    """

    lines = _group_lines(words)

    if len(lines) < 2 * MIN_COLUMN_LINES:
        return False

    line_runs = [(line[0]["top"], _line_runs(line)) for line in lines]
    max_crossing = len(lines) * MAX_GUTTER_CROSSING

    for x in range(int(page_width * 0.2), int(page_width * 0.8) + 1):
        crossing = 0
        left_tops: list[float] = []
        right_tops: list[float] = []

        for top, runs in line_runs:
            if any(start < x < end for start, end in runs):
                crossing += 1
                continue

            if any(end <= x for _, end in runs):
                left_tops.append(top)
            if any(start >= x for start, _ in runs):
                right_tops.append(top)

        if crossing > max_crossing:
            continue

        if len(left_tops) < MIN_COLUMN_LINES or len(right_tops) < MIN_COLUMN_LINES:
            continue

        overlap = min(max(left_tops), max(right_tops)) - max(
            min(left_tops), min(right_tops)
        )

        if overlap > page_height * 0.15:
            return True

    return False


def _band_lines(words: list[dict], page_height: float, top: bool) -> set[str]:
    """Normalized text lines inside the header (top) or footer (bottom) band."""

    limit = page_height * HEADER_FOOTER_BAND

    if top:
        band = [w for w in words if w["top"] <= limit]
    else:
        band = [w for w in words if w["bottom"] >= page_height - limit]

    normalized = set()

    for line in _group_lines(band):
        text = " ".join(w["text"] for w in sorted(line, key=lambda w: w["x0"]))
        # Drop digits so "Page 1 of 2" and "Page 2 of 2" compare equal.
        text = re.sub(r"[\d\s]+", " ", text).strip().lower()

        if text:
            normalized.add(text)

    return normalized


def _inspect_pdf_layout(pdf_bytes: bytes) -> dict:
    """Inspect PDF pages for structural ATS metadata."""

    metadata = {
        "page_count": 0,
        "has_multiple_columns": False,
        "has_tables": False,
        "has_header_footer_text": False,
        "has_header_footer_images": False,
        "has_images": False,
    }

    headers: list[set[str]] = []
    footers: list[set[str]] = []

    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        metadata["page_count"] = len(pdf.pages)

        for page in pdf.pages:
            page_width = page.width
            page_height = page.height

            # Detect embedded images.
            if page.images:
                metadata["has_images"] = True
                for image in page.images:
                    top = image.get("top")
                    bottom = image.get("bottom")

                    if top is None or bottom is None:
                        continue

                    if (
                        top <= page_height * HEADER_FOOTER_BAND
                        or bottom >= page_height * (1 - HEADER_FOOTER_BAND)
                    ):
                        metadata["has_header_footer_images"] = True
                        break

            # Detect tables using pdfplumber's table finder.
            if page.find_tables():
                metadata["has_tables"] = True

            words = page.extract_words()

            # A PDF has no real header part, and most resumes put the name at
            # the top of page one. Only text repeated on every page counts.
            headers.append(_band_lines(words, page_height, top=True))
            footers.append(_band_lines(words, page_height, top=False))

            if _has_column_gutter(words, page_width, page_height):
                metadata["has_multiple_columns"] = True

    if len(headers) >= 2 and (
        set.intersection(*headers) or set.intersection(*footers)
    ):
        metadata["has_header_footer_text"] = True

    return metadata


def _map_cids(text: str) -> str:
    return CID_TOKEN.sub(lambda m: CID_REPLACEMENTS.get(m.group(0), m.group(0)), text)


def heading_section(line: str) -> str | None:
    """The section a line names when the whole line is a heading, else None.

    The line is a section name, optionally after up to
    MAX_HEADING_QUALIFIERS plain words ("Relevant Skills"). With qualifiers,
    the line must be all caps or title case, so a sentence ending in "skills"
    or a job line like "Manager, Customer Experience" is not a heading.
    """

    stripped = line.strip().rstrip(":").strip()
    words = stripped.lower().split()
    if not words:
        return None
    for name, aliases in SECTION_ALIASES.items():
        for alias in aliases:
            size = len(alias.split())
            if words[-size:] != alias.split():
                continue
            extra = len(words) - size
            if extra == 0:
                return name
            if extra <= MAX_HEADING_QUALIFIERS and _looks_like_heading(stripped):
                return name
    return None


def _looks_like_heading(text: str) -> bool:
    words = text.split()
    plain = (word.replace("-", "").isalpha() or word.lower() in _HEADING_SMALL_WORDS
             for word in words)
    if not all(plain):
        return False
    if text.isupper():
        return True
    return all(word[0].isupper() or word.lower() in _HEADING_SMALL_WORDS for word in words)


def _is_heading(text: str) -> bool:
    stripped = text.strip().rstrip(":").strip()
    if stripped.isupper():
        return True
    return heading_section(stripped) is not None


def _has_gap(line: dict) -> bool:
    """True when a line has a gap wide enough to be a column gutter or tab stop."""

    chars = sorted(line["chars"], key=lambda c: c["x0"])
    return any(
        b["x0"] - a["x1"] >= MIN_GUTTER_WIDTH for a, b in zip(chars, chars[1:], strict=False)
    )


def _continues(prev: dict, line: dict, text: str, joined: str, item_x0: float,
               right_edge: float) -> bool:
    """True when `line` is the wrapped rest of the item that ends with `prev`.

    The previous line must have run out of room: the first word of this line
    would not have fit after it. Bullets (also unmapped CID glyphs), headings,
    job lines, lines left of the item's start, and lines after a blank gap or
    a full stop start a new item.
    """

    if not text or not joined or joined[-1] in ".!?:":
        return False
    if text[0] in BULLET_STARTS or CID_TOKEN.match(text):
        return False
    if _is_heading(text) or ENTRY_LINE.search(text):
        return False
    if line["x0"] < item_x0 - 1 or _has_gap(prev):
        return False

    line_height = prev["bottom"] - prev["top"]
    if line["top"] - prev["bottom"] > line_height:
        return False

    char_width = (line["x1"] - line["x0"]) / len(text)
    first_word = text.split()[0]
    return prev["x1"] + char_width * (len(first_word) + 1) > right_edge


def _right_edge(page_width: float, lines: list[dict]) -> float:
    """Where body text on the page runs out of room.

    Mirrors the body text's left margin (the median line start), since a
    heading set further left than the body would put the edge too far right
    and hide wrapped lines. The longest line alone cannot set the edge, or it
    would always look wrapped, but no line runs past the edge.
    """

    starts = sorted(line["x0"] for line in lines)
    body_edge = page_width - starts[(len(starts) - 1) // 2]
    widest = max(line["x1"] for line in lines)
    return min(page_width - starts[0], max(body_edge, widest))


def _page_text(page) -> str:
    """A page's text with known CID glyphs mapped and wrapped lines rejoined."""

    lines = page.extract_text_lines()
    if not lines:
        return ""

    right_edge = _right_edge(page.width, lines)
    out: list[str] = []
    item_x0 = 0.0
    prev = None

    for line in lines:
        text = _map_cids(line["text"]).strip()

        if prev is not None and _continues(prev, line, text, out[-1], item_x0, right_edge):
            # A word split at its hyphen ("full-" / "stack") rejoins without a space.
            joiner = "" if re.search(r"[^\W\d_]-$", out[-1]) else " "
            out[-1] += joiner + text
        else:
            out.append(text)
            item_x0 = line["x0"]

        prev = line

    return "\n".join(out)


def has_unusual_symbols(text: str) -> bool:
    """Detect characters that commonly indicate extraction problems."""

    # A glyph pdfplumber could not map, which an ATS reads as garbage too.
    if CID_TOKEN.search(text):
        return True

    for char in text:
        codepoint = ord(char)

        if char == "�":
            return True

        # Unicode private-use areas.
        if (
            0xE000 <= codepoint <= 0xF8FF
            or 0xF0000 <= codepoint <= 0xFFFFD
            or 0x100000 <= codepoint <= 0x10FFFD
        ):
            return True

        # Unexpected control characters, excluding normal whitespace.
        if codepoint < 32 and char not in "\n\r\t":
            return True

    return False


def convert_docx_to_pdf(data: bytes) -> bytes | None:
    """Convert DOCX bytes to PDF using LibreOffice.

    Returns None when LibreOffice is missing, times out, or fails. Uploads
    then fall back to the checks python-docx can do on its own, and the PDF
    export returns an error.
    """

    with tempfile.TemporaryDirectory() as temp_dir:
        temp_path = Path(temp_dir)
        docx_path = temp_path / "resume.docx"

        docx_path.write_bytes(data)

        try:
            result = subprocess.run(
                [
                    get_settings().libreoffice_path,
                    # A private profile per call. Concurrent runs that share
                    # the default profile fail without an error.
                    f"-env:UserInstallation={(temp_path / 'profile').as_uri()}",
                    "--headless",
                    "--convert-to",
                    "pdf",
                    "--outdir",
                    str(temp_path),
                    str(docx_path),
                ],
                capture_output=True,
                text=True,
                timeout=LIBREOFFICE_TIMEOUT_SECONDS,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            logger.warning("LibreOffice conversion failed: %s", type(exc).__name__)
            return None

        pdf_path = temp_path / "resume.pdf"

        if result.returncode != 0 or not pdf_path.exists():
            logger.warning(
                "LibreOffice conversion failed: exited with %s",
                result.returncode,
            )
            return None

        return pdf_path.read_bytes()


def _num_pr(paragraph):
    """The paragraph's list setting, set directly or through its style chain."""

    p_pr = paragraph._p.pPr
    if p_pr is not None and p_pr.numPr is not None:
        return p_pr.numPr
    style = paragraph.style
    seen = set()
    # A damaged file can base a style on itself, so stop at a repeat.
    while style is not None and style.style_id not in seen:
        seen.add(style.style_id)
        style_p_pr = style.element.pPr
        if style_p_pr is not None and style_p_pr.numPr is not None:
            return style_p_pr.numPr
        style = style.base_style
    return None


def _is_bullet_item(paragraph, numbering) -> bool:
    """True for a paragraph in a Word bulleted list.

    paragraph.text leaves out the list marker, because Word draws it from the
    numbering definitions. Numbered lists are not bullets and stay as is.
    """

    num_pr = _num_pr(paragraph)
    if num_pr is None or numbering is None or num_pr.numId is None:
        return False
    num_id = num_pr.numId.val
    # numId 0 turns off a list the style would otherwise apply.
    if not num_id:
        return False
    level = num_pr.ilvl.val if num_pr.ilvl is not None else 0
    abstract_ids = numbering.xpath(
        f'w:num[@w:numId="{num_id}"]/w:abstractNumId/@w:val'
    )
    if not abstract_ids:
        return False
    formats = numbering.xpath(
        f'w:abstractNum[@w:abstractNumId="{abstract_ids[0]}"]'
        f'/w:lvl[@w:ilvl="{level}"]/w:numFmt/@w:val'
    )
    return bool(formats) and formats[0] == "bullet"


def _docx_paragraph_lines(document) -> list[str]:
    """Paragraph text, with a bullet character on Word list bullets (FR-8)."""

    try:
        numbering = document.part.numbering_part.element
    except (KeyError, NotImplementedError):
        numbering = None

    lines = []
    for paragraph in document.paragraphs:
        text = paragraph.text
        stripped = text.lstrip()
        # Some people type their own marker inside a list. Keep just that one.
        if stripped and stripped[0] not in BULLET_STARTS:
            try:
                is_bullet = _is_bullet_item(paragraph, numbering)
            except Exception:
                # Markers are cosmetic. Bad numbering must not reject the file.
                is_bullet = False
            if is_bullet:
                text = f"\u2022 {stripped}"
        lines.append(text)
    return lines


def _docx_metadata(document) -> dict:
    """Structural checks python-docx can do without LibreOffice."""

    metadata = _empty_metadata()
    metadata["has_tables"] = bool(document.tables)
    metadata["has_images"] = bool(document.inline_shapes)

    for section in document.sections:
        header = section.header
        footer = section.footer

        header_text = "\n".join(paragraph.text for paragraph in header.paragraphs)
        footer_text = "\n".join(paragraph.text for paragraph in footer.paragraphs)

        if header_text.strip() or footer_text.strip():
            metadata["has_header_footer_text"] = True

        header_has_images = any(
            rel.reltype.endswith("/image") for rel in header.part.rels.values()
        )
        footer_has_images = any(
            rel.reltype.endswith("/image") for rel in footer.part.rels.values()
        )

        if header_has_images or footer_has_images:
            metadata["has_header_footer_images"] = True

        # Word's own column setting, e.g. <w:cols w:num="2"/>.
        cols = section._sectPr.find(qn("w:cols"))
        if cols is not None and int(cols.get(qn("w:num"), "1")) > 1:
            metadata["has_multiple_columns"] = True

    return metadata


def _safe_pdf_layout(pdf_bytes: bytes) -> dict:
    """Layout metadata, or an empty dict if the layout inspection fails."""

    try:
        return _inspect_pdf_layout(pdf_bytes)
    except Exception as exc:
        logger.warning("PDF layout check skipped: %s", type(exc).__name__)
        return {}


def extract_document(data: bytes, filename: str) -> tuple[str, dict]:
    """Return extracted text and structural metadata for a PDF or DOCX.

    Text extraction errors reject the file. Layout checks are best effort, so
    a failure there leaves the related metadata at its default and the
    matching ATS rules are skipped.
    """

    extension = filename.lower().rsplit(".", 1)[-1] if "." in filename else ""

    if extension not in {"pdf", "docx"}:
        raise ValueError("Only PDF and DOCX files are supported.")

    if not data:
        raise ValueError("The uploaded file is empty.")

    try:
        if extension == "pdf":
            if not data.startswith(b"%PDF-"):
                raise ValueError("Invalid PDF file.")

            with pdfplumber.open(io.BytesIO(data)) as pdf:
                text = "\n".join(_page_text(page) for page in pdf.pages)
                page_count = len(pdf.pages)

            metadata = _empty_metadata()
            metadata["page_count"] = page_count
            metadata.update(_safe_pdf_layout(data))

        else:
            if not zipfile.is_zipfile(io.BytesIO(data)):
                raise ValueError("Invalid DOCX file.")

            document = Document(io.BytesIO(data))

            parts = _docx_paragraph_lines(document)

            for table in document.tables:
                for row in table.rows:
                    parts.append(" ".join(cell.text for cell in row.cells))

            text = "\n".join(parts)

            try:
                metadata = _docx_metadata(document)
            except Exception as exc:
                logger.warning("DOCX structure check skipped: %s", type(exc).__name__)
                metadata = _empty_metadata()

    except ValueError:
        raise
    except Exception as exc:
        raise ValueError("Unable to read the uploaded resume.") from exc

    text = text.strip()

    if not text:
        raise ValueError(
            "No readable text was found. Image-only resumes are not supported."
        )

    if extension == "docx":
        # Page count and rendered layout need LibreOffice. Run it only after
        # the text is known to be usable.
        layout_pdf = convert_docx_to_pdf(data)
        layout = _safe_pdf_layout(layout_pdf) if layout_pdf else {}

        metadata["page_count"] = layout.get("page_count")
        for key in ("has_multiple_columns", "has_tables", "has_images"):
            metadata[key] = metadata[key] or layout.get(key, False)
        # Header and footer findings come from the DOCX parts, which are
        # exact. The rendered PDF cannot tell a header from body text.

    metadata["has_unusual_symbols"] = has_unusual_symbols(text)
    return text, metadata


def split_sections(text: str) -> dict[str, str]:
    """Split resume text into standard sections by recognizing headings."""

    lookup = {
        alias: name
        for name, aliases in SECTION_ALIASES.items()
        for alias in aliases
    }

    aliases = sorted(lookup.keys(), key=len, reverse=True)

    sections: dict[str, list[str]] = {"contact": []}
    current = "contact"

    for line in text.splitlines():
        remaining = line.strip()

        # A whole-line heading such as "Relevant Skills".
        heading = heading_section(remaining)
        if heading is not None:
            current = heading
            sections.setdefault(current, [])
            continue

        # Recognize headings at the beginning of a line.
        while remaining:
            heading_found = False

            for alias in aliases:
                pattern = (
                    r"^" + re.escape(alias)
                    + r"(?=$|[\s:])"
                )

                match = re.match(pattern, remaining, re.IGNORECASE)

                if match:
                    current = lookup[alias]
                    sections.setdefault(current, [])

                    remaining = remaining[match.end():].strip()

                    # Remove a repeated heading if present.
                    heading_found = True
                    break

            if not heading_found:
                break

        if remaining:
            sections.setdefault(current, []).append(remaining)

    return {
        name: "\n".join(lines).strip()
        for name, lines in sections.items()
    }
