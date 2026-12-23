# syntax=docker/dockerfile:1
FROM python:3.13-slim-trixie AS build
COPY --from=ghcr.io/astral-sh/uv:0.13.15 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=0
WORKDIR /srv
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev

FROM python:3.13-slim-trixie
# The app never runs pip, and the old urllib3, msgpack and setuptools it vendors fail image scans.
RUN python -m pip uninstall -y -q --root-user-action=ignore pip && useradd --system --uid 10001 app
WORKDIR /srv
COPY --from=build /srv/.venv .venv
COPY alembic.ini ./
COPY migrations migrations
COPY app app
# The worker reports these checks as metrics; the load test runs the same file.
COPY ops/load/check.sql ops/load/check.sql
# deploy.sh cleans up old images by this label, so it never touches another project's.
LABEL org.opencontainers.image.title=eventhub
ARG RELEASE=dev
ENV PATH=/srv/.venv/bin:$PATH PYTHONUNBUFFERED=1 RELEASE=$RELEASE
USER app
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=3s --start-period=20s --retries=3 \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health/live', timeout=2)"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log", "--timeout-keep-alive", "60", "--timeout-graceful-shutdown", "20"]
