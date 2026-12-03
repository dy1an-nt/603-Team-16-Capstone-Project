# Cloud Run image. `gcloud run deploy --source .` builds this file instead of
# using buildpacks, so LibreOffice is available for PDF export and DOCX page
# counts. Python matches CI (.github/workflows/ci.yml).
FROM python:3.11-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    HF_HOME=/opt/hf-cache

# Writer without the GUI is enough for `soffice --headless --convert-to pdf`.
# Liberation fonts are metric compatible with Arial, Times New Roman and
# Courier New, so converted resumes keep their line breaks and page count.
RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        libreoffice-writer-nogui \
        fonts-liberation \
        fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

COPY backend/requirements.txt backend/requirements.txt
RUN pip install -r backend/requirements.txt

COPY backend/app backend/app
COPY frontend frontend

# Bake the MiniLM model into the image. Otherwise every cold start downloads
# it from Hugging Face before the app can serve requests.
WORKDIR /app/backend
RUN python -c "from sentence_transformers import SentenceTransformer; from app.services.semantic_scorer import MODEL_NAME; SentenceTransformer(MODEL_NAME)"
ENV HF_HUB_OFFLINE=1

RUN useradd --create-home --uid 10001 app
USER app

CMD exec uvicorn app.main:app --host 0.0.0.0 --port "${PORT:-8080}"
