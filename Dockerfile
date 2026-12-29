FROM python:3.12-slim AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /bin/uv
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN uv sync --locked --no-dev --no-install-project

FROM node:22-bookworm-slim AS web
WORKDIR /frontend
COPY frontend/package.json frontend/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY frontend/ ./
RUN npm run build

FROM python:3.12-slim AS runtime
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
RUN groupadd --gid 10001 zhivai && useradd --uid 10001 --gid zhivai --no-create-home zhivai \
    && mkdir /app/model-config /app/data && chown zhivai:zhivai /app/model-config /app/data
COPY --from=build /app/.venv /app/.venv
COPY alembic.ini ./
COPY migrations ./migrations
COPY src ./src
COPY --from=web /frontend/dist ./frontend/dist
USER zhivai
EXPOSE 8000
CMD ["uvicorn", "--app-dir", "src", "zhivai.main:app", "--host", "0.0.0.0", "--port", "8000"]
