# ha-net-billing

Home Assistant custom integration (HACS, domain `net_billing`, name "Net
Billing"). It nets two energy meters, grid import and grid export, per
clock-aligned interval and offers the billed quantities, optionally priced,
as sensors for the Energy dashboard. UI setup only, no YAML. Origin:
hilman2/ha-sunspec2#200.

## Status

Alpha (before 1.0): smoke tests only (seconds), no backward compatibility, no
migrations. Rules in the global CLAUDE.md. The GitHub repo is public, MIT
licensed.

## Commands

- `just setup`: create `.venv` (Python 3.14) with the Home Assistant release
  CI resolves. Run once, and again after a new HA release.
- `just fast`: ruff check, ruff format check, `mypy --strict`, smoke tests.
  About 2 s with a warm mypy cache, about 6 s cold.
- `just docker`: the same checks in a clean container, installed as CI
  installs them.
- `just ha` / `just ha-down`: development Home Assistant (latest stable image)
  on http://localhost:8123 with the integration mounted read-only and demo
  meters from `dev/configuration.yaml`. State lives in `dev/config/`
  (git-ignored, owned by root because the container runs as root).

The Home Assistant version is written down nowhere.
`.github/scripts/resolve_ha_versions.py` picks the newest
`pytest-homeassistant-custom-component` that pins a final HA release; CI,
`just setup` and the test image all call it. pytest 9 works with it (checked
with HA 2026.10.4), so the two-step install of ha-sunspec2 is not needed.

## Structure

- `custom_components/net_billing/ledger.py`: the arithmetic, free of Home
  Assistant: interval grid in local time, netting, price average, stored form.
  Tests for it need no `hass`.
- `engine.py`: Home Assistant glue. Watches meters and price entities, books
  each interval `booking_lead` seconds before its boundary, keeps the ledger in
  a `Store` (`net_billing.<entry_id>`).
- `sensor.py`: the sensors, all fed by the engine; some exist only with a
  price or an energy credit.
- `config_flow.py`: config and options flow share their steps
  (`SchemaConfigFlowHandler`). Everything lives in `entry.options`.
- `translations/`: en, de, es. No `strings.json`; edit all three.
- `brand/`: icon and logo, light and dark, rendered from `assets/icon.svg` by
  `just brand` (`assets/render_brand.py`, Chromium via Playwright, font Lato).
  Home Assistant 2026.x and HACS take them from here; nothing goes to the
  home-assistant/brands repo.
- `docs/`: `configuration.md` (reference), `how-it-works.md` (explanation).
  The README is the entry point.

## Conventions

- Home Assistant 2026.x validates schemas with `probatio`, not voluptuous.
- Sensors are booked before the boundary on purpose, not external
  statistics. The reasoning is in `docs/how-it-works.md`; do not reverse it
  without reading it.
- No presets per country or tariff (owner's decision). New rules become
  options the user sets.
- CI (`.github/workflows/ci.yml`) runs on every pull request: the checks of
  `just fast`, hassfest and the HACS validation. Every job is skipped if the
  repo is made private again.
