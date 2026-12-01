# Copyright (c) 2026 Manuel Hilgert <hilman2@gmail.com>
"""Set up through the UI, book intervals on time, survive a reload."""

from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from custom_components.net_billing.const import DOMAIN

IMPORT = "sensor.grid_import"
EXPORT = "sensor.grid_export"
PRICE = "sensor.spot_price"
BERLIN = ZoneInfo("Europe/Berlin")
RULES = {"export_offset": 1.0, "credit": False, "credit_ratio": 1.0, "credit_months": 0}


def _meters(hass: HomeAssistant, import_kwh: float, export_wh: float) -> None:
    """Set the import meter in kWh and the export meter in Wh."""
    hass.states.async_set(
        IMPORT, str(import_kwh), {"unit_of_measurement": "kWh", "device_class": "energy"}
    )
    hass.states.async_set(
        EXPORT, str(export_wh), {"unit_of_measurement": "Wh", "device_class": "energy"}
    )


def _state(hass: HomeAssistant, entity_id: str) -> str:
    state = hass.states.get(entity_id)
    assert state is not None, entity_id
    return state.state


def _fields(result: Any) -> Any:
    schema = result["data_schema"]
    assert schema is not None
    return schema.schema


async def _at(hass: HomeAssistant, freezer, local: datetime) -> None:
    moment = local.replace(tzinfo=BERLIN)
    freezer.move_to(moment)
    async_fire_time_changed(hass, moment)
    await hass.async_block_till_done()


async def test_config_flow_with_a_price_entity(hass: HomeAssistant):
    hass.states.async_set(PRICE, "250", {"unit_of_measurement": "EUR/MWh"})
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": config_entries.SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "name": "Grid",
            "import_entity": IMPORT,
            "export_entity": IMPORT,
            "interval": "15",
            "import_price_mode": "entity",
            "export_price_mode": "none",
            "rules": RULES,
            "advanced": {"booking_lead": 10},
        },
    )
    assert result["errors"] == {"base": "same_entity"}

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {
            "name": "Grid",
            "import_entity": IMPORT,
            "export_entity": EXPORT,
            "interval": "15",
            "import_price_mode": "entity",
            "export_price_mode": "none",
            "rules": RULES,
            "advanced": {"booking_lead": 10},
        },
    )
    assert result["step_id"] == "import_price"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"],
        {"import_price_entity": PRICE, "import_price_factor": 1.0, "import_price_addend": 0.05},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Grid"
    assert result["options"]["import_price_entity"] == PRICE


@pytest.fixture
async def berlin(hass: HomeAssistant):
    await hass.config.async_set_time_zone("Europe/Berlin")
    hass.config.currency = "EUR"


async def test_books_each_interval_before_its_boundary_and_keeps_the_ledger(
    hass: HomeAssistant, freezer, berlin
):
    await _at(hass, freezer, datetime(2026, 6, 1, 10, 1))
    _meters(hass, 100.0, 50_000.0)
    # 250 EUR/MWh is 0.25 EUR/kWh, plus 0.05 surcharge.
    hass.states.async_set(PRICE, "250", {"unit_of_measurement": "EUR/MWh"})
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Grid",
        options={
            "name": "Grid",
            "import_entity": IMPORT,
            "export_entity": EXPORT,
            "interval": "15",
            "import_price_mode": "entity",
            "import_price_entity": PRICE,
            "import_price_factor": 1.0,
            "import_price_addend": 0.05,
            "export_price_mode": "fixed",
            "export_price": 0.08,
            "advanced": {"booking_lead": 10},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # 1.0 kWh import and 0.2 kWh export by 10:10, booked at 10:14:50.
    await _at(hass, freezer, datetime(2026, 6, 1, 10, 10))
    _meters(hass, 101.0, 50_200.0)
    assert _state(hass, "sensor.grid_current_interval_balance") == "0.8"
    await _at(hass, freezer, datetime(2026, 6, 1, 10, 14, 49))
    assert _state(hass, "sensor.grid_netted_grid_import") == "0.0"
    await _at(hass, freezer, datetime(2026, 6, 1, 10, 14, 50))
    assert float(_state(hass, "sensor.grid_netted_grid_import")) == pytest.approx(0.8)
    assert float(_state(hass, "sensor.grid_netted_import_cost")) == pytest.approx(0.24)

    # The next interval exports 1.5 kWh against 0.5 kWh import.
    await _at(hass, freezer, datetime(2026, 6, 1, 10, 20))
    _meters(hass, 101.5, 51_700.0)
    await _at(hass, freezer, datetime(2026, 6, 1, 10, 29, 50))
    assert float(_state(hass, "sensor.grid_netted_grid_export")) == pytest.approx(1.0)
    assert float(_state(hass, "sensor.grid_netted_export_compensation")) == pytest.approx(0.08)

    # A reload keeps the totals and the open interval.
    await _at(hass, freezer, datetime(2026, 6, 1, 10, 35))
    _meters(hass, 102.0, 51_700.0)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert float(_state(hass, "sensor.grid_netted_grid_export")) == pytest.approx(1.0)
    await _at(hass, freezer, datetime(2026, 6, 1, 10, 44, 50))
    assert float(_state(hass, "sensor.grid_netted_grid_import")) == pytest.approx(1.3)
    assert dt_util.get_default_time_zone() == BERLIN


async def test_a_scheduled_price_change_prices_the_intervals_after_it(
    hass: HomeAssistant, freezer, berlin
):
    await _at(hass, freezer, datetime(2026, 6, 1, 10, 1))
    _meters(hass, 100.0, 50_000.0)
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="Grid",
        options={
            "name": "Grid",
            "import_entity": IMPORT,
            "export_entity": EXPORT,
            "interval": "15",
            "import_price_mode": "fixed",
            "import_price": 0.30,
            "export_price_mode": "none",
            "rules": {**RULES, "credit": True},
            "advanced": {"booking_lead": 10},
        },
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    result = await hass.config_entries.options.async_init(entry.entry_id)
    meters = {
        "import_entity": IMPORT,
        "export_entity": EXPORT,
        "interval": "15",
        "import_price_mode": "fixed",
        "export_price_mode": "none",
        "rules": {**RULES, "credit": True},
        "advanced": {"booking_lead": 10},
    }
    result = await hass.config_entries.options.async_configure(result["flow_id"], meters)
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"import_price": 0.30}
    )
    assert result["step_id"] == "import_price_changes"
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"change_from": "2026-06-01 10:00:00", "change_price": 0.40}
    )
    assert result["errors"] == {"base": "change_in_past"}
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"change_from": "2026-06-01 10:30:00", "change_price": 0.40}
    )
    # The page comes again for the next change; leaving it empty goes on.
    assert result["step_id"] == "import_price_changes"
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert "_add_another" not in entry.options

    # 1.0 kWh before the change at 0.30, then 1.0 kWh after it at 0.40.
    await _at(hass, freezer, datetime(2026, 6, 1, 10, 10))
    _meters(hass, 101.0, 50_000.0)
    await _at(hass, freezer, datetime(2026, 6, 1, 10, 29, 50))
    await _at(hass, freezer, datetime(2026, 6, 1, 10, 30))
    await _at(hass, freezer, datetime(2026, 6, 1, 10, 40))
    _meters(hass, 102.0, 50_000.0)
    await _at(hass, freezer, datetime(2026, 6, 1, 10, 44, 50))
    assert float(_state(hass, "sensor.grid_netted_import_cost")) == pytest.approx(0.70)
    assert _state(hass, "sensor.grid_energy_credit") == "0.0"
    assert float(_state(hass, "sensor.grid_billed_grid_import")) == pytest.approx(2.0)

    # Once the change has passed, the price page shows its price and the
    # list holds only changes still to come.
    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], meters)
    shown = {str(key): key.description["suggested_value"] for key in _fields(result)}
    assert shown == {"import_price": 0.40}
    result = await hass.config_entries.options.async_configure(result["flow_id"], shown)
    assert "keep_changes" not in {str(key) for key in _fields(result)}
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert entry.options["import_price"] == 0.40
    assert entry.options["import_price_changes"] == []
