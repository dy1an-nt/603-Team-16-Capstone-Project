
"""Analysis endpoint tests against a real PostgreSQL test database."""

import io
import json
import os
from pathlib import Path

import psycopg
import pytest
from docx import Document
from fastapi.testclient import TestClient
from psycopg.conninfo import conninfo_to_dict
from psycopg.rows import dict_row

from app.config import get_settings
from app.db import get_db
from app.main import api, app
from app.repositories import ResumeRepository
from app.services import exporter, llm, semantic_scorer

TEST_DB = os.environ.get("TEST_DATABASE_URL")
SCHEMA = Path(__file__).resolve().parents[2] / "db" / "schema.sql"

pytestmark = pytest.mark.skipif(
    not TEST_DB,
    reason="set TEST_DATABASE_URL to run DB tests",
)

ANN = {"email": "ann@example.com", "password": "correct-horse"}
BOB = {"email": "bob@example.com", "password": "battery-staple"}


def _test_db():
    with psycopg.connect(TEST_DB, row_factory=dict_row) as conn:
        yield conn


@pytest.fixture(scope="module", autouse=True)
def schema():
    if TEST_DB:
        dbname = conninfo_to_dict(TEST_DB).get("dbname", "")
        if not dbname.endswith("_test"):
            pytest.exit(
                f"TEST_DATABASE_URL must name a *_test database, got {dbname!r}"
            )

        with psycopg.connect(TEST_DB) as conn:
            conn.execute(
                "DROP TABLE IF EXISTS revisions, analyses, "
                "job_descriptions, resumes, users"
            )
            conn.execute(SCHEMA.read_text())


@pytest.fixture(autouse=True)
def client(monkeypatch):
    monkeypatch.setattr(
        get_settings(),
        "secret_key",
        "test-secret-at-least-32-bytes-long-0123",
    )

    with psycopg.connect(TEST_DB) as conn:
        conn.execute("TRUNCATE users RESTART IDENTITY CASCADE")

    api.dependency_overrides[get_db] = _test_db
    # Stands in for the embedding model. S is 0 unless a test calls use_semantic.
    api.dependency_overrides[semantic_scorer.get_model] = lambda: object()
    use_semantic(monkeypatch, 0.0)
    yield TestClient(app)
    api.dependency_overrides.clear()


def register(client, credentials=ANN):
    response = client.post("/auth/register", json={**credentials, "privacy_accepted": True})
    assert response.status_code == 201, response.text
    return response.json()


def login(client, credentials=ANN):
    response = client.post("/auth/login", json=credentials)
    assert response.status_code == 200, response.text
    return {
        "Authorization": f"Bearer {response.json()['access_token']}"
    }


def create_resume(user_id: int) -> int:
    with psycopg.connect(TEST_DB, row_factory=dict_row) as conn:
        return ResumeRepository(conn).create(
            user_id=user_id,
            filename="resume.pdf",
            raw_text=(
                "Jane Doe\njane@example.com\n"
                "Experience\nSoftware Engineer\n"
                "Education\nComputer Science\n"
                "Skills\nPython, SQL"
            ),
            sections={
                "contact": "Jane Doe\njane@example.com",
                "experience": "Software Engineer",
                "education": "Computer Science",
                "skills": "Python, SQL",
            },
            parsing_metadata={
                "page_count": 1,
                "has_multiple_columns": False,
                "has_tables": False,
                "has_header_footer_text": False,
                "has_header_footer_images": False,
                "has_unusual_symbols": False,
            },
        )


def analysis_count() -> int:
    with psycopg.connect(TEST_DB) as conn:
        return conn.execute("SELECT count(*) FROM analyses").fetchone()[0]


def test_create_ats_analysis_successfully(client):
    user = register(client)
    resume_id = create_resume(user["id"])

    response = client.post(
        "/analyses",
        headers=login(client),
        json={"resume_id": resume_id},
    )

    assert response.status_code == 201, response.text
    body = response.json()

    assert body["resume_id"] == resume_id
    assert 0 <= body["ats_score"] <= 100
    assert isinstance(body["issues"], list)
    assert body["job_description_id"] is None
    assert body["job_requirements"] is None
    assert body["match_score"] is None
    assert body["keywords"] is None
    assert analysis_count() == 1


def test_create_analysis_rejects_missing_resume(client):
    register(client)

    response = client.post(
        "/analyses",
        headers=login(client),
        json={"resume_id": 999999},
    )

    assert response.status_code == 404
    assert analysis_count() == 0


def test_create_analysis_hides_another_users_resume(client):
    ann = register(client)
    register(client, BOB)
    resume_id = create_resume(ann["id"])

    response = client.post(
        "/analyses",
        headers=login(client, BOB),
        json={"resume_id": resume_id},
    )

    assert response.status_code == 404
    assert analysis_count() == 0


class FakeLLM:
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = 0

    def complete_json(self, system, user, temperature, reasoning_effort):
        self.calls += 1
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


JOB_JSON = json.dumps(
    {
        "job_title": "Software Engineer",
        "required_skills": ["Python", "SQL", "Docker"],
        "preferred_skills": ["AWS"],
        "responsibilities": [],
    }
)


def use_llm(fake):
    api.dependency_overrides[llm.get_llm_client] = lambda: fake
    return fake


def job_description_count() -> int:
    with psycopg.connect(TEST_DB) as conn:
        return conn.execute("SELECT count(*) FROM job_descriptions").fetchone()[0]


def use_semantic(monkeypatch, value: float):
    monkeypatch.setattr(semantic_scorer, "score", lambda model, resume, job: value)


def test_job_description_analysis_returns_match_score(client):
    fake = use_llm(FakeLLM(JOB_JSON))
    user = register(client)
    resume_id = create_resume(user["id"])

    response = client.post(
        "/analyses",
        headers=login(client),
        json={
            "resume_id": resume_id,
            "job_description": "Software Engineer. Python, SQL, Docker.",
        },
    )

    assert response.status_code == 201, response.text
    body = response.json()
    assert fake.calls == 1
    assert body["job_description_id"] is not None
    assert body["job_requirements"]["required_skills"] == ["Python", "SQL", "Docker"]
    assert body["keywords"] == {"matched": ["Python", "SQL"], "missing": ["Docker", "AWS"]}
    # R=2/3, P=0, T=1, S=0 -> 100*(0.5*0.667 + 0.1) = 43
    assert body["match_score"] == 43
    assert job_description_count() == 1
    assert analysis_count() == 1


def test_job_description_analysis_saves_nothing_when_llm_fails(client):
    use_llm(FakeLLM("not json", "still not json"))
    user = register(client)
    resume_id = create_resume(user["id"])

    response = client.post(
        "/analyses",
        headers=login(client),
        json={"resume_id": resume_id, "job_description": "Software Engineer. Python."},
    )

    assert response.status_code == 502
    assert "ATS-only" in response.json()["detail"]
    assert analysis_count() == 0
    assert job_description_count() == 0


def test_job_description_analysis_returns_502_when_call_fails(client):
    use_llm(FakeLLM(llm.LLMError("APITimeoutError")))
    user = register(client)
    resume_id = create_resume(user["id"])

    response = client.post(
        "/analyses",
        headers=login(client),
        json={"resume_id": resume_id, "job_description": "Software Engineer. Python."},
    )

    assert response.status_code == 502
    assert analysis_count() == 0


def test_ats_only_analysis_never_calls_llm(client):
    fake = use_llm(FakeLLM())
    user = register(client)
    resume_id = create_resume(user["id"])

    response = client.post("/analyses", headers=login(client), json={"resume_id": resume_id})

    assert response.status_code == 201
    assert fake.calls == 0


def test_blank_job_description_is_rejected(client):
    fake = use_llm(FakeLLM())
    user = register(client)
    resume_id = create_resume(user["id"])

    response = client.post(
        "/analyses",
        headers=login(client),
        json={"resume_id": resume_id, "job_description": "   "},
    )

    assert response.status_code == 422
    assert fake.calls == 0
    assert analysis_count() == 0


def test_job_description_analysis_hides_another_users_resume(client):
    fake = use_llm(FakeLLM(JOB_JSON))
    ann = register(client)
    register(client, BOB)
    resume_id = create_resume(ann["id"])

    response = client.post(
        "/analyses",
        headers=login(client, BOB),
        json={"resume_id": resume_id, "job_description": "Software Engineer. Python."},
    )

    assert response.status_code == 404
    assert fake.calls == 0
    assert job_description_count() == 0


def test_create_analysis_requires_authentication(client):
    response = client.post(
        "/analyses",
        json={"resume_id": 1},
    )

    assert response.status_code == 401
    assert analysis_count() == 0


def test_job_description_analysis_adds_semantic_score(client, monkeypatch):
    use_semantic(monkeypatch, 0.5)
    use_llm(FakeLLM(JOB_JSON))
    user = register(client)
    resume_id = create_resume(user["id"])

    response = client.post(
        "/analyses",
        headers=login(client),
        json={"resume_id": resume_id, "job_description": "Software Engineer. Python."},
    )

    assert response.status_code == 201, response.text
    # Same as the S=0 case above, plus 100 * 0.2 * 0.5 = 10.
    assert response.json()["match_score"] == 53


def test_job_description_analysis_returns_502_without_model(client):
    api.dependency_overrides[semantic_scorer.get_model] = lambda: None
    fake = use_llm(FakeLLM(JOB_JSON))
    user = register(client)
    resume_id = create_resume(user["id"])

    response = client.post(
        "/analyses",
        headers=login(client),
        json={"resume_id": resume_id, "job_description": "Software Engineer. Python."},
    )

    assert response.status_code == 502
    assert "ATS-only" in response.json()["detail"]
    assert fake.calls == 0
    assert job_description_count() == 0
    assert analysis_count() == 0


def test_ats_only_analysis_works_without_model(client):
    api.dependency_overrides[semantic_scorer.get_model] = lambda: None
    user = register(client)
    resume_id = create_resume(user["id"])

    response = client.post("/analyses", headers=login(client), json={"resume_id": resume_id})

    assert response.status_code == 201


def create_ats_analysis(client, user_id: int, headers) -> dict:
    response = client.post(
        "/analyses", headers=headers, json={"resume_id": create_resume(user_id)}
    )
    assert response.status_code == 201, response.text
    return response.json()


# ---------- Revisions (FR-14 to FR-18) ----------
SUGGESTIONS_JSON = json.dumps(
    {
        "suggestions": [
            {
                "section": "experience",
                "original": "Software Engineer",
                "revised": "Software Engineer building Python services",
                "reason": "Names the main language.",
                "keywords_added": [],
            },
            {
                "section": "experience",
                "original": "Software Engineer",
                "revised": "Software Engineer shipping Docker containers",
                "reason": "Adds Docker, a required skill.",
                "keywords_added": ["Docker"],
            },
            {
                "section": "experience",
                "original": "Senior Architect",
                "revised": "Principal Architect",
                "reason": "Not in the resume, so it is dropped.",
                "keywords_added": [],
            },
        ]
    }
)


def revision_count() -> int:
    with psycopg.connect(TEST_DB) as conn:
        return conn.execute("SELECT count(*) FROM revisions").fetchone()[0]


def create_job_analysis(client, headers, resume_id):
    response = client.post(
        "/analyses",
        headers=headers,
        json={"resume_id": resume_id, "job_description": "Software Engineer. Python, SQL, Docker."},
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_get_analysis_returns_saved_analysis(client):
    user = register(client)
    headers = login(client)
    created = create_ats_analysis(client, user["id"], headers)

    response = client.get(f"/analyses/{created['id']}", headers=headers)

    assert response.status_code == 200
    assert response.json() == created


def test_get_analysis_missing_returns_404(client):
    register(client)

    response = client.get("/analyses/999999", headers=login(client))

    assert response.status_code == 404


def test_get_analysis_hides_another_users_analysis(client):
    ann = register(client)
    register(client, BOB)
    created = create_ats_analysis(client, ann["id"], login(client))

    response = client.get(f"/analyses/{created['id']}", headers=login(client, BOB))

    assert response.status_code == 404


def test_get_analysis_requires_authentication(client):
    response = client.get("/analyses/1")

    assert response.status_code == 401


def test_create_revision_returns_flagged_suggestions(client):
    fake = use_llm(FakeLLM(JOB_JSON, SUGGESTIONS_JSON))
    user = register(client)
    headers = login(client)
    analysis = create_job_analysis(client, headers, create_resume(user["id"]))

    response = client.post(f"/analyses/{analysis['id']}/revisions", headers=headers)

    assert response.status_code == 201, response.text
    body = response.json()
    assert fake.calls == 2
    assert len(body["suggestions"]) == 2
    first, second = body["suggestions"]
    assert first["flagged"] is False and first["accepted"] is None
    assert second["flagged"] is True
    assert "Adds a skill not in your resume: Docker." in second["flag_reasons"]
    assert body["original_match_score"] == 43
    assert body["new_match_score"] is None
    assert body["revised_text"] is None


def test_accepting_a_suggestion_rebuilds_text_and_rescores(client):
    use_llm(FakeLLM(JOB_JSON, SUGGESTIONS_JSON))
    user = register(client)
    headers = login(client)
    analysis = create_job_analysis(client, headers, create_resume(user["id"]))
    revision = client.post(f"/analyses/{analysis['id']}/revisions", headers=headers).json()

    response = client.patch(
        f"/revisions/{revision['id']}",
        headers=headers,
        json={"decisions": [{"index": 1, "accepted": True}, {"index": 0, "accepted": False}]},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert [s["accepted"] for s in body["suggestions"]] == [False, True]
    assert "Software Engineer shipping Docker containers" in body["revised_text"]
    # Docker is now present: R=3/3, P=0, T=1 -> 100*(0.5 + 0.1) = 60
    assert body["original_match_score"] == 43
    assert body["new_match_score"] == 60


def test_patch_rejects_index_outside_suggestions(client):
    use_llm(FakeLLM(JOB_JSON, SUGGESTIONS_JSON))
    user = register(client)
    headers = login(client)
    analysis = create_job_analysis(client, headers, create_resume(user["id"]))
    revision = client.post(f"/analyses/{analysis['id']}/revisions", headers=headers).json()

    response = client.patch(
        f"/revisions/{revision['id']}",
        headers=headers,
        json={"decisions": [{"index": 5, "accepted": True}]},
    )

    assert response.status_code == 400


def test_revision_saves_nothing_when_llm_fails(client):
    use_llm(FakeLLM(JOB_JSON, "not json", "still not json"))
    user = register(client)
    headers = login(client)
    analysis = create_job_analysis(client, headers, create_resume(user["id"]))

    response = client.post(f"/analyses/{analysis['id']}/revisions", headers=headers)

    assert response.status_code == 502
    assert revision_count() == 0


def test_revision_for_ats_only_analysis_has_no_scores(client):
    fake = use_llm(FakeLLM(SUGGESTIONS_JSON))
    user = register(client)
    headers = login(client)
    resume_id = create_resume(user["id"])
    analysis = client.post("/analyses", headers=headers, json={"resume_id": resume_id}).json()

    revision = client.post(f"/analyses/{analysis['id']}/revisions", headers=headers).json()
    response = client.patch(
        f"/revisions/{revision['id']}",
        headers=headers,
        json={"decisions": [{"index": 0, "accepted": True}]},
    )

    assert fake.calls == 1
    assert revision["original_match_score"] is None
    body = response.json()
    assert body["new_match_score"] is None
    assert "Software Engineer building Python services" in body["revised_text"]


def test_revisions_hide_another_users_records(client):
    fake = use_llm(FakeLLM(JOB_JSON, SUGGESTIONS_JSON))
    ann = register(client)
    register(client, BOB)
    ann_headers = login(client)
    bob_headers = login(client, BOB)
    analysis = create_job_analysis(client, ann_headers, create_resume(ann["id"]))
    revision = client.post(f"/analyses/{analysis['id']}/revisions", headers=ann_headers).json()

    create = client.post(f"/analyses/{analysis['id']}/revisions", headers=bob_headers)
    patch = client.patch(
        f"/revisions/{revision['id']}",
        headers=bob_headers,
        json={"decisions": [{"index": 0, "accepted": True}]},
    )

    assert create.status_code == 404
    assert patch.status_code == 404
    assert fake.calls == 2
    assert revision_count() == 1


# ---------- History (FR-20, NFR-9) ----------
def test_list_analyses_is_newest_first_with_job_title_and_revision(client):
    use_llm(FakeLLM(JOB_JSON, SUGGESTIONS_JSON))
    user = register(client)
    headers = login(client)
    resume_id = create_resume(user["id"])
    ats_only = client.post("/analyses", headers=headers, json={"resume_id": resume_id}).json()
    job = create_job_analysis(client, headers, resume_id)
    revision = client.post(f"/analyses/{job['id']}/revisions", headers=headers).json()

    response = client.get(f"/resumes/{resume_id}/analyses", headers=headers)

    assert response.status_code == 200
    newest, oldest = response.json()
    assert newest["id"] == job["id"]
    assert newest["has_job_description"] is True
    assert newest["job_title"] == "Software Engineer"
    assert newest["match_score"] == job["match_score"]
    assert newest["latest_revision_id"] == revision["id"]
    assert oldest == {
        "id": ats_only["id"],
        "created_at": ats_only["created_at"],
        "ats_score": ats_only["ats_score"],
        "match_score": None,
        "has_job_description": False,
        "job_title": None,
        "latest_revision_id": None,
    }


def test_list_analyses_is_empty_for_a_new_resume(client):
    user = register(client)
    resume_id = create_resume(user["id"])

    response = client.get(f"/resumes/{resume_id}/analyses", headers=login(client))

    assert response.status_code == 200
    assert response.json() == []


def test_list_analyses_hides_another_users_resume(client):
    ann = register(client)
    register(client, BOB)
    created = create_ats_analysis(client, ann["id"], login(client))

    response = client.get(
        f"/resumes/{created['resume_id']}/analyses", headers=login(client, BOB)
    )

    assert response.status_code == 404


def test_list_analyses_missing_resume_returns_404(client):
    register(client)

    response = client.get("/resumes/999999/analyses", headers=login(client))

    assert response.status_code == 404


def test_list_analyses_requires_authentication(client):
    assert client.get("/resumes/1/analyses").status_code == 401


def test_get_revision_returns_saved_decisions(client):
    use_llm(FakeLLM(JOB_JSON, SUGGESTIONS_JSON))
    user = register(client)
    headers = login(client)
    analysis = create_job_analysis(client, headers, create_resume(user["id"]))
    revision = client.post(f"/analyses/{analysis['id']}/revisions", headers=headers).json()
    patched = client.patch(
        f"/revisions/{revision['id']}",
        headers=headers,
        json={"decisions": [{"index": 0, "accepted": True}]},
    ).json()

    response = client.get(f"/revisions/{revision['id']}", headers=headers)

    assert response.status_code == 200
    assert response.json() == patched
    assert response.json()["suggestions"][0]["accepted"] is True


def test_get_revision_hides_another_users_revision(client):
    use_llm(FakeLLM(JOB_JSON, SUGGESTIONS_JSON))
    ann = register(client)
    register(client, BOB)
    headers = login(client)
    analysis = create_job_analysis(client, headers, create_resume(ann["id"]))
    revision = client.post(f"/analyses/{analysis['id']}/revisions", headers=headers).json()

    response = client.get(f"/revisions/{revision['id']}", headers=login(client, BOB))

    assert response.status_code == 404


def test_get_revision_missing_returns_404(client):
    register(client)

    response = client.get("/revisions/999999", headers=login(client))

    assert response.status_code == 404


def test_get_revision_requires_authentication(client):
    assert client.get("/revisions/1").status_code == 401


def test_rescore_includes_semantic_score(client, monkeypatch):
    use_semantic(monkeypatch, 0.5)
    use_llm(FakeLLM(JOB_JSON, SUGGESTIONS_JSON))
    user = register(client)
    headers = login(client)
    analysis = create_job_analysis(client, headers, create_resume(user["id"]))
    revision = client.post(f"/analyses/{analysis['id']}/revisions", headers=headers).json()

    response = client.patch(
        f"/revisions/{revision['id']}",
        headers=headers,
        json={"decisions": [{"index": 1, "accepted": True}]},
    )

    assert response.status_code == 200, response.text
    # S=0.5 adds 10 points to both scores, so only the Docker edit moves the score.
    assert response.json()["original_match_score"] == 53
    assert response.json()["new_match_score"] == 70


def test_rescore_returns_502_without_model(client):
    use_llm(FakeLLM(JOB_JSON, SUGGESTIONS_JSON))
    user = register(client)
    headers = login(client)
    analysis = create_job_analysis(client, headers, create_resume(user["id"]))
    revision = client.post(f"/analyses/{analysis['id']}/revisions", headers=headers).json()
    api.dependency_overrides[semantic_scorer.get_model] = lambda: None

    response = client.patch(
        f"/revisions/{revision['id']}",
        headers=headers,
        json={"decisions": [{"index": 1, "accepted": True}]},
    )

    assert response.status_code == 502
    with psycopg.connect(TEST_DB) as conn:
        saved = conn.execute(
            "SELECT revised_text FROM revisions WHERE id = %s", (revision["id"],)
        ).fetchone()
    assert saved[0] is None


def create_revision(client, headers, user_id):
    use_llm(FakeLLM(JOB_JSON, SUGGESTIONS_JSON))
    analysis = create_job_analysis(client, headers, create_resume(user_id))
    return client.post(f"/analyses/{analysis['id']}/revisions", headers=headers).json()


def test_export_before_any_decision_returns_original_text(client):
    user = register(client)
    headers = login(client)
    revision = create_revision(client, headers, user["id"])

    response = client.get(f"/revisions/{revision['id']}/export", headers=headers)

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "text/plain; charset=utf-8"
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="resume-revised.txt"'
    )
    assert response.text.startswith("Jane Doe\njane@example.com\nExperience\nSoftware Engineer\n")


def test_export_docx_uses_revised_text(client):
    user = register(client)
    headers = login(client)
    revision = create_revision(client, headers, user["id"])
    client.patch(
        f"/revisions/{revision['id']}",
        headers=headers,
        json={"decisions": [{"index": 1, "accepted": True}]},
    )

    response = client.get(f"/revisions/{revision['id']}/export?fmt=docx", headers=headers)

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == (
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="resume-revised.docx"'
    )
    text = [p.text for p in Document(io.BytesIO(response.content)).paragraphs]
    assert "Software Engineer shipping Docker containers" in text


def test_export_rejects_unknown_format(client):
    user = register(client)
    headers = login(client)
    revision = create_revision(client, headers, user["id"])

    response = client.get(f"/revisions/{revision['id']}/export?fmt=rtf", headers=headers)

    assert response.status_code == 422


def test_export_pdf_named_after_uploaded_resume(client, monkeypatch):
    monkeypatch.setattr(exporter.parser, "convert_docx_to_pdf", lambda data: b"%PDF-1.7 fake")
    user = register(client)
    headers = login(client)
    revision = create_revision(client, headers, user["id"])

    response = client.get(f"/revisions/{revision['id']}/export?fmt=pdf", headers=headers)

    assert response.status_code == 200, response.text
    assert response.headers["content-type"] == "application/pdf"
    # create_resume uploads "resume.pdf".
    assert (
        response.headers["content-disposition"]
        == 'attachment; filename="resume-revised.pdf"'
    )
    assert response.content == b"%PDF-1.7 fake"


def test_export_pdf_returns_503_without_libreoffice(client, monkeypatch):
    monkeypatch.setattr(exporter.parser, "convert_docx_to_pdf", lambda data: None)
    user = register(client)
    headers = login(client)
    revision = create_revision(client, headers, user["id"])

    response = client.get(f"/revisions/{revision['id']}/export?fmt=pdf", headers=headers)

    assert response.status_code == 503
    assert "docx" in response.json()["detail"]


def test_export_hides_missing_and_another_users_revision(client):
    ann = register(client)
    register(client, BOB)
    revision = create_revision(client, login(client), ann["id"])
    bob_headers = login(client, BOB)

    other = client.get(f"/revisions/{revision['id']}/export", headers=bob_headers)
    missing = client.get("/revisions/999999/export", headers=bob_headers)

    assert other.status_code == 404
    assert missing.status_code == 404


def test_export_requires_authentication(client):
    response = client.get("/revisions/1/export")

    assert response.status_code == 401


def test_export_post_adds_contact_details_to_the_file(client):
    user = register(client)
    headers = login(client)
    revision = create_revision(client, headers, user["id"])

    response = client.post(
        f"/revisions/{revision['id']}/export",
        headers=headers,
        json={"fmt": "txt", "email": "jane.doe@example.com", "phone": "(555) 019-4420"},
    )

    assert response.status_code == 200, response.text
    assert response.text.startswith(
        "Jane Doe\njane.doe@example.com | (555) 019-4420\njane@example.com\n"
    )
    assert "jane.doe@example.com" not in str(response.headers)


def test_export_post_rejects_a_bad_phone_or_email(client):
    user = register(client)
    headers = login(client)
    revision = create_revision(client, headers, user["id"])

    for body in [{"phone": "555-0194"}, {"phone": "call me"}, {"email": "not-an-email"}]:
        response = client.post(f"/revisions/{revision['id']}/export", headers=headers, json=body)
        assert response.status_code == 422, body


def test_export_post_hides_another_users_revision(client):
    ann = register(client)
    register(client, BOB)
    revision = create_revision(client, login(client), ann["id"])

    response = client.post(
        f"/revisions/{revision['id']}/export",
        headers=login(client, BOB),
        json={"email": "bob@example.com"},
    )

    assert response.status_code == 404
