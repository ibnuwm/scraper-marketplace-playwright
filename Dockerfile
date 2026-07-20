# Multi-stage Dockerfile for Marketplace Scraper Service
# Usage:
#   docker build -t scraper-service .
#   docker run -p 3000:3000 --env-file .env -v $(pwd)/data:/app/data -v $(pwd)/logs:/app/logs scraper-service

# ---- Stage 1: install Python deps ----
FROM python:3.12-slim AS builder

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

RUN apt-get update && apt-get install -y --no-install-recommends \
        build-essential \
        wget \
        gnupg \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt .
RUN pip install --upgrade pip && pip install --prefix=/install -r requirements.txt

# Install Playwright Chromium (system deps handled in runner stage)
RUN PLAYWRIGHT_BROWSERS_PATH=/root/.cache/ms-playwright \
    python -m playwright install --with-deps chromium

# ---- Stage 2: runtime ----
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PORT=3000 \
    HEADLESS=true \
    USE_HEADLESS_OLD=true \
    SQLITE_PATH=/app/data/cache.db \
    LOG_DIR=/app/logs \
    PLAYWRIGHT_BROWSERS_PATH=/root/.cache/ms-playwright

# System libs required by Chromium at runtime
RUN apt-get update && apt-get install -y --no-install-recommends \
        libnss3 \
        libatk1.0-0 \
        libatk-bridge2.0-0 \
        libcups2 \
        libdrm2 \
        libxkbcommon0 \
        libxcomposite1 \
        libxdamage1 \
        libxfixes3 \
        libxrandr2 \
        libgbm1 \
        libpango-1.0-0 \
        libcairo2 \
        libasound2 \
        fonts-liberation \
        fonts-noto \
        ca-certificates \
        wget \
        tini \
    && rm -rf /var/lib/apt/lists/* \
    && mkdir -p /app/data/profiles /app/logs

WORKDIR /app

# Copy installed Python packages from builder
COPY --from=builder /install /usr/local
# Copy Playwright browser binaries
COPY --from=builder /root/.cache/ms-playwright /root/.cache/ms-playwright

# Copy application code
COPY . .

EXPOSE 3000

# tini as init to reap zombie chromium processes
ENTRYPOINT ["/usr/bin/tini", "--"]
CMD ["python", "-m", "uvicorn", "src.main:app", "--host", "0.0.0.0", "--port", "3000", "--workers", "1", "--no-access-log"]
