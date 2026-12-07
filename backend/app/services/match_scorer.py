"""Job match score (FR-13). Deterministic (NFR-3).

Match = 100 * (0.5*R + 0.2*P + 0.1*T + 0.2*S)
  R = share of required skills found
  P = share of preferred skills found
  T = job title present (0 or 1)
  S = embedding cosine similarity (semantic_scorer)
"""

import re

from app.schemas import JobRequirements, KeywordReport
from app.services import semantic_scorer

WEIGHTS = {"required": 0.5, "preferred": 0.2, "title": 0.1, "semantic": 0.2}

SYNONYMS: dict[str, str] = {
    "js": "javascript",
    "ts": "typescript",
    "ml": "machine learning",
    "postgres": "postgresql",
}


def normalize(term: str) -> str:
    t = re.sub(r"\s+", " ", term.strip().lower())
    return SYNONYMS.get(t, t)


def _term_pattern(term: str) -> str:
    """A plural and its singular count as the same term, so "REST APIs"
    matches "REST API" and "code review" matches "code reviews". A hyphen and
    a space count as the same, so "problem solving" matches "problem-solving"."""
    t = normalize(term)
    last = term.strip().split()[-1] if term.strip() else ""
    # Only a lowercase word ("pipelines") or an acronym plural ("APIs") drops
    # its s. Names keep it: "Windows" is not "window", and "CSS" is not "CS".
    # t is checked too, since a synonym may have replaced it ("postgres").
    plural = last.islower() or (len(last) > 1 and last[-2].isupper())
    if len(last) >= 4 and last.endswith("s") and t.endswith("s") and plural and not last.isupper():
        t = t[:-1]
    # Short terms get no ending, so "Go" does not match "goes". An acronym
    # takes only "s" ("LLMs").
    ending = "" if len(t) < 3 else "s?" if last.isupper() else "(?:s|es)?"
    body = "[ -]".join(re.escape(part) for part in re.split(r"[ -]", t))
    return rf"(?<![a-z0-9]){body}{ending}(?![a-z0-9])"


def contains(text: str, term: str) -> bool:
    return re.search(_term_pattern(term), text) is not None


def keyword_report(resume_text: str, skills: list[str]) -> KeywordReport:
    text = normalize(resume_text)
    for short, full in SYNONYMS.items():
        text = re.sub(rf"(?<![a-z0-9]){short}(?![a-z0-9])", full, text)
    report = KeywordReport()
    for skill in skills:
        (report.matched if contains(text, skill) else report.missing).append(skill)
    return report


def score(
    resume_text: str, job: JobRequirements, semantic: float = 0.0
) -> tuple[int, KeywordReport]:
    req = keyword_report(resume_text, job.required_skills)
    pref = keyword_report(resume_text, job.preferred_skills)

    r = len(req.matched) / len(job.required_skills) if job.required_skills else 1.0
    p = len(pref.matched) / len(job.preferred_skills) if job.preferred_skills else 1.0
    t = 1.0 if job.job_title and contains(normalize(resume_text), job.job_title) else 0.0

    total = 100 * (
        WEIGHTS["required"] * r
        + WEIGHTS["preferred"] * p
        + WEIGHTS["title"] * t
        + WEIGHTS["semantic"] * semantic
    )
    combined = KeywordReport(
        matched=req.matched + pref.matched,
        missing=req.missing + pref.missing,
    )
    return round(total), combined


def score_with_model(
    model, resume_text: str, job: JobRequirements, job_text: str
) -> tuple[int, KeywordReport]:
    """The full match score. The analysis and the revision re-score both call
    this, so a re-score is comparable to the original."""
    semantic = semantic_scorer.score(model, resume_text, job_text)
    return score(resume_text, job, semantic=semantic)
