# Hugging Face Spaces (Docker SDK). Spaces expect the app on port 7860 and run as uid 1000.
FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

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

EXPOSE 7860
CMD ["uvicorn", "brieflint.api:app", "--host", "0.0.0.0", "--port", "7860"]
