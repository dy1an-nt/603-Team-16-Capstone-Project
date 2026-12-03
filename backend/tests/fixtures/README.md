# Test fixtures

Synthetic or anonymized resumes and job descriptions only. No real personal info.

Naming: `resume_<short-name>.pdf|docx|txt`, `jd_<role>.txt`.

`resume_cid_bullets.pdf` is built with `make_pdf` in `tests/test_parser_layout.py`.
Its bullets are character code 127 in plain Helvetica, which pdfplumber reads as
`(cid:127)`, and one bullet wraps onto a second line.
