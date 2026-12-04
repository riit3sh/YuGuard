# YuGuard container. Every image is pinned by digest; the digests were read live with
#   docker pull <tag> && docker image inspect --format '{{index .RepoDigests 0}}' <tag>
# Python deps are installed from uv.lock with --frozen (exact versions and hashes).

# uv 0.12.5
FROM ghcr.io/astral-sh/uv:0.12.5@sha256:e85be844203885286c60ffad8a858d48afb6c5a5c237ca0e67f12e74b8f174b1 AS uv

# python:3.12.16-slim-trixie
FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /app
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev

# python:3.12.16-slim-trixie (same digest as the builder, so the venv's interpreter path matches)
FROM python:3.12.16-slim-trixie@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016 AS runtime
RUN useradd --create-home --uid 10001 --shell /usr/sbin/nologin yuguard
COPY --from=builder /opt/venv /opt/venv
WORKDIR /app
COPY pyproject.toml uv.lock ./
COPY src ./src
COPY policies ./policies
RUN mkdir -p /app/out && chown yuguard:yuguard /app/out
ARG GIT_SHA=unknown
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONPATH=/app/src \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    YUGUARD_GIT_SHA=$GIT_SHA
USER yuguard
ENTRYPOINT ["python", "-m", "yuguard"]
CMD ["run", "--out", "/app/out"]
