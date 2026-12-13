# Niyvaru Studio on a free Hugging Face CPU Space.
# The GPU work (Z-Image keyframes, Wan/LTX clips) runs on ZeroGPU with each visitor's own token.
# The director is Qwen2.5-3B-Instruct (Apache 2.0) on this CPU via llama.cpp.
FROM python:3.12-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*
COPY --from=ghcr.io/astral-sh/uv:0.9.17 /uv /usr/local/bin/uv

RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user \
    PATH=/home/user/app/.venv/bin:$PATH \
    UV_LINK_MODE=copy \
    UV_COMPILE_BYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /home/user/app

COPY --chown=user pyproject.toml uv.lock README.md ./
COPY --chown=user src ./src
RUN uv sync --locked --no-dev --python /usr/local/bin/python3.12 \
    && uv pip install "llama-cpp-python[server]==0.3.19" \
       --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu

RUN mkdir -p models \
    && python -c "from huggingface_hub import hf_hub_download; hf_hub_download('Qwen/Qwen2.5-3B-Instruct-GGUF', 'qwen2.5-3b-instruct-q4_k_m.gguf', local_dir='models')"

COPY --chown=user start.sh ./start.sh
ENV NIYVARU_HOSTED=1 \
    NIYVARU_PROJECTS_DIR=/tmp/niyvaru-projects \
    NIYVARU_DIRECTOR_URL=http://127.0.0.1:8080/v1 \
    NIYVARU_DIRECTOR_MODEL=qwen2.5-3b-instruct
EXPOSE 7860
CMD ["sh", "start.sh"]
