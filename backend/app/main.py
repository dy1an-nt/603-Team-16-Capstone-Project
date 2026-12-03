from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from app.config import get_settings
from app.routers import analyses, auth, resumes, revisions
from app.services import semantic_scorer

settings = get_settings()


@asynccontextmanager
async def lifespan(api: FastAPI):
    # Load the embedding model once when this application starts.
    api.state.semantic_model = semantic_scorer.load_model()

    yield

    # Release the application reference during shutdown.
    api.state.semantic_model = None


api = FastAPI(
    title="Resume Reviewer API",
    description="CSC 603 Team 16 capstone: resume scanner, ATS scorer, and reviser.",
    version="0.1.0",
    lifespan=lifespan,
)

api.include_router(auth.router)
api.include_router(resumes.router)
api.include_router(analyses.router)
api.include_router(revisions.router)


@api.get("/health", tags=["meta"])
def health() -> dict[str, str]:
    return {"status": "ok"}


class FrontendFiles(StaticFiles):
    # Without Cache-Control, browsers cache these files for a guessed time, so
    # after a deploy a returning visitor can get new HTML with old JS and CSS.
    # no-cache revalidates each load, and an unchanged file returns a bodyless 304.
    def file_response(self, *args, **kwargs):
        response = super().file_response(*args, **kwargs)
        response.headers["Cache-Control"] = "no-cache"
        return response


# One service hosts the API and the static frontend (report section 11).
# Mounted last so the API routes above match first.
FRONTEND_DIR = Path(__file__).resolve().parents[2] / "frontend"
api.mount("/", FrontendFiles(directory=FRONTEND_DIR, html=True), name="frontend")


# Outer middleware ensures CORS headers on unhandled 500 responses.
app = CORSMiddleware(
    app=api,
    allow_origins=[settings.frontend_origin],
    allow_methods=["*"],
    allow_headers=["*"],
)
