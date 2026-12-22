# relief-anything: web app, job runner and command line in one image.
# Base images are pinned by their multi-arch index digest (amd64 and arm64),
# read from the registries on 2026-12-22. Update tag and digest together.
ARG PYTHON_IMAGE=docker.io/library/python:3.13-slim-trixie@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f

FROM ${UV_IMAGE} AS uv

# Build stage: the virtual environment from the lock file, nothing else.
FROM ${PYTHON_IMAGE} AS build
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock ./
# Dependencies first, so source changes reuse this layer.
RUN uv sync --locked --no-dev --no-install-project
COPY README.md LICENSE ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# Runtime stage: no uv, no pip, no compiler.
FROM ${PYTHON_IMAGE}
# CI passes a new value, so this layer picks up the latest security updates.
ARG SECURITY_REFRESH=none
# The fonts render text in SVG files; /data is writable for any user id.
RUN echo "refresh ${SECURITY_REFRESH}" \
    && apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall -y pip \
    && mkdir /data \
    && chmod 1777 /data
COPY --from=build /app/.venv /app/.venv
COPY docker/healthcheck.py /app/healthcheck.py
COPY LICENSE /app/LICENSE
ENV PATH=/app/.venv/bin:$PATH \
    HOME=/tmp \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    RELIEF_DATA_DIR=/data \
    RELIEF_HOST=0.0.0.0 \
    RELIEF_PORT=8000
USER 10001:10001
VOLUME /data
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD ["python", "/app/healthcheck.py"]
ENTRYPOINT ["relief-anything"]
CMD ["serve"]
