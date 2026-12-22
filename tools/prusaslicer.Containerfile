# PrusaSlicer for the export tests (developer tool, not part of the app).
#   podman build -t relief-prusaslicer -f tools/prusaslicer.Containerfile tools
#   RELIEF_PRUSA_SLICER_IMAGE=relief-prusaslicer uv run pytest -m slicer
FROM docker.io/library/debian:trixie-slim
RUN apt-get update && apt-get install -y --no-install-recommends prusa-slicer
