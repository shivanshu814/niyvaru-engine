#!/bin/sh
# Director on localhost only, then the studio on the Space port. If the director dies, the studio still
# works: prompts are then read as "from A to B".
set -eu
python -m llama_cpp.server \
  --model models/qwen2.5-3b-instruct-q4_k_m.gguf \
  --model_alias qwen2.5-3b-instruct \
  --host 127.0.0.1 --port 8080 \
  --n_ctx 4096 --n_threads 2 --chat_format chatml &
exec niyvaru studio --host 0.0.0.0 --port 7860
