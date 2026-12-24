# PrusaSlicer for the export tests (developer tool, not part of the app).
# Used by `make slicer-test`. Base image by digest and packages from a dated
# Debian snapshot, so every run slices with the same program.
FROM docker.io/library/debian:trixie-slim@sha256:faa19aad47c2bab02ff384beff2e98af8a452d6a089015a639b502e123d48979
# Date of the package state; raise it together with the digest.
ARG SNAPSHOT=20261223T000000Z
# apt verifies the signatures; a snapshot is older than its validity date.
RUN rm /etc/apt/sources.list.d/debian.sources \
    && for suite in "debian trixie" "debian trixie-updates" \
        "debian-security trixie-security"; do \
         printf 'deb [check-valid-until=no] http://snapshot.debian.org/archive/%s/%s %s main\n' \
           "${suite% *}" "${SNAPSHOT}" "${suite#* }"; \
       done > /etc/apt/sources.list \
    && apt-get -o Acquire::Retries=5 update \
    && apt-get -o Acquire::Retries=5 install -y --no-install-recommends \
       'prusa-slicer=2.9.2+dfsg-1*' \
    && rm -rf /var/lib/apt/lists/*
