"""Export file tests (FR-19). No database."""

import io

import pytest
from docx import Document

from app.services import exporter

RESUME = "Jane Doe\njane@example.com\n\nSkills\nPython, SQL, C++ & Go"


def paragraphs(data: bytes) -> list[str]:
    return [p.text for p in Document(io.BytesIO(data)).paragraphs]


def test_txt_is_utf8_text_unchanged():
    text = RESUME + "\nCafé résumé"

    assert exporter.build(text, "txt").decode("utf-8") == text


def test_docx_has_one_paragraph_per_line():
    assert paragraphs(exporter.build(RESUME, "docx")) == RESUME.split("\n")


def test_docx_normalizes_windows_line_endings():
    assert paragraphs(exporter.build("Jane Doe\r\nSkills\rPython", "docx")) == [
        "Jane Doe",
        "Skills",
        "Python",
    ]


def test_docx_drops_characters_xml_cannot_hold():
    out = paragraphs(exporter.build("Jane\x00 Doe\x0c\nSkills\x07\ufffe\uffff", "docx"))

    assert out == ["Jane Doe", "Skills"]


def test_docx_does_not_carry_template_metadata():
    properties = Document(io.BytesIO(exporter.build(RESUME, "docx"))).core_properties

    assert properties.author == ""
    assert properties.created.year >= 2026


def test_docx_formats_name_headings_and_bullets():
    text = (
        "Jane Doe\n"
        "Experience\n"
        "Engineer at Acme\n"
        "\u2022 Built REST APIs\n"
        "- Wrote tests\n"
        "Skills:\n"
        "Python"
    )
    document = Document(io.BytesIO(exporter.build(text, "docx")))
    by_text = {p.text: p for p in document.paragraphs}

    assert [p.text for p in document.paragraphs] == [
        "Jane Doe", "Experience", "Engineer at Acme", "Built REST APIs", "Wrote tests",
        "Skills:", "Python",
    ]
    assert by_text["Jane Doe"].runs[0].bold
    assert by_text["Experience"].runs[0].bold
    assert by_text["Skills:"].runs[0].bold
    assert by_text["Built REST APIs"].style.name == "List Bullet"
    assert by_text["Wrote tests"].style.name == "List Bullet"
    assert by_text["Python"].style.name == "Normal"


def test_docx_bolds_qualified_headings():
    document = Document(io.BytesIO(exporter.build("Jane Doe\nRelevant Skills\nPython", "docx")))

    assert document.paragraphs[1].runs[0].bold
    assert document.paragraphs[1].runs[0].font.size.pt == 12


def test_docx_leaves_lookalike_lines_plain():
    # A heading word that starts a longer line, and dashes that are not bullets.
    text = "Jane Doe\nExperience at Acme\n-5% costs\n- \n2023 - Present"
    document = Document(io.BytesIO(exporter.build(text, "docx")))

    for paragraph in document.paragraphs[1:]:
        assert paragraph.style.name == "Normal"
        assert not any(run.bold for run in paragraph.runs)
    assert [p.text for p in document.paragraphs] == text.split("\n")


def test_docx_heading_on_first_line_is_not_treated_as_name():
    document = Document(io.BytesIO(exporter.build("Summary\nBuilds APIs.", "docx")))

    assert document.paragraphs[0].runs[0].font.size.pt == 12


def test_docx_accepts_empty_text():
    assert paragraphs(exporter.build("", "docx")) == [""]


def test_unknown_format_is_rejected():
    with pytest.raises(ValueError):
        exporter.build(RESUME, "rtf")


def test_media_types():
    assert exporter.MEDIA_TYPES["txt"] == "text/plain; charset=utf-8"
    assert exporter.MEDIA_TYPES["docx"].endswith("wordprocessingml.document")
    assert exporter.MEDIA_TYPES["pdf"] == "application/pdf"


@pytest.mark.parametrize(
    ("original", "fmt", "expected"),
    [
        ("Jane_Doe_IT_Resume.pdf", "pdf", "Jane_Doe_IT_Resume-revised.pdf"),
        ("Jane Doe Resume.docx", "txt", "Jane Doe Resume-revised.txt"),
        ("jane.doe.v2.pdf", "docx", "jane.doe.v2-revised.docx"),
        ("C:\\Users\\jane\\resume.pdf", "pdf", "resume-revised.pdf"),
        ('bad"name;\x00.pdf', "txt", "bad name-revised.txt"),
        ("", "pdf", "resume-revised.pdf"),
        (None, "txt", "resume-revised.txt"),
        ("...pdf", "txt", "resume-revised.txt"),
    ],
)
def test_filename_keeps_uploaded_name(original, fmt, expected):
    assert exporter.filename(original, fmt) == expected


def test_filename_caps_long_names():
    name = exporter.filename("a" * 300 + ".pdf", "pdf")

    assert name == "a" * exporter.MAX_STEM_LENGTH + "-revised.pdf"


def test_content_disposition_ascii_name():
    assert exporter.content_disposition("Jane-revised.pdf") == (
        'attachment; filename="Jane-revised.pdf"'
    )


def test_content_disposition_keeps_non_ascii_name():
    header = exporter.content_disposition("José Núñez-revised.pdf")

    assert header == (
        'attachment; filename="Jos_ N__ez-revised.pdf"; '
        "filename*=UTF-8''Jos%C3%A9%20N%C3%BA%C3%B1ez-revised.pdf"
    )
    header.encode("latin-1")  # Starlette sends headers as latin-1.


def test_pdf_is_the_docx_converted_by_libreoffice(monkeypatch):
    seen = []

    def convert(data):
        seen.append(data)
        return b"%PDF-1.7 fake"

    monkeypatch.setattr(exporter.parser, "convert_docx_to_pdf", convert)

    assert exporter.build(RESUME, "pdf") == b"%PDF-1.7 fake"
    assert paragraphs(seen[0]) == RESUME.split("\n")


def test_pdf_unavailable_without_libreoffice(monkeypatch):
    monkeypatch.setattr(exporter.parser, "convert_docx_to_pdf", lambda data: None)

    with pytest.raises(exporter.ExportUnavailable):
        exporter.build(RESUME, "pdf")
