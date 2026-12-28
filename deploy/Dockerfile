# The hosted demo in one container: site, desk, booking API, and the speech models.
# Build from the repository root: docker build -f deploy/Dockerfile -t switchboard .
FROM node:24-slim AS site
WORKDIR /build/apps/web
RUN corepack enable
COPY apps/web/package.json apps/web/pnpm-lock.yaml apps/web/pnpm-workspace.yaml ./
RUN pnpm install --frozen-lockfile
COPY apps/agent/results /build/apps/agent/results
COPY apps/web ./
RUN pnpm build

FROM python:3.13-slim
COPY --from=ghcr.io/astral-sh/uv:0.11 /uv /usr/local/bin/uv
WORKDIR /app/apps/agent
# Models first: they change least, and each is checked against its committed checksum.
COPY apps/agent/scripts/fetch_models.py scripts/
COPY apps/agent/models.lock.json ./
RUN python scripts/fetch_models.py
COPY apps/api /app/apps/api
COPY apps/agent/pyproject.toml apps/agent/uv.lock ./
RUN uv sync --locked --no-install-project --no-default-groups --group speech --group booking
COPY apps/agent/src src
RUN uv sync --locked --no-editable --no-default-groups --group speech --group booking
COPY --from=site /build/apps/web/dist /app/site
RUN useradd --create-home desk
USER desk
ENV PATH=/app/apps/agent/.venv/bin:$PATH PYTHONDONTWRITEBYTECODE=1 \
    SWITCHBOARD_MODELS=/app/apps/agent/.models SWITCHBOARD_SITE=/app/site PORT=8080
EXPOSE 8080
CMD ["sh", "-c", "(cd /app/apps/api && alembic upgrade head) && exec python -m switchboard_agent.serve"]
