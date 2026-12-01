# Copyright (c) 2026 Manuel Hilgert <hilman2@gmail.com>
# Local checks. CI runs the same steps, see .github/workflows/ci.yml.

set shell := ["bash", "-euo", "pipefail", "-c"]

bin := ".venv/bin"

# Lint, format check, mypy --strict and the smoke tests. A few seconds.
fast:
    {{bin}}/ruff check custom_components tests
    {{bin}}/ruff format --check custom_components tests
    {{bin}}/python -m mypy
    {{bin}}/python -m pytest tests -q --tb=short -p no:cacheprovider

# Create .venv with the Home Assistant version CI tests against.
setup:
    uv venv --allow-existing --python 3.14 .venv
    versions="$(python3 .github/scripts/resolve_ha_versions.py --channel stable)"; \
    ha="$(sed -n 's/^ha=//p' <<<"$versions")"; \
    phcc="$(sed -n 's/^phcc=//p' <<<"$versions")"; \
    echo "Home Assistant $ha, pytest-homeassistant-custom-component $phcc"; \
    uv pip install --python .venv "homeassistant==$ha" \
        "pytest-homeassistant-custom-component==$phcc" mypy ruff

# The same checks in a clean container, as CI installs them.
docker:
    docker compose -f tests/docker/compose.yml run --rm --build checks

# A Home Assistant with the integration and two demo meters on http://localhost:8123.
ha:
    docker compose -f dev/compose.yml up -d
    @echo "http://localhost:8123"

# Stop the development Home Assistant. Its state stays in dev/config.
ha-down:
    docker compose -f dev/compose.yml down

# Render the icon and the logo into the brand folder from assets/icon.svg.
# Needs the Lato font. CHROMIUM=<path> picks a browser other than Playwright's.
brand:
    uv run --no-project --with playwright python -I assets/render_brand.py
