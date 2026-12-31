FROM node:24-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web ./
RUN npm run build

FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.9 /uv /bin/uv
WORKDIR /srv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy PYTHONUNBUFFERED=1 PATH="/srv/.venv/bin:$PATH" \
    FASTEMBED_CACHE_PATH=/srv/models
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev
# Bake the embedding model in, so the running app never downloads anything.
RUN python -c "from fastembed import TextEmbedding; TextEmbedding('BAAI/bge-small-en-v1.5')"
COPY alembic.ini ./
COPY migrations ./migrations
COPY app ./app
COPY data ./data
COPY --from=web /web/dist ./web/dist
RUN useradd --no-create-home appuser
USER appuser
ENV HF_HUB_OFFLINE=1
EXPOSE 8000
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
