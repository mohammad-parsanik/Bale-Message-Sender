# syntax=docker/dockerfile:1

# --- frontend build -----------------------------------------------------
FROM node:20-slim AS frontend
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci
COPY frontend/ ./
RUN npm run build

# --- python runtime -------------------------------------------------------
FROM python:3.12-slim AS runtime

# unar (via the non-free "unrar" alternative package) lets specialized-mode
# bundles be uploaded as .rar as well as .zip; see PLAN.md Phase 2.
RUN apt-get update \
    && apt-get install -y --no-install-recommends unar curl \
    && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir uv

WORKDIR /app

COPY pyproject.toml ./
RUN uv pip install --system --no-cache \
    pandas requests openpyxl python-dotenv \
    fastapi "uvicorn[standard]" sqlalchemy bcrypt itsdangerous cryptography python-multipart

COPY src/ ./src/
COPY --from=frontend /frontend/dist/ ./frontend/dist/

RUN useradd --create-home --uid 1000 appuser \
    && mkdir -p /app/data \
    && chown -R appuser:appuser /app
USER appuser

ENV BALE_DATA_DIR=/app/data
VOLUME ["/app/data"]

EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s \
    CMD curl -f http://localhost:8000/api/health || exit 1

CMD ["uvicorn", "bale_message_sender.web.app:create_app", "--factory", \
     "--app-dir", "src", "--host", "0.0.0.0", "--port", "8000"]
