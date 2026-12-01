# Stage 1: Build React frontend
FROM node:22-slim AS frontend-build
WORKDIR /app/frontend
COPY frontend/package*.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# Stage 2: Python + FastAPI + Alembic + Tesseract OCR serving API and SPA
FROM python:3.12-slim
WORKDIR /app/backend

RUN apt-get update && apt-get install -y --no-install-recommends \
    tesseract-ocr \
    && rm -rf /var/lib/apt/lists/*

COPY backend/requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY backend/alembic.ini ./alembic.ini
COPY backend/alembic ./alembic
COPY backend/scripts ./scripts
COPY backend/samples ./samples
COPY --from=frontend-build /app/frontend/dist /app/frontend/dist

ENV FRONTEND_DIST=/app/frontend/dist
ENV AUTO_SEED_DEMO=true
ENV DEMO_MODE=true
ENV ALLOW_DESTRUCTIVE_RESET=false
ENV STAGE_MIN_VISIBLE_MS=350
ENV PORT=8000

EXPOSE 8000

# Run non-destructive Alembic schema migrations, then start single-worker Uvicorn
# (single worker preserves in-process background threads and SQLite/SSE consistency).
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
