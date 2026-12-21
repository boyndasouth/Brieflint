# Hugging Face Spaces (Docker SDK). Spaces expect the app on port 7860 and run as uid 1000.
# deploy.yml pushes only an explicit allow-list of backend files to the Space (DECISIONS D43).
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /uvx /bin/

RUN useradd -m -u 1000 user
USER user
ENV HOME=/home/user \
    PATH=/home/user/app/.venv/bin:$PATH \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1
WORKDIR /home/user/app

# Dependencies first (cached layer), then the project itself.
COPY --chown=user pyproject.toml uv.lock README.md ./
RUN uv sync --frozen --no-dev --extra nli --no-install-project
COPY --chown=user src ./src
RUN uv sync --frozen --no-dev --extra nli

# NLI model baked into the image at the revision the frozen M5 eval used (eval/reports/
# m5_frozen.json), then loaded offline: no Hub download at startup (D43).
ARG NLI_REPO=cross-encoder/nli-deberta-v3-base
ARG NLI_REVISION=6c749ce3425cd33b46d187e45b92bbf96ee12ec7
RUN python -c "from huggingface_hub import snapshot_download; snapshot_download('${NLI_REPO}', revision='${NLI_REVISION}', local_dir='/home/user/nli-model', allow_patterns=['*.json', '*.model', '*.safetensors'])"
ENV BRIEFLINT_NLI_MODEL=/home/user/nli-model \
    HF_HUB_OFFLINE=1 \
    TRANSFORMERS_OFFLINE=1 \
    LITELLM_LOCAL_MODEL_COST_MAP=True

EXPOSE 7860
# No --forwarded-allow-ips="*": uvicorn would then take the LEFTMOST X-Forwarded-For entry as the
# client, which a client can forge. The app reads the rightmost entry itself (D39), and uvicorn
# keeps its default of trusting proxy headers from 127.0.0.1 only. No access log: it prints the
# connecting IP, and IPs are never logged (D39). The app logs counts, ids and timings itself.
CMD ["uvicorn", "brieflint.api:app", "--host", "0.0.0.0", "--port", "7860", "--no-access-log"]
