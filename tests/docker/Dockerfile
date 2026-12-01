# Copyright (c) 2026 Manuel Hilgert <hilman2@gmail.com>
# The checks in a clean environment, installed the way the CI workflow
# installs them. Use it when a local .venv and CI disagree.
FROM python:3.14-slim

# Home Assistant builds a few wheels that have no slim build.
RUN apt-get update \
    && apt-get install -y --no-install-recommends gcc \
    && rm -rf /var/lib/apt/lists/*

# Not root, so a test that writes next to the read-only source fails here
# as it would in CI.
RUN useradd --create-home --uid 1000 runner
USER runner
ENV PATH="/home/runner/.local/bin:${PATH}"

# Which Home Assistant: resolved from PyPI at build time by the script the
# workflow calls, so no version is written down here. Docker caches this
# layer; build with --no-cache to pick up a newer release.
ARG HA_CHANNEL=stable
COPY .github/scripts/resolve_ha_versions.py /tmp/resolve_ha_versions.py
RUN python /tmp/resolve_ha_versions.py --channel "${HA_CHANNEL}" > /tmp/versions \
    && HA=$(sed -n 's/^ha=//p' /tmp/versions) \
    && PHCC=$(sed -n 's/^phcc=//p' /tmp/versions) \
    && echo "Testing against homeassistant ${HA} via pytest-homeassistant-custom-component ${PHCC}" \
    && pip install --no-cache-dir --user \
        "homeassistant==${HA}" \
        "pytest-homeassistant-custom-component==${PHCC}" \
        mypy \
        ruff

WORKDIR /src
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PYTEST_ADDOPTS="-p no:cacheprovider" \
    MYPY_CACHE_DIR=/tmp/mypy \
    RUFF_CACHE_DIR=/tmp/ruff
