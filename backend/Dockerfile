FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    ECHOTRACE_ENV=production \
    ENVIRONMENT=production \
    ECHOTRACE_DATA_DIR=/var/data

WORKDIR /app

# Install FFmpeg (includes ffprobe) and Node.js (JS runtime for yt-dlp public YouTube extraction)
RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg nodejs \
    && rm -rf /var/lib/apt/lists/*

# Install Python dependencies first for better layer caching
COPY requirements.txt ./
RUN pip install --upgrade pip \
    && pip install -r requirements.txt

# Copy backend application source
COPY app ./app

# Ensure default persistent data mount directory exists
RUN mkdir -p /var/data

EXPOSE 8000

# Single-worker Uvicorn process bound to Render's $PORT (local fallback: 8000)
CMD ["sh", "-c", "uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8000} --workers 1"]
