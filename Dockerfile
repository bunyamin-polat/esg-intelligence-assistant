# syntax=docker/dockerfile:1
# The app in one image: the FastAPI backend serving the built React app, with the pipeline's
# code so that an upload is built in the container too. Data, model downloads and secrets stay
# outside: `make docker-run` mounts ./data, keeps models in a volume and passes .env.

# --- The web app, built once ----------------------------------------------------------------
FROM node:22-slim AS web
WORKDIR /web
COPY web/package.json web/package-lock.json ./
RUN npm ci
COPY web/ ./
RUN npm run build

# --- The backend --------------------------------------------------------------------------
FROM python:3.12-slim
COPY --from=ghcr.io/astral-sh/uv:0.11.30 /uv /uvx /bin/
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    PATH="/app/.venv/bin:$PATH" \
    HF_HOME=/models \
    ESG_WEB_DIST=/app/web/dist
WORKDIR /app

# Dependencies first, in their own layer: they change far less often than the code.
RUN --mount=type=cache,target=/root/.cache/uv \
    --mount=type=bind,source=uv.lock,target=uv.lock \
    --mount=type=bind,source=pyproject.toml,target=pyproject.toml \
    uv sync --locked --no-dev --no-install-project

COPY pyproject.toml uv.lock params.yaml ./
COPY src/ src/
COPY configs/ configs/
COPY prompts/ prompts/
COPY data/manifest.csv data/manifest.csv
COPY eval/judged/ eval/judged/
RUN --mount=type=cache,target=/root/.cache/uv uv sync --locked --no-dev
COPY --from=web /web/dist web/dist

EXPOSE 8000
CMD ["uvicorn", "esg.api.app:app", "--host", "0.0.0.0", "--port", "8000"]
