# One image for every CaseLoop process: api, ui, relay, worker (and migrations).
# The command is chosen per service in docker-compose.yml.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.13.1 /uv /uvx /bin/

# Reads the text of scanned pages (src/caseloop/domain/documents/ocr.py)
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr tesseract-ocr-eng \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv \
    PYTHONUNBUFFERED=1

# Dependencies first (cached unless pyproject.toml or uv.lock change).
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --no-install-project

# Then the code.
COPY alembic.ini ./
COPY src ./src
RUN uv sync --frozen --no-dev

ENV PATH="/app/.venv/bin:$PATH"
RUN useradd --create-home --uid 1000 app \
    && mkdir -p /app/.local_storage /app/replay \
    && chown -R app:app /app/.local_storage /app/replay
USER app

CMD ["uvicorn", "caseloop.apps.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
