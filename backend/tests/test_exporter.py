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
        exporter.build(RESUME, "pdf")


def test_filename_and_media_types():
    assert exporter.filename("txt") == "resume-revised.txt"
    assert exporter.filename("docx") == "resume-revised.docx"
    assert exporter.MEDIA_TYPES["txt"] == "text/plain; charset=utf-8"
    assert exporter.MEDIA_TYPES["docx"].endswith("wordprocessingml.document")
