# Niyvaru Studio on Render's free web service (512 MB RAM, no GPU).
# GPU work runs on Hugging Face ZeroGPU with each visitor's own token; the director is an open-weights model
# on Groq's free API (NIYVARU_DIRECTOR_API_KEY is set in the Render dashboard, never in this file).
FROM python:3.13-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9.17 /uv /usr/local/bin/uv

RUN useradd -m -u 1000 app
USER app
ENV HOME=/home/app \
    PATH=/home/app/srv/.venv/bin:$PATH \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    NIYVARU_HOSTED=1 \
    NIYVARU_PROJECTS_DIR=/tmp/niyvaru-projects \
    NIYVARU_DIRECTOR_URL=https://api.groq.com/openai/v1 \
    NIYVARU_DIRECTOR_MODEL=openai/gpt-oss-120b \
    PORT=10000
WORKDIR /home/app/srv

COPY --chown=app pyproject.toml uv.lock README.md ./
COPY --chown=app src ./src
RUN uv sync --locked --no-dev --python /usr/local/bin/python3.12

EXPOSE 10000
CMD ["sh", "-c", "exec niyvaru studio --host 0.0.0.0 --port \"$PORT\""]
