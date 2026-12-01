# Copyright (c) 2026 Manuel Hilgert <hilman2@gmail.com>
"""Net Billing: grid import and export netted per interval, as utilities bill them."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from .const import Settings
from .engine import STORAGE_VERSION
from .engine import NettingEngine
from .engine import storage_key

PLATFORMS = [Platform.SENSOR]

type NetBillingConfigEntry = ConfigEntry[NettingEngine]


async def async_setup_entry(hass: HomeAssistant, entry: NetBillingConfigEntry) -> bool:
    """Start netting the meters of ``entry``."""
    engine = NettingEngine(hass, entry, Settings.from_options(entry.options))
    await engine.async_start()
    entry.runtime_data = engine
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: NetBillingConfigEntry) -> bool:
    """Stop netting and keep the ledger for the next start."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.async_stop()
    return unloaded


async def async_remove_entry(hass: HomeAssistant, entry: NetBillingConfigEntry) -> None:
    """Delete the ledger of a removed entry."""
    await Store[dict[str, object]](
        hass, STORAGE_VERSION, storage_key(entry.entry_id)
    ).async_remove()
