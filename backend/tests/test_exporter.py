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
