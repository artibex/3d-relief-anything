# relief-anything: web app, job runner and command line in one image. The default
# target is the standard image without AI; --target photo-ai adds the photo model.
# Base images are pinned by their multi-arch index digest (amd64 and arm64),
# read from the registries on 2026-12-22. Update tag and digest together.
ARG PYTHON_IMAGE=docker.io/library/python:3.13-slim-trixie@sha256:608ead88b4be5e5f73e861b3fc7cc07076c9565a907051140a252e4d7be36534
ARG UV_IMAGE=ghcr.io/astral-sh/uv:0.14.0@sha256:63f073253f2826c7776cfd6072c08003422c4ada0ed87c7edc734ad2358f2c7f

FROM ${UV_IMAGE} AS uv

# Common start of the build stages: uv and the lock file.
FROM ${PYTHON_IMAGE} AS build-base
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_PYTHON_DOWNLOADS=never UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy \
    UV_PROJECT_ENVIRONMENT=/app/.venv
WORKDIR /app
COPY pyproject.toml uv.lock ./

# Build stage: the virtual environment from the lock file, nothing else.
FROM build-base AS build
# Dependencies first, so source changes reuse this layer.
RUN uv sync --locked --no-dev --no-install-project
COPY README.md LICENSE ./
COPY src ./src
RUN uv sync --locked --no-dev --no-editable

# Photo AI: the third-party packages alone. Fixed times and hash-based bytecode
# give every release the same layer, so users do not download it again.
FROM build-base AS photo-deps
ENV UV_COMPILE_BYTECODE=0 PYTHONHASHSEED=0 SOURCE_DATE_EPOCH=0
RUN uv sync --locked --no-dev --extra photo-ai --no-install-project \
    && python -m compileall -q --invalidation-mode unchecked-hash /app/.venv/lib \
    && find /app/.venv -exec touch -h -d @0 {} +

# Photo AI: the app itself, as a small layer on top of those packages.
FROM photo-deps AS photo-app
ENV UV_COMPILE_BYTECODE=1
COPY README.md LICENSE ./
COPY src ./src
RUN uv pip install --no-deps --python /app/.venv/bin/python \
    --prefix /overlay/app/.venv .

# Photo AI: the BiRefNet-lite weights with their licence. The checksum pins the
# file; origin and terms are in LICENSES/birefnet/NOTICE.
FROM ${PYTHON_IMAGE} AS photo-model
ADD --checksum=sha256:5600024376f572a557870a5eb0afb1e5961636bef4e1e22132025467d0f03333 \
    https://github.com/ZhengPeng7/BiRefNet/releases/download/v1/BiRefNet-general-bb_swin_v1_tiny-epoch_232.onnx \
    /model/opt/relief/models/birefnet-lite.onnx
COPY LICENSES/birefnet/ /model/opt/relief/models/
RUN chmod -R u=rwX,go=rX /model && find /model -exec touch -h -d @0 {} +

# Runtime base of both images: no uv, no pip, no compiler.
FROM ${PYTHON_IMAGE} AS runtime-base
# CI passes a new value, so this layer picks up the latest security updates.
ARG SECURITY_REFRESH=none
# The fonts render text in SVG files. /data stays writable for any user id (1777):
# a new Docker volume copies these rights, and RELIEF_UID may be anybody.
RUN echo "refresh ${SECURITY_REFRESH}" \
    && apt-get update \
    && apt-get upgrade -y \
    && apt-get install -y --no-install-recommends fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/* \
    && python -m pip uninstall -y pip \
    && mkdir /data \
    && chmod 1777 /data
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

# Optional image with photo AI. Model, packages and app are separate layers,
# the most stable first; nothing is downloaded at run time.
FROM runtime-base AS photo-ai
COPY --link --from=photo-model /model/ /
COPY --link --from=photo-deps /app/.venv /app/.venv
COPY --from=photo-app /overlay/ /
ENV RELIEF_PHOTO_AI_MODEL=/opt/relief/models/birefnet-lite.onnx

# The standard image. It stays the last stage, so it is the default target.
FROM runtime-base AS standard
COPY --from=build /app/.venv /app/.venv
