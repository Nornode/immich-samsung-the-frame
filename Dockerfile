# syntax=docker/dockerfile:1

FROM node:22-alpine AS frontend-builder
WORKDIR /build/frontend
COPY frontend/package.json frontend/package-lock.json* ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS backend-base
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PYTHONPATH=/app/backend

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
    libheif1 \
    libjpeg62-turbo \
    libwebp7 \
    liblcms2-2 \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml ./
COPY backend ./backend
RUN pip install --no-cache-dir .

FROM backend-base AS test
RUN pip install --no-cache-dir ".[dev]"
COPY tests ./tests
CMD ["sh", "-c", "ruff check backend tests && pytest -v"]

FROM backend-base AS production
COPY --from=frontend-builder /build/frontend/dist /app/frontend/dist

# Run unprivileged; the UID/GID must own the mounted /data volume (see README).
RUN groupadd --system --gid 1000 app \
    && useradd --system --uid 1000 --gid app --no-create-home --shell /usr/sbin/nologin app \
    && mkdir -p /data/tokens /data/previews \
    && chown -R app:app /data
VOLUME ["/data"]
USER 1000:1000

EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/health', timeout=3)"]

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8080"]
