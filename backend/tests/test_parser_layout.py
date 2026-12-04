"""Layout metadata and fallbacks in services/parser.py (FR-6, FR-9, NFR-4)."""

import subprocess
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace

import pytest
from docx import Document
from docx.enum.style import WD_STYLE_TYPE
from docx.oxml import OxmlElement
from docx.oxml.ns import qn

from app.schemas import SuggestionDraft
from app.services import ats_scorer, parser, reviser

PAGE_WIDTH = 612
PAGE_HEIGHT = 792

BULLET = (
    "Built and maintained internal services in Python and SQL for reporting"
    " across five teams"
)


def make_pdf(pages: list[list[tuple[float, float, str]]]) -> bytes:
    """Build a minimal Letter-size PDF. Each item is (x, y, text), y from the bottom."""

    objects: list[bytes] = []

    def add(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog = add(b"")
    pages_id = add(b"")
    font = add(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")

    page_ids = []
    for items in pages:
        stream = b"".join(
            b"BT /F1 10 Tf %.1f %.1f Td (%s) Tj ET\n"
            % (x, y, text.replace("(", r"\(").replace(")", r"\)").encode())
            for x, y, text in items
        )
        content = add(b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream))
        page_ids.append(
            add(
                b"<< /Type /Page /Parent %d 0 R /MediaBox [0 0 %d %d]"
                b" /Resources << /Font << /F1 %d 0 R >> >> /Contents %d 0 R >>"
                % (pages_id, PAGE_WIDTH, PAGE_HEIGHT, font, content)
            )
        )

    kids = b" ".join(b"%d 0 R" % page_id for page_id in page_ids)
    objects[catalog - 1] = b"<< /Type /Catalog /Pages %d 0 R >>" % pages_id
    objects[pages_id - 1] = b"<< /Type /Pages /Kids [%s] /Count %d >>" % (kids, len(page_ids))

    out = BytesIO()
    out.write(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(out.tell())
        out.write(b"%d 0 obj\n%s\nendobj\n" % (number, body))

    xref = out.tell()
    out.write(b"xref\n0 %d\n0000000000 65535 f \n" % (len(objects) + 1))
    for offset in offsets:
        out.write(b"%010d 00000 n \n" % offset)
    out.write(
        b"trailer\n<< /Size %d /Root %d 0 R >>\nstartxref\n%d\n%%%%EOF\n"
        % (len(objects) + 1, catalog, xref)
    )
    return out.getvalue()


def single_column_page() -> list[tuple[float, float, str]]:
    """A standard resume page: name on top, job titles with right-aligned dates."""

    items = [(260, 750, "Jane Doe")]
    y = 720
    for job in range(4):
        items.append((72, y, f"Software Engineer, Company {job}"))
        items.append((460, y, "Jan 2020 - Present"))
        y -= 14
        for _ in range(3):
            items.append((72, y, BULLET))
            y -= 14
        y -= 10
    return items


def two_column_page() -> list[tuple[float, float, str]]:
    items = [(260, 750, "Jane Doe")]
    for row in range(20):
        y = 700 - row * 14
        items.append((72, y, "Python SQL Docker"))
        items.append((320, y, "Led migration of reporting jobs to Airflow"))
    return items


def test_right_aligned_dates_are_not_multi_column():
    metadata = parser._inspect_pdf_layout(make_pdf([single_column_page()]))

    assert metadata["page_count"] == 1
    assert metadata["has_multiple_columns"] is False


def test_two_column_layout_is_detected():
    metadata = parser._inspect_pdf_layout(make_pdf([two_column_page()]))

    assert metadata["has_multiple_columns"] is True


def test_name_at_top_of_one_page_is_not_header_text():
    metadata = parser._inspect_pdf_layout(make_pdf([single_column_page()]))

    assert metadata["has_header_footer_text"] is False


def test_text_repeated_at_top_of_every_page_is_header_text():
    header = (72, 770, "Jane Doe Resume")
    pdf = make_pdf(
        [
            [header, (72, 400, "Experience")],
            [header, (72, 400, "Education")],
        ]
    )

    metadata = parser._inspect_pdf_layout(pdf)

    assert metadata["page_count"] == 2
    assert metadata["has_header_footer_text"] is True


def test_page_numbers_in_footer_match_across_pages():
    pdf = make_pdf(
        [
            [(72, 400, "Experience"), (280, 20, "Page 1 of 2")],
            [(72, 400, "Education"), (280, 20, "Page 2 of 2")],
        ]
    )

    assert parser._inspect_pdf_layout(pdf)["has_header_footer_text"] is True


def test_different_text_at_top_of_each_page_is_not_header_text():
    pdf = make_pdf(
        [
            [(72, 770, "Jane Doe"), (72, 400, "Experience")],
            [(72, 770, "Education"), (72, 400, "Skills")],
        ]
    )

    assert parser._inspect_pdf_layout(pdf)["has_header_footer_text"] is False


def test_pdf_upload_survives_layout_inspection_failure(monkeypatch):
    def broken(_):
        raise RuntimeError("table finder crashed")

    monkeypatch.setattr(parser, "_inspect_pdf_layout", broken)

    text, metadata = parser.extract_document(
        make_pdf([single_column_page()]), "resume.pdf"
    )

    assert "Jane Doe" in text
    assert metadata["page_count"] == 1
    assert metadata["has_multiple_columns"] is False


def simple_docx() -> bytes:
    document = Document()
    document.add_paragraph("Jane Doe")
    document.add_paragraph("jane@example.com")
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_docx_upload_works_without_libreoffice(monkeypatch):
    monkeypatch.setattr(
        parser,
        "get_settings",
        lambda: SimpleNamespace(libreoffice_path="/nonexistent/soffice"),
    )

    text, metadata = parser.extract_document(simple_docx(), "resume.docx")

    assert "Jane Doe" in text
    assert metadata["page_count"] is None


def test_docx_upload_works_when_libreoffice_times_out(monkeypatch):
    def timeout(*args, **kwargs):
        raise subprocess.TimeoutExpired(cmd="soffice", timeout=30)

    monkeypatch.setattr(parser.subprocess, "run", timeout)

    text, metadata = parser.extract_document(simple_docx(), "resume.docx")

    assert "Jane Doe" in text
    assert metadata["page_count"] is None


def test_docx_upload_works_when_libreoffice_fails(monkeypatch):
    monkeypatch.setattr(
        parser.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(returncode=1),
    )

    _, metadata = parser.extract_document(simple_docx(), "resume.docx")

    assert metadata["page_count"] is None


def test_docx_without_page_count_skips_page_rule():
    sections = {
        "contact": "jane@example.com",
        "experience": "Engineer",
        "education": "BS",
        "skills": "Python",
    }

    score, issues = ats_scorer.score(sections, {"page_count": None})

    assert score == 100
    assert issues == []


def test_docx_column_setting_is_detected_without_libreoffice(monkeypatch):
    monkeypatch.setattr(parser, "convert_docx_to_pdf", lambda _: None)

    document = Document()
    document.add_paragraph("Jane Doe")
    sect_pr = document.sections[0]._sectPr
    cols = sect_pr.find(qn("w:cols"))
    if cols is None:
        cols = OxmlElement("w:cols")
        sect_pr.append(cols)
    cols.set(qn("w:num"), "2")

    buffer = BytesIO()
    document.save(buffer)

    _, metadata = parser.extract_document(buffer.getvalue(), "resume.docx")

    assert metadata["has_multiple_columns"] is True


def test_docx_header_footer_comes_from_docx_parts_not_rendered_pdf(monkeypatch):
    monkeypatch.setattr(parser, "convert_docx_to_pdf", lambda _: b"pdf")
    monkeypatch.setattr(
        parser,
        "_inspect_pdf_layout",
        lambda _: {
            "page_count": 1,
            "has_header_footer_text": True,
            "has_header_footer_images": True,
        },
    )

    _, metadata = parser.extract_document(simple_docx(), "resume.docx")

    assert metadata["page_count"] == 1
    assert metadata["has_header_footer_text"] is False
    assert metadata["has_header_footer_images"] is False


def test_docx_upload_survives_bad_column_setting(monkeypatch):
    monkeypatch.setattr(parser, "convert_docx_to_pdf", lambda _: None)

    document = Document()
    document.add_paragraph("Jane Doe")
    cols = document.sections[0]._sectPr.find(qn("w:cols"))
    cols.set(qn("w:num"), "two")

    buffer = BytesIO()
    document.save(buffer)

    text, _ = parser.extract_document(buffer.getvalue(), "resume.docx")

    assert "Jane Doe" in text


def list_docx(turn_off_second_bullet: bool = False) -> bytes:
    document = Document()
    document.add_paragraph("Experience")
    document.add_paragraph("Software Intern | Acme Corp | 2023 - 2024")
    document.add_paragraph("Built a REST API in Python", style="List Bullet")
    second = document.add_paragraph("Cut test time by 40%", style="List Bullet")
    document.add_paragraph("Ranked first of 30 teams", style="List Number")
    if turn_off_second_bullet:
        # A direct numId of 0 removes the list the style applies.
        num_pr = second._p.get_or_add_pPr().get_or_add_numPr()
        num_pr.get_or_add_numId().val = 0
    buffer = BytesIO()
    document.save(buffer)
    return buffer.getvalue()


def test_docx_list_bullets_keep_a_bullet_marker(monkeypatch):
    monkeypatch.setattr(parser, "convert_docx_to_pdf", lambda _: None)

    text, metadata = parser.extract_document(list_docx(), "resume.docx")

    assert text.splitlines() == [
        "Experience",
        "Software Intern | Acme Corp | 2023 - 2024",
        "• Built a REST API in Python",
        "• Cut test time by 40%",
        "Ranked first of 30 teams",
    ]
    assert metadata["has_unusual_symbols"] is False


def test_docx_list_turned_off_on_a_paragraph_gets_no_bullet(monkeypatch):
    monkeypatch.setattr(parser, "convert_docx_to_pdf", lambda _: None)

    text, _ = parser.extract_document(
        list_docx(turn_off_second_bullet=True), "resume.docx"
    )

    assert "• Built a REST API in Python" in text.splitlines()
    assert "Cut test time by 40%" in text.splitlines()


def test_docx_list_item_with_typed_marker_gets_no_second_marker(monkeypatch):
    monkeypatch.setattr(parser, "convert_docx_to_pdf", lambda _: None)
    document = Document()
    document.add_paragraph("- Built a REST API", style="List Bullet")
    buffer = BytesIO()
    document.save(buffer)

    text, _ = parser.extract_document(buffer.getvalue(), "resume.docx")

    assert text == "- Built a REST API"


def test_docx_style_based_on_itself_does_not_hang(monkeypatch):
    monkeypatch.setattr(parser, "convert_docx_to_pdf", lambda _: None)
    document = Document()
    style = document.styles.add_style("Looped", WD_STYLE_TYPE.PARAGRAPH)
    based_on = OxmlElement("w:basedOn")
    based_on.set(qn("w:val"), style.style_id)
    style.element.append(based_on)
    document.add_paragraph("Built a REST API", style="Looped")
    buffer = BytesIO()
    document.save(buffer)

    text, _ = parser.extract_document(buffer.getvalue(), "resume.docx")

    assert text == "Built a REST API"


def test_docx_bad_list_numbering_still_parses(monkeypatch):
    monkeypatch.setattr(parser, "convert_docx_to_pdf", lambda _: None)
    document = Document()
    paragraph = document.add_paragraph("Built a REST API", style="List Bullet")
    num_id = paragraph._p.get_or_add_pPr().get_or_add_numPr().get_or_add_numId()
    num_id.set(qn("w:val"), "x")
    buffer = BytesIO()
    document.save(buffer)

    text, _ = parser.extract_document(buffer.getvalue(), "resume.docx")

    assert text == "Built a REST API"


def test_docx_bullet_markers_do_not_change_ats_score(monkeypatch):
    monkeypatch.setattr(parser, "convert_docx_to_pdf", lambda _: None)

    text, metadata = parser.extract_document(list_docx(), "resume.docx")
    plain = text.replace("• ", "")

    assert ats_scorer.score(parser.split_sections(text), metadata) == (
        ats_scorer.score(parser.split_sections(plain), metadata)
    )


def test_docx_without_lists_has_no_bullets(monkeypatch):
    monkeypatch.setattr(parser, "convert_docx_to_pdf", lambda _: None)

    text, _ = parser.extract_document(simple_docx(), "resume.docx")

    assert "•" not in text


FIXTURES = Path(__file__).parent / "fixtures"

# Wide enough that the next line's first word would not have fit after it.
FULL_LINE = (
    "\x7f Deployed a full-stack travel-planning application for a team of four engineers"
    " and moved its stack to AWS"
)


def pdf_text(items: list[tuple[float, float, str]]) -> tuple[str, dict]:
    return parser.extract_document(make_pdf([items]), "resume.pdf")


def test_cid_127_bullets_and_wrapped_lines_are_cleaned():
    text, metadata = parser.extract_document(
        (FIXTURES / "resume_cid_bullets.pdf").read_bytes(), "resume.pdf"
    )

    assert "(cid:" not in text
    assert metadata["has_unusual_symbols"] is False
    assert (
        "• Deployed a full-stack travel-planning application for a team of four"
        " engineers and moved its stack to AWS EC2 using Docker, cutting release time"
        " from two days to three hours."
    ) in text.splitlines()
    # A full bullet line followed by a job line stays two lines.
    assert "Sample Corp | Software Intern 2021 - 2022" in text.splitlines()

    sections = parser.split_sections(text)
    assert sections["experience"].startswith("Example Labs | Software Engineer 2023 - Present")
    assert sections["skills"] == "Python, SQL, Docker, AWS, React"


def test_wrapped_bullet_can_be_rewritten_whole():
    text, _ = parser.extract_document(
        (FIXTURES / "resume_cid_bullets.pdf").read_bytes(), "resume.pdf"
    )
    original = "Deployed a full-stack travel-planning application for a team of four engineers"
    original += " and moved its stack to AWS EC2 using Docker, cutting release time"
    original += " from two days to three hours."
    draft = SuggestionDraft(
        section="experience",
        original=original,
        revised="Shipped a travel-planning app to AWS EC2 with Docker, cutting release time"
        " from two days to three hours.",
        reason="Shorter.",
    )

    kept = reviser.prepare([draft], text, parser.split_sections(text), [])

    assert [s.original for s in kept] == [original]


def test_unknown_cid_token_is_an_unusual_symbol():
    text, metadata = pdf_text([(72, 700, "Experience"), (72, 686, "\x01 Built APIs in Python")])

    assert "(cid:1) Built APIs in Python" in text
    assert metadata["has_unusual_symbols"] is True
    _, issues = ats_scorer.score(parser.split_sections(text), metadata)
    assert "unusual_symbols" in {issue.rule for issue in issues}


def test_has_unusual_symbols_flags_cid_tokens():
    assert parser.has_unusual_symbols("Built APIs (cid:3) in Python") is True
    assert parser.has_unusual_symbols("• Built APIs in Python") is False


def test_job_line_after_full_line_is_not_joined():
    text, _ = pdf_text([(72, 700, FULL_LINE), (72, 686, "Sample Corp | Software Intern")])

    assert text.splitlines()[1] == "Sample Corp | Software Intern"


def test_heading_after_full_line_is_not_joined():
    text, _ = pdf_text([(72, 700, FULL_LINE), (72, 686, "Skills")])

    assert text.splitlines()[1] == "Skills"


def test_line_after_full_stop_is_not_joined():
    text, _ = pdf_text([(72, 700, FULL_LINE + "."), (82, 686, "EC2 using Docker")])

    assert text.splitlines()[1] == "EC2 using Docker"


def test_line_after_short_line_is_not_joined():
    text, _ = pdf_text(
        [
            (72, 714, FULL_LINE),
            (72, 700, "\x7f Built APIs"),
            (82, 686, "Python and SQL"),
        ]
    )

    assert text.splitlines()[1:] == ["• Built APIs", "Python and SQL"]


def test_line_left_of_the_bullet_text_is_not_joined():
    text, _ = pdf_text([(82, 700, FULL_LINE), (72, 686, "Remote team lead")])

    assert text.splitlines()[1] == "Remote team lead"


def test_line_after_a_blank_gap_is_not_joined():
    text, _ = pdf_text([(72, 700, FULL_LINE), (82, 660, "EC2 using Docker")])

    assert text.splitlines()[1] == "EC2 using Docker"


def test_line_after_right_aligned_date_is_not_joined():
    text, _ = pdf_text(
        [
            (72, 714, FULL_LINE),
            (72, 700, "Example Labs"),
            (435, 700, "Remote, United States"),
            (72, 686, "Software Engineer"),
        ]
    )

    assert text.splitlines()[-1] == "Software Engineer"


def test_longest_line_on_a_short_page_is_not_wrapped():
    text, _ = pdf_text(
        [
            (72, 700, "AWS Certified Solutions Architect Associate"),
            (72, 686, "Google Data Analytics Certificate"),
        ]
    )

    assert text.splitlines() == [
        "AWS Certified Solutions Architect Associate",
        "Google Data Analytics Certificate",
    ]


def test_bullet_with_unknown_cid_glyph_is_not_joined():
    text, _ = pdf_text([(72, 700, FULL_LINE), (72, 686, "\x01 Wrote integration tests")])

    assert text.splitlines()[1] == "(cid:1) Wrote integration tests"


def test_word_split_at_its_hyphen_rejoins_without_a_space():
    text, _ = pdf_text(
        [(72, 700, FULL_LINE + " full-"), (82, 686, "stack services in Python")]
    )

    assert text.endswith("AWS full-stack services in Python")


def test_heading_left_of_the_body_does_not_hide_a_wrapped_line():
    # The heading sits left of the body text. Mirroring the heading's margin
    # would put the right edge past where the bullet line ran out of room.
    text, _ = pdf_text(
        [(30, 728, "EXPERIENCE"), (72, 714, FULL_LINE), (82, 700, "using JWT and bcrypt.")]
    )

    assert text.splitlines()[1].endswith("moved its stack to AWS using JWT and bcrypt.")


@pytest.mark.parametrize(
    ("starts", "ends", "edge"),
    [
        # Body at 72, heading at 30: mirror the body, not the heading.
        ([30, 72, 72, 82], [100, 500, 540, 400], 540),
        # Mostly bullets at 82, but a line reaches 545: no line runs past the edge.
        ([60, 82, 82, 82], [545, 400, 410, 420], 545),
        # Never past the mirror of the leftmost line.
        ([72, 72, 72], [560, 300, 300], 540),
    ],
)
def test_right_edge(starts, ends, edge):
    lines = [{"x0": x0, "x1": x1} for x0, x1 in zip(starts, ends, strict=True)]

    assert parser._right_edge(PAGE_WIDTH, lines) == edge
