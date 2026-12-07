"""Reviser: FR-16, FR-17, FR-19, FR-20."""

from typing import Annotated, Any

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Response, status

from app.db import get_db
from app.repositories import AnalysisRepository, ResumeRepository, RevisionRepository
from app.schemas import (
    ExportFormat,
    ExportRequest,
    JobRequirements,
    RevisionOut,
    RevisionUpdate,
)
from app.security import CurrentUser, get_current_user
from app.services import ats_scorer, exporter, match_scorer, reviser, semantic_scorer

# Every route here needs a logged-in user (NFR-8).
router = APIRouter(
    prefix="/revisions", tags=["revisions"], dependencies=[Depends(get_current_user)]
)

Db = Annotated[psycopg.Connection, Depends(get_db)]
SemanticModel = Annotated[Any | None, Depends(semantic_scorer.get_model)]


@router.get("/{revision_id}", response_model=RevisionOut)
def get_revision(revision_id: int, user: CurrentUser, conn: Db):
    revision = RevisionRepository(conn).get(user["id"], revision_id)
    if revision is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Revision not found.")
    return revision


@router.patch("/{revision_id}", response_model=RevisionOut)
def update_revision(
    revision_id: int,
    body: RevisionUpdate,
    user: CurrentUser,
    conn: Db,
    semantic_model: SemanticModel,
):
    repository = RevisionRepository(conn)
    revision = repository.get(user["id"], revision_id)
    if revision is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Revision not found.")

    try:
        suggestions = reviser.apply_decisions(revision["suggestions"], body.decisions)
    except IndexError as exc:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, f"No suggestion at index {exc.args[0]}."
        ) from exc

    analysis = AnalysisRepository(conn).get(user["id"], revision["analysis_id"])
    resume = ResumeRepository(conn).get(user["id"], analysis["resume_id"]) if analysis else None
    if resume is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Revision not found.")

    revised_text = reviser.apply_accepted(resume["raw_text"], suggestions)
    # Only the match score is re-scored (docs/api-contract.md assumptions).
    new_match_score = None
    if analysis["job_requirements"] is not None:
        if semantic_model is None:
            raise HTTPException(
                status.HTTP_502_BAD_GATEWAY,
                "Match scoring is unavailable. Try again later.",
            )
        job = JobRequirements.model_validate(analysis["job_requirements"])
        new_match_score, _ = match_scorer.score_with_model(
            semantic_model, revised_text, job, analysis["job_text"]
        )

    repository.update(user["id"], revision_id, suggestions, revised_text, new_match_score)
    return repository.get(user["id"], revision_id)


@router.get("/{revision_id}/export")
def export_revision(revision_id: int, user: CurrentUser, conn: Db, fmt: ExportFormat = "txt"):
    return _export(revision_id, user, conn, ExportRequest(fmt=fmt))


# POST so contact details travel in the body, never in a URL or a log line.
@router.post("/{revision_id}/export")
def export_revision_with_contact(
    revision_id: int, body: ExportRequest, user: CurrentUser, conn: Db
):
    return _export(revision_id, user, conn, body)


def _export(revision_id: int, user: dict, conn: psycopg.Connection, request: ExportRequest):
    fmt = request.fmt
    # The added phone must be one the ATS contact rule can read, or it fixes nothing.
    if request.phone and not ats_scorer.MissingContactInfoRule.has_phone(request.phone):
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Enter a phone number with 10 to 15 digits, including the area code.",
        )
    revision = RevisionRepository(conn).get(user["id"], revision_id)
    if revision is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Revision not found.")

    analysis = AnalysisRepository(conn).get(user["id"], revision["analysis_id"])
    resume = ResumeRepository(conn).get(user["id"], analysis["resume_id"]) if analysis else None
    if resume is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Revision not found.")

    # No decision saved yet, so the download is the original resume.
    text = revision["revised_text"]
    if text is None:
        text = resume["raw_text"]

    text = exporter.prepare(text, request.email, request.phone)
    try:
        content = exporter.build(text, fmt)
    except exporter.ExportUnavailable as exc:
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "PDF download is unavailable right now. Download .docx instead.",
        ) from exc

    return Response(
        content=content,
        media_type=exporter.MEDIA_TYPES[fmt],
        headers={
            "Content-Disposition": exporter.content_disposition(
                exporter.filename(resume["filename"], fmt)
            )
        },
    )
