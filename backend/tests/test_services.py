import base64
from io import BytesIO

import numpy as np
import pytest
from docx import Document

from app.schemas import JobRequirements, Suggestion, SuggestionDraft
from app.services import ats_scorer, grounding, match_scorer, parser, semantic_scorer

RESUME = """Jane Doe
jane@example.com

Experience
Software Intern at Acme
- Built REST APIs in Python and PostgreSQL

Education
B.S. Computer Science

Skills
Python, JS, SQL
"""


def valid_sections():
    """Return a resume with all required sections and contact information."""
    return {
        "contact": "Jane Doe, jane@example.com",
        "experience": "Software Engineer at Acme",
        "education": "B.S. Computer Science",
        "skills": "Python, JavaScript, SQL",
    }


def test_split_sections():
    sections = parser.split_sections(RESUME)
    assert "jane@example.com" in sections["contact"]
    assert "REST APIs" in sections["experience"]
    assert "Python" in sections["skills"]


@pytest.mark.parametrize(
    ("line", "section"),
    [
        ("Skills", "skills"),
        ("Technical Skills:", "skills"),
        ("RELEVANT SKILLS", "skills"),
        ("Relevant Skills", "skills"),
        ("SELECTED TECHNICAL PROJECTS", "projects"),
        ("Leadership & Volunteer Experience", "experience"),
        ("CAREER SUMMARY", "summary"),
        ("HANDS-ON PROJECTS", "projects"),
        # Sentences, lowercase phrases and long lines are not headings.
        ("Built strong communication skills", None),
        ("python and sql skills", None),
        ("FIVE KEY CROSS TEAM PROJECTS", None),
        ("Manager, Customer Experience", None),
        ("2024 Capstone Projects", None),
        ("Skills: Python, SQL", None),
        ("", None),
    ],
)
def test_heading_section(line, section):
    assert parser.heading_section(line) == section


def test_split_sections_reads_qualified_headings():
    text = (
        "Jane Doe\nPROFILE\nBackend developer.\nRELEVANT SKILLS\nPython, SQL\n"
        "WORK EXPERIENCE\nAcme | Engineer 2023 - Present\n"
        "SELECTED TECHNICAL PROJECTS\nVoyaGo | Team Project\nEDUCATION\nB.S. CS"
    )

    sections = parser.split_sections(text)

    assert sections["summary"] == "Backend developer."
    assert sections["skills"] == "Python, SQL"
    assert sections["experience"] == "Acme | Engineer 2023 - Present"
    assert sections["projects"] == "VoyaGo | Team Project"
    assert sections["education"] == "B.S. CS"


def test_ats_score_is_deterministic_and_flags_missing():
    sections = parser.split_sections(RESUME)
    s1, issues1 = ats_scorer.score(sections)
    s2, _ = ats_scorer.score(sections)

    assert s1 == s2 == 100
    assert issues1 == []

    score, issues = ats_scorer.score({"contact": "x"})

    assert score == 45
    assert {i.rule for i in issues} == {
        "missing_experience",
        "missing_education",
        "missing_skills",
        "missing_contact_info",
    }


def test_missing_contact_info_rule():
    sections = valid_sections()
    sections["contact"] = "Jane Doe"

    score, issues = ats_scorer.score(sections)

    assert score == 90
    assert "missing_contact_info" in {issue.rule for issue in issues}


def test_contact_info_rule_accepts_email_or_phone():
    sections = valid_sections()
    sections["contact"] = "Jane Doe, 555-123-4567"

    _, issues = ats_scorer.score(sections)

    assert "missing_contact_info" not in {issue.rule for issue in issues}


def test_contact_info_rule_ignores_date_ranges():
    sections = valid_sections()
    sections["contact"] = "Jane Doe"
    sections["experience"] = "Engineer, Acme 2019-2023\nAnalyst 2015 2016 2018"

    _, issues = ats_scorer.score(sections)

    assert "missing_contact_info" in {issue.rule for issue in issues}


def test_contact_info_rule_accepts_common_phone_formats():
    for phone in [
        "(555) 123-4567",
        "+44 20 7946 0958",
        "555.123.4567",
        "555-123-4567 555-987-6543",
        "Raleigh NC 27601-1234 555-123-4567",
    ]:
        sections = valid_sections()
        sections["contact"] = f"Jane Doe {phone}"

        _, issues = ats_scorer.score(sections)

        assert "missing_contact_info" not in {issue.rule for issue in issues}, phone


def test_multi_column_layout_rule():
    score, issues = ats_scorer.score(
        valid_sections(),
        {"has_multiple_columns": True},
    )

    assert score == 90
    assert "multi_column_layout" in {issue.rule for issue in issues}


def test_tables_rule():
    score, issues = ats_scorer.score(
        valid_sections(),
        {"has_tables": True},
    )

    assert score == 90
    assert "tables" in {issue.rule for issue in issues}


def test_header_footer_content_rule():
    score, issues = ats_scorer.score(
        valid_sections(),
        {"has_header_footer_text": True},
    )

    assert score == 95
    assert "header_footer_content" in {issue.rule for issue in issues}


def test_header_footer_images_rule():
    score, issues = ats_scorer.score(
        valid_sections(),
        {"has_header_footer_images": True},
    )

    assert score == 95
    assert "header_footer_content" in {issue.rule for issue in issues}


def test_too_many_pages_rule():
    score, issues = ats_scorer.score(
        valid_sections(),
        {"page_count": 3},
    )

    assert score == 95
    assert "too_many_pages" in {issue.rule for issue in issues}


def test_two_pages_does_not_trigger_page_rule():
    score, issues = ats_scorer.score(
        valid_sections(),
        {"page_count": 2},
    )

    assert score == 100
    assert "too_many_pages" not in {issue.rule for issue in issues}


def test_mixed_date_formats_rule():
    sections = valid_sections()
    sections["experience"] = (
        "Software Engineer, Jan 2022 - Dec 2023\n"
        "Developer, 01/2020 - 12/2021"
    )

    score, issues = ats_scorer.score(sections)

    assert score == 95
    assert "mixed_date_formats" in {issue.rule for issue in issues}


def test_consistent_date_formats_do_not_trigger_rule():
    sections = valid_sections()
    sections["experience"] = (
        "Software Engineer, Jan 2022 - Dec 2023\n"
        "Developer, Feb 2020 - Dec 2021"
    )

    score, issues = ats_scorer.score(sections)

    assert score == 100
    assert "mixed_date_formats" not in {issue.rule for issue in issues}


def test_unusual_symbols_rule():
    score, issues = ats_scorer.score(
        valid_sections(),
        {"has_unusual_symbols": True},
    )

    assert score == 90
    assert "unusual_symbols" in {issue.rule for issue in issues}


def test_unusual_symbols_detected_from_text():
    sections = valid_sections()
    sections["experience"] = "Software Engineer \ue000 Python"

    score, issues = ats_scorer.score(sections)

    assert score == 90
    assert "unusual_symbols" in {issue.rule for issue in issues}


def test_empty_sections_are_handled():
    score, issues = ats_scorer.score({})

    assert score == 45
    assert {issue.rule for issue in issues} == {
        "missing_experience",
        "missing_education",
        "missing_skills",
        "missing_contact_info",
    }


def test_match_score_uses_synonyms():
    job = JobRequirements(
        job_title="Software Engineer",
        required_skills=["Python", "JavaScript", "Docker"],
        preferred_skills=["PostgreSQL"],
    )
    score, report = match_scorer.score(RESUME, job)
    assert "JavaScript" in report.matched
    assert "Docker" in report.missing
    # R=2/3, P=1, T=0, S=0 -> 100*(0.5*0.667 + 0.2) = 53
    assert score == 53


def test_match_counts_plural_and_singular_as_the_same_term():
    resume = "Built a REST API and a data pipeline. Led code reviews."
    report = match_scorer.keyword_report(resume, ["REST APIs", "data pipelines", "code review"])
    assert report.matched == ["REST APIs", "data pipelines", "code review"]


def test_match_counts_hyphen_and_space_as_the_same():
    report = match_scorer.keyword_report(
        "Strong problem-solving skills. Built real time dashboards.",
        ["problem solving", "real-time"],
    )
    assert report.matched == ["problem solving", "real-time"]


def test_match_plural_rule_keeps_acronyms_and_short_terms_exact():
    report = match_scorer.keyword_report(
        "B.S. in CS. Wrote services in Golang. Deployed with Postgres. Cut the release "
        "window to a day. Fine-tuned two LLMs.",
        ["CSS", "Go", "Postgres", "Windows", "LLM"],
    )
    assert report.matched == ["Postgres", "LLM"]
    assert report.missing == ["CSS", "Go", "Windows"]


def test_grounding_flags_invented_content():
    suggestion = Suggestion(
        section="experience",
        original="Built REST APIs in Python and PostgreSQL",
        revised="Built REST APIs in Python and Kubernetes, cutting latency 40%",
        reason="test",
    )
    out = grounding.flag(suggestion, RESUME, ["Kubernetes", "Python"])

    assert out.flagged
    assert "Adds a number not in your resume: 40%." in out.flag_reasons
    assert "Adds a skill not in your resume: Kubernetes." in out.flag_reasons


def test_grounding_passes_faithful_rewrite():
    suggestion = Suggestion(
        section="experience",
        original="Built REST APIs in Python and PostgreSQL",
        revised="Designed and built REST APIs using Python and PostgreSQL",
        reason="test",
    )
    out = grounding.flag(suggestion, RESUME, ["Python", "PostgreSQL"])

    assert not out.flagged


def test_grounding_ignores_bullet_marker_before_first_word():
    suggestion = SuggestionDraft(
        section="experience",
        original="- Built REST APIs in Python and PostgreSQL",
        revised="- Designed, built, and tested REST APIs using Python and PostgreSQL",
        reason="test",
    )
    out = grounding.flag(suggestion, RESUME, ["Python", "PostgreSQL"])

    assert not out.flagged
    assert out.accepted is None


def test_grounding_flags_new_name_at_bullet_start():
    suggestion = SuggestionDraft(
        section="experience",
        original="- Built REST APIs in Python and PostgreSQL",
        revised="- Kubernetes clusters managed for 3 teams",
        reason="test",
    )
    out = grounding.flag(suggestion, RESUME, ["Python"])

    assert "Adds a name not in your resume: Kubernetes." in out.flag_reasons


def test_grounding_skips_action_verb_at_bullet_start():
    suggestion = SuggestionDraft(
        section="experience",
        original="- Built REST APIs in Python and PostgreSQL",
        revised="- Led REST API work in Python and PostgreSQL",
        reason="test",
    )
    out = grounding.flag(suggestion, RESUME, ["Python", "PostgreSQL"])

    assert not out.flagged


def _rewrite(revised: str) -> SuggestionDraft:
    return SuggestionDraft(
        section="experience",
        original="- Built REST APIs in Python and PostgreSQL",
        revised=revised,
        reason="test",
    )


def test_grounding_ignores_period_after_known_name():
    # Guard: the regex's trailing word boundary already drops the period.
    out = grounding.flag(_rewrite("- Built REST APIs in Python and PostgreSQL."), RESUME, [])

    assert not out.flagged


def test_grounding_matches_sentence_opener_to_lowercase_resume_word():
    resume = "Experience\n- built backend services in Python\n"
    suggestion = SuggestionDraft(
        section="experience",
        original="- built backend services in Python",
        revised="- Backend services built in Python",
        reason="test",
    )

    assert not grounding.flag(suggestion, resume, []).flagged


def test_grounding_flags_name_that_is_only_lowercase_in_resume():
    resume = "Experience\n- Paged on call to react to incidents with my team\n"
    suggestion = SuggestionDraft(
        section="experience",
        original="- Paged on call to react to incidents with my team",
        revised="- Built dashboards in React and shared them on Teams",
        reason="test",
    )
    out = grounding.flag(suggestion, resume, [])

    assert "Adds a name not in your resume: React." in out.flag_reasons
    assert "Adds a name not in your resume: Teams." in out.flag_reasons


def test_grounding_skips_common_word_starting_a_later_sentence():
    out = grounding.flag(
        _rewrite("- Built REST APIs in Python. Tested them with PostgreSQL"), RESUME, []
    )

    assert not out.flagged


def test_grounding_skips_common_summary_opener():
    resume = "Summary\nSoftware engineer building web APIs.\n"
    suggestion = SuggestionDraft(
        section="summary",
        original="Software engineer building web APIs.",
        revised="Backend software engineer building web APIs.",
        reason="test",
    )

    assert not grounding.flag(suggestion, resume, []).flagged


def test_grounding_accepts_plural_and_ful_forms_of_resume_words():
    out = grounding.flag(_rewrite("- Built RESTful APIs in Python and PostgreSQL"), RESUME, [])

    assert not out.flagged


def test_grounding_still_flags_new_names_mid_sentence_and_after_a_period():
    out = grounding.flag(
        _rewrite("- Built REST APIs at Google. Kubernetes ran them in Python"), RESUME, []
    )

    assert "Adds a name not in your resume: Google." in out.flag_reasons
    assert "Adds a name not in your resume: Kubernetes." in out.flag_reasons


def test_grounding_word_forms_do_not_hide_a_different_name():
    # "JSON" is not "JS" plus one of the allowed endings.
    out = grounding.flag(_rewrite("- Built REST APIs in Python returning JSON"), RESUME, [])

    assert "Adds a name not in your resume: JSON." in out.flag_reasons


def test_grounding_flags_number_found_only_inside_a_longer_resume_number():
    resume = "Experience\n- Raised test coverage to 120% in 2023\n"
    suggestion = SuggestionDraft(
        section="experience",
        original="- Raised test coverage to 120% in 2023",
        revised="- Raised test coverage 20% across 3 services in 2023",
        reason="test",
    )
    out = grounding.flag(suggestion, resume, [])

    assert "Adds a number not in your resume: 20%." in out.flag_reasons
    assert "Adds a number not in your resume: 3." in out.flag_reasons
    assert "Adds a number not in your resume: 2023." not in out.flag_reasons


def test_grounding_reads_comma_grouped_number_as_one_number():
    # "2,500,000" must not split into "2,500" and "000", which the resume has.
    resume = "Experience\n- Grew sign-ups to 2,500 users on a $2,000,000 budget\n"
    suggestion = SuggestionDraft(
        section="experience",
        original="- Grew sign-ups to 2,500 users on a $2,000,000 budget",
        revised="- Grew sign-ups to 2,500,000 users on a $2,000,000 budget",
        reason="test",
    )
    out = grounding.flag(suggestion, resume, [])

    assert out.flag_reasons == ["Adds a number not in your resume: 2,500,000."]


def test_grounding_flags_name_found_only_inside_a_longer_resume_word():
    resume = "Experience\n- Built web apps in JavaScript\n"
    suggestion = SuggestionDraft(
        section="experience",
        original="- Built web apps in JavaScript",
        revised="- Built web apps in JavaScript and Java",
        reason="test",
    )
    out = grounding.flag(suggestion, resume, [])

    assert out.flag_reasons == ["Adds a name not in your resume: Java."]


def test_grounding_matches_skills_on_whole_words():
    resume = "Experience\n- Built reporting on PostgreSQL\n"
    suggestion = SuggestionDraft(
        section="experience",
        original="- Built reporting on PostgreSQL",
        revised="- Built good reporting on PostgreSQL using SQL",
        reason="test",
    )
    out = grounding.flag(suggestion, resume, ["SQL", "Go"])

    assert "Adds a skill not in your resume: SQL." in out.flag_reasons
    assert "Adds a skill not in your resume: Go." not in out.flag_reasons


def test_grounding_matches_lowercase_plural_of_a_skill():
    out = grounding.flag(
        _rewrite("- Built REST APIs in Python as microservices with regexes"),
        RESUME,
        ["microservice", "regex"],
    )

    assert "Adds a skill not in your resume: microservice." in out.flag_reasons
    assert "Adds a skill not in your resume: regex." in out.flag_reasons


def test_grounding_plural_in_resume_covers_singular_skill():
    resume = "Experience\n- Split a monolith into microservices\n"
    suggestion = SuggestionDraft(
        section="experience",
        original="- Split a monolith into microservices",
        revised="- Split a monolith into one microservice per team",
        reason="test",
    )

    assert not grounding.flag(suggestion, resume, ["microservice"]).flagged


def test_grounding_plural_rule_skips_short_skills_and_goes():
    # "goes" is not a plural of "Go", and "CS" is not a plural of "C".
    out = grounding.flag(
        _rewrite("- Built REST APIs in Python; work goes out to CS students"),
        RESUME,
        ["Go", "C"],
    )

    assert not any(r.startswith("Adds a skill") for r in out.flag_reasons)


def test_grounding_matches_ize_form_of_a_skill():
    out = grounding.flag(
        _rewrite("- Built REST APIs in Python, dockerized for deploys"), RESUME, ["docker"]
    )

    assert out.flag_reasons == ["Adds a skill not in your resume: docker."]


def test_grounding_ize_form_in_resume_covers_the_skill():
    resume = "Experience\n- Dockerized the Python app\n"
    suggestion = SuggestionDraft(
        section="experience",
        original="- Dockerized the Python app",
        revised="- Deployed the Python app with Docker",
        reason="test",
    )

    assert not grounding.flag(suggestion, resume, ["Docker"]).flagged


def test_grounding_skill_endings_skip_ed_and_ing():
    # "reacted" is not React and "going" is not Go.
    out = grounding.flag(
        _rewrite("- Built REST APIs in Python, reacted fast and kept going"),
        RESUME,
        ["React", "Go"],
    )

    assert not out.flagged


def test_grounding_reports_a_new_skill_once_whatever_its_case():
    out = grounding.flag(
        _rewrite("- Built REST APIs in Python on Kubernetes"), RESUME, ["kubernetes"]
    )

    assert out.flag_reasons == ["Adds a skill not in your resume: kubernetes."]


def test_grounding_does_not_repeat_a_multi_word_skill_as_names():
    out = grounding.flag(
        _rewrite("- Built REST APIs in Python on Google Cloud"), RESUME, ["Google Cloud"]
    )

    assert out.flag_reasons == ["Adds a skill not in your resume: Google Cloud."]


def test_grounding_still_flags_a_skill_word_used_on_its_own():
    out = grounding.flag(
        _rewrite("- Built REST APIs at Google in Python on Google Cloud"), RESUME, ["Google Cloud"]
    )

    assert out.flag_reasons == [
        "Adds a skill not in your resume: Google Cloud.",
        "Adds a name not in your resume: Google.",
    ]


def test_grounding_added_ending_needs_matching_case():
    # "goes" in the resume must not cover "Go" opening a sentence.
    resume = "Experience\n- Shipped a release that goes out weekly\n"
    suggestion = SuggestionDraft(
        section="experience",
        original="- Shipped a release that goes out weekly",
        revised="- Go services shipped a release weekly",
        reason="test",
    )

    out = grounding.flag(suggestion, resume, [])
    assert "Adds a name not in your resume: Go." in out.flag_reasons


def test_grounding_matches_name_with_leading_period():
    resume = "Experience\n- Built web apps on .NET\n"
    suggestion = SuggestionDraft(
        section="experience",
        original="- Built web apps on .NET",
        revised="- Built and tested web apps on .NET",
        reason="test",
    )

    assert not grounding.flag(suggestion, resume, []).flagged


def test_grounding_lowercase_verb_is_not_a_plural_skill():
    out = grounding.flag(
        _rewrite("- Built REST APIs in Python; the service reacts to alerts"), RESUME, ["React"]
    )

    assert not out.flagged


def test_grounding_matches_lowercase_plural_of_a_title_case_skill():
    out = grounding.flag(
        _rewrite("- Built REST APIs in Python as microservices"), RESUME, ["Microservice"]
    )

    assert out.flag_reasons == ["Adds a skill not in your resume: Microservice."]


def test_grounding_verb_skills_need_a_capital():
    out = grounding.flag(
        _rewrite("- Built REST APIs in Python; we react to alerts, excel at uptime and go live"),
        RESUME,
        ["React", "Excel", "Go"],
    )
    assert not out.flagged

    out = grounding.flag(_rewrite("- Built REST APIs in Python and React"), RESUME, ["React"])
    assert out.flag_reasons == ["Adds a skill not in your resume: React."]


def test_grounding_number_word_inside_a_name_is_not_a_number():
    out = grounding.flag(_rewrite("- Built REST APIs in Python and Three.js"), RESUME, [])

    assert out.flag_reasons == ["Adds a name not in your resume: Three.js."]


def test_grounding_magnitude_suffix_ignores_case():
    resume = "Experience\n- Managed a $1.5M budget in Python\n"
    suggestion = SuggestionDraft(
        section="experience",
        original="- Managed a $1.5M budget in Python",
        revised="- Managed a $1.5m budget in Python",
        reason="test",
    )

    assert not grounding.flag(suggestion, resume, []).flagged


def test_grounding_checks_spelled_out_numbers():
    resume = "Experience\n- Built REST APIs in Python for 3 teams and 25 users\n"
    suggestion = SuggestionDraft(
        section="experience",
        original="- Built REST APIs in Python for 3 teams and 25 users",
        revised="- Built REST APIs in Python for three teams, twenty-five users and five offices",
        reason="test",
    )

    assert grounding.flag(suggestion, resume, []).flag_reasons == [
        "Adds a number not in your resume: five.",
    ]


def test_grounding_checks_number_magnitude_suffix():
    resume = "Experience\n- Managed a $1.5M budget in Python\n"
    suggestion = SuggestionDraft(
        section="experience",
        original="- Managed a $1.5M budget in Python",
        revised="- Managed a $1.5B budget in Python, about 1.5 million dollars",
        reason="test",
    )

    assert grounding.flag(suggestion, resume, []).flag_reasons == [
        "Adds a number not in your resume: 1.5B.",
    ]


def test_grounding_flags_names_ending_in_symbols():
    out = grounding.flag(_rewrite("- Built REST APIs in Python, C++ and C#"), RESUME, [])

    assert out.flag_reasons == [
        "Adds a name not in your resume: C#.",
        "Adds a name not in your resume: C++.",
    ]


def test_grounding_flags_names_with_a_lowercase_first_letter():
    out = grounding.flag(_rewrite("- Built REST APIs in Python for iOS and eBay"), RESUME, [])

    assert out.flag_reasons == [
        "Adds a name not in your resume: eBay.",
        "Adds a name not in your resume: iOS.",
    ]


def test_grounding_flags_names_with_accented_letters():
    out = grounding.flag(
        _rewrite("- Built REST APIs in Python at Nestl\u00e9 in Z\u00fcrich"), RESUME, []
    )

    assert out.flag_reasons == [
        "Adds a name not in your resume: Nestl\u00e9.",
        "Adds a name not in your resume: Z\u00fcrich.",
    ]


def test_grounding_reports_leading_period_in_new_name():
    out = grounding.flag(_rewrite("- Built REST APIs in Python on .NET"), RESUME, [])

    assert out.flag_reasons == ["Adds a name not in your resume: .NET."]


def test_grounding_dedups_and_trims_the_skills_list():
    out = grounding.flag(
        _rewrite("- Built REST APIs in Python on Kubernetes"),
        RESUME,
        ["Kubernetes", "kubernetes", " Kubernetes ", ""],
    )

    assert out.flag_reasons == ["Adds a skill not in your resume: Kubernetes."]


def test_grounding_lowercase_verb_skill_after_in_or_using_is_the_skill():
    out = grounding.flag(
        _rewrite("- Built REST APIs in Python, services in go and dashboards using react"),
        RESUME,
        ["Go", "React"],
    )

    assert out.flag_reasons == [
        "Adds a skill not in your resume: Go.",
        "Adds a skill not in your resume: React.",
    ]


def test_grounding_common_word_skills_need_a_capital():
    out = grounding.flag(
        _rewrite(
            "- Built REST APIs in Python for teams across the office, a puppet of none,"
            " in jest, with express approval and swift action"
        ),
        RESUME,
        ["Teams", "Office", "Puppet", "Jest", "Express", "Swift"],
    )

    assert not out.flagged


def test_grounding_non_count_hyphen_compounds_are_not_numbers():
    out = grounding.flag(
        _rewrite("- Built REST APIs in Python with two-factor and 2-way auth, three-tier"),
        RESUME,
        [],
    )
    assert not out.flagged

    out = grounding.flag(_rewrite("- Built REST APIs in Python with 2-Factor auth"), RESUME, [])
    assert not any(r.startswith("Adds a number") for r in out.flag_reasons)

    out = grounding.flag(_rewrite("- Built REST APIs in Python for a five-person team"), RESUME, [])
    assert out.flag_reasons == ["Adds a number not in your resume: five."]


def test_grounding_units_are_not_names():
    out = grounding.flag(_rewrite("- Built REST APIs in Python, logged in kWh and dB"), RESUME, [])

    assert not out.flagged


def test_grounding_flags_single_letter_language_names():
    out = grounding.flag(_rewrite("- Built REST APIs in Python and C"), RESUME, [])
    assert out.flag_reasons == ["Adds a name not in your resume: C."]

    # "A/B tests" is a new claim, but "A" and "B" are not reported as names.
    out = grounding.flag(_rewrite("- Built REST APIs in Python for R&D and A/B tests"), RESUME, [])
    assert out.flag_reasons == ["Adds a skill not in your resume: A/B tests."]


def test_grounding_reports_digit_inside_a_name_once():
    out = grounding.flag(_rewrite("- Built REST APIs in Python on S3"), RESUME, [])
    assert out.flag_reasons == ["Adds a name not in your resume: S3."]

    out = grounding.flag(_rewrite("- Built REST APIs in Python with low p99 latency"), RESUME, [])
    assert out.flag_reasons == ["Adds a number not in your resume: 99."]


def test_grounding_skips_past_tense_sentence_openers():
    for opener in ("Rebuilt", "Overhauled", "Rewrote"):
        out = grounding.flag(_rewrite(f"- {opener} REST APIs in Python"), RESUME, [])
        assert not out.flagged, opener


def test_grounding_flags_names_ending_in_ed_at_sentence_start():
    out = grounding.flag(
        _rewrite("- Alfred and I built REST APIs in Python. Jared reviewed them"), RESUME, []
    )

    assert out.flag_reasons == [
        "Adds a name not in your resume: Alfred.",
        "Adds a name not in your resume: Jared.",
    ]


def test_grounding_empty_revision_is_not_flagged():
    suggestion = SuggestionDraft(
        section="experience",
        original="Built REST APIs",
        revised="",
        reason="test",
    )
    out = grounding.flag(suggestion, RESUME, ["Python"])

    assert not out.flagged
    assert out.flag_reasons == []


def test_extract_document_detects_docx_structure(monkeypatch):
    document = Document()
    document.add_paragraph("Jane Doe")
    document.add_paragraph("jane@example.com")
    document.add_table(rows=1, cols=1).cell(0, 0).text = "Python"

    document.sections[0].header.paragraphs[0].text = "Jane Doe"
    document.sections[0].footer.paragraphs[0].text = "Page 1"

    buffer = BytesIO()
    document.save(buffer)
    data = buffer.getvalue()

    # Keep this test independent of a local LibreOffice installation.
    monkeypatch.setattr(
        parser,
        "convert_docx_to_pdf",
        lambda _: b"mock-pdf",
    )
    monkeypatch.setattr(
        parser,
        "_inspect_pdf_layout",
        lambda _: {
            "page_count": 1,
            "has_multiple_columns": False,
            "has_tables": False,
            "has_header_footer_text": False,
            "has_images": False,
        },
    )

    text, metadata = parser.extract_document(data, "resume.docx")

    assert "Jane Doe" in text
    assert "Python" in text
    assert metadata["has_tables"] is True
    assert metadata["has_header_footer_text"] is True
    assert metadata["page_count"] == 1


def test_extract_document_detects_unusual_symbols():
    assert parser.has_unusual_symbols("Jane Doe � Python")
    assert parser.has_unusual_symbols("Name \ue000")
    assert not parser.has_unusual_symbols("José — Python • SQL")
def test_extract_document_detects_header_image(monkeypatch):
    document = Document()

    document.add_paragraph("Jane Doe")
    document.add_paragraph("jane@example.com")

    # Create a tiny valid PNG image.
    image_data = base64.b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4nGNgYAAAAAMAASsJTYQAAAAASUVORK5CYII="
    )

    document.sections[0].header.paragraphs[0].add_run().add_picture(
        BytesIO(image_data)
    )

    buffer = BytesIO()
    document.save(buffer)

    monkeypatch.setattr(
        parser,
        "convert_docx_to_pdf",
        lambda _: b"mock-pdf",
    )
    monkeypatch.setattr(
        parser,
        "_inspect_pdf_layout",
        lambda _: {
            "page_count": 1,
            "has_multiple_columns": False,
            "has_tables": False,
            "has_header_footer_text": False,
            "has_header_footer_images": False,
            "has_images": False,
        },
    )

    _, metadata = parser.extract_document(
        buffer.getvalue(),
        "resume.docx",
    )

    assert metadata["has_header_footer_images"] is True


def test_pdf_header_footer_image_detection(monkeypatch):
    class FakePage:
        width = 612
        height = 792
        chars = []

        def __init__(self, image):
            self.images = [image]

        def find_tables(self):
            return []

        def extract_words(self):
            return []

    class FakePDF:
        def __init__(self, page):
            self.pages = [page]

        def __enter__(self):
            return self

        def __exit__(self, *args):
            pass

    # Image near the top of the page.
    header_image = {"top": 20, "bottom": 60}

    monkeypatch.setattr(
        parser.pdfplumber,
        "open",
        lambda *args, **kwargs: FakePDF(FakePage(header_image)),
    )

    header_metadata = parser._inspect_pdf_layout(b"fake-pdf")

    assert header_metadata["has_images"] is True
    assert header_metadata["has_header_footer_images"] is True

    # Image in the body should not trigger the header/footer rule.
    body_image = {"top": 300, "bottom": 400}

    monkeypatch.setattr(
        parser.pdfplumber,
        "open",
        lambda *args, **kwargs: FakePDF(FakePage(body_image)),
    )

    body_metadata = parser._inspect_pdf_layout(b"fake-pdf")

    assert body_metadata["has_images"] is True
    assert body_metadata["has_header_footer_images"] is False


class FakeEmbedder:
    """Maps each chunk's first word to a fixed vector and records every call."""

    VECTORS = {"python": [1.0, 0.0], "cooking": [0.0, 1.0], "anti": [-1.0, 0.0]}

    def __init__(self):
        self.calls = []

    def encode(self, texts, normalize_embeddings):
        self.calls.append(texts)
        return np.array([self.VECTORS[t.split()[0].lower()] for t in texts])


def test_semantic_score_identical_meaning_is_one():
    assert semantic_scorer.score(FakeEmbedder(), "Python developer", "Python role") == 1.0


def test_semantic_score_unrelated_is_zero():
    assert semantic_scorer.score(FakeEmbedder(), "Python developer", "Cooking class") == 0.0


def test_semantic_score_clamps_negative_similarity():
    assert semantic_scorer.score(FakeEmbedder(), "Python developer", "Anti python") == 0.0


def test_semantic_score_blank_text_skips_model():
    model = FakeEmbedder()
    assert semantic_scorer.score(model, "   ", "Python role") == 0.0
    assert semantic_scorer.score(model, "Python developer", "") == 0.0
    assert model.calls == []


def test_semantic_score_reads_text_past_model_limit():
    # The second chunk starts after CHUNK_WORDS words. It must still be embedded.
    size = semantic_scorer.CHUNK_WORDS
    resume = " ".join(["python"] * size + ["cooking"] * size)
    model = FakeEmbedder()

    similarity = semantic_scorer.score(model, resume, "cooking")

    assert len(model.calls[0]) == 2
    assert all(len(chunk.split()) <= size for chunk in model.calls[0])
    # Mean of [1, 0] and [0, 1], normalized, against [0, 1].
    assert round(similarity, 3) == 0.707


def test_semantic_model_load_failure_returns_none(monkeypatch):
    import sentence_transformers

    def broken(name):
        raise OSError("offline")

    monkeypatch.setattr(sentence_transformers, "SentenceTransformer", broken)
    assert semantic_scorer.load_model() is None


AUDIT_RESUME = """Sam Lee
sam@example.com

Summary
Computer science student focused on backend web development and data tooling

Experience
Software Intern at Acme
- Built REST endpoints in Python and Flask for an internal inventory tool, and added unit tests

Skills
Python, JavaScript, SQL, PostgreSQL, Flask, Git, HTML, CSS
"""
AUDIT_SKILLS = ["REST APIs", "Python", "Flask", "PostgreSQL"]


def _audit_rewrite(section: str, revised: str, keywords_added=()) -> SuggestionDraft:
    return SuggestionDraft(
        section=section, original="x", revised=revised, reason="test",
        keywords_added=list(keywords_added),
    )


def test_grounding_accepts_close_variant_of_a_resume_term():
    suggestion = _audit_rewrite(
        "experience",
        "- Developed REST APIs using Python and Flask for an internal inventory tool",
        ["REST APIs"],
    )

    assert not grounding.flag(suggestion, AUDIT_RESUME, AUDIT_SKILLS).flagged


def test_grounding_flags_lowercase_skill_claim():
    suggestion = _audit_rewrite(
        "summary",
        "Computer science student specializing in backend development, "
        "building REST APIs and data pipelines",
    )

    out = grounding.flag(suggestion, AUDIT_RESUME, AUDIT_SKILLS)

    assert out.flag_reasons == ["Adds a skill not in your resume: data pipelines."]


def test_grounding_still_flags_a_truly_new_skill():
    suggestion = _audit_rewrite(
        "experience", "- Built REST endpoints in Python and Flask, deployed on Kubernetes"
    )

    out = grounding.flag(suggestion, AUDIT_RESUME, [*AUDIT_SKILLS, "Kubernetes"])
    assert out.flag_reasons == ["Adds a skill not in your resume: Kubernetes."]

    # Not in the job's skills, it is still caught as a new name.
    out = grounding.flag(suggestion, AUDIT_RESUME, AUDIT_SKILLS)
    assert out.flag_reasons == ["Adds a name not in your resume: Kubernetes."]


def test_grounding_variant_does_not_hide_a_different_term():
    suggestion = _audit_rewrite("experience", "- Built GraphQL APIs and REST services in Python")

    out = grounding.flag(suggestion, AUDIT_RESUME, ["GraphQL APIs"])

    assert out.flag_reasons == ["Adds a skill not in your resume: GraphQL APIs."]


def test_grounding_accepts_shared_abbreviations_and_test_wording():
    suggestion = _audit_rewrite(
        "experience", "- Built REST endpoints with Postgres and JS, with unit testing"
    )

    assert not grounding.flag(suggestion, AUDIT_RESUME, ["Postgres", "JS"]).flagged


def test_grounding_checks_terms_the_llm_says_it_added():
    suggestion = _audit_rewrite(
        "experience",
        "- Built REST endpoints in Python and Flask with observability",
        ["observability", "Python", ""],
    )

    out = grounding.flag(suggestion, AUDIT_RESUME, AUDIT_SKILLS)

    assert out.flag_reasons == ["Adds a skill not in your resume: observability."]


def test_grounding_handles_empty_resume_and_odd_skill_text():
    suggestion = _audit_rewrite(
        "experience", "Built 3 tools in C++ (STL) for data pipelines", ["  ", "(", "C++ (STL)"]
    )

    out = grounding.flag(suggestion, "", ["", "C++ (STL)", "[", "*"])

    assert out.flag_reasons == [
        "Adds a number not in your resume: 3.",
        "Adds a skill not in your resume: C++ (STL).",
        "Adds a skill not in your resume: data pipelines.",
    ]


def test_grounding_does_not_repeat_a_claim_term_inside_a_flagged_skill():
    suggestion = _audit_rewrite(
        "experience", "- Built Data Pipelines and a data pipeline monitor in Python"
    )

    out = grounding.flag(suggestion, AUDIT_RESUME, ["Data Pipelines"])

    assert out.flag_reasons == ["Adds a skill not in your resume: Data Pipelines."]


def test_grounding_flags_claim_terms_written_another_way():
    suggestion = _audit_rewrite(
        "experience",
        "- Built REST endpoints in Python with integration testing and real time alerts",
    )

    out = grounding.flag(suggestion, AUDIT_RESUME, AUDIT_SKILLS)

    assert out.flag_reasons == [
        "Adds a skill not in your resume: integration testing.",
        "Adds a skill not in your resume: real time.",
    ]


def test_grounding_reports_each_overlapping_job_skill():
    out = grounding.flag(
        _audit_rewrite("experience", "- Built REST endpoints in Python on Google Cloud"),
        AUDIT_RESUME,
        ["Google", "Google Cloud"],
    )

    assert out.flag_reasons == [
        "Adds a skill not in your resume: Google.",
        "Adds a skill not in your resume: Google Cloud.",
    ]
