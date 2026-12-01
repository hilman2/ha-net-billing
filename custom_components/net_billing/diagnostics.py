# Copyright (c) 2026 Manuel Hilgert <hilman2@gmail.com>
"""Diagnostics: the settings and the ledger of an entry."""

from __future__ import annotations

from typing import Any

from homeassistant.core import HomeAssistant

from . import NetBillingConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: NetBillingConfigEntry
) -> dict[str, Any]:
    """The options, the stored ledger and what the meters read now."""
    engine = entry.runtime_data
    booking = engine.ledger.last_booking
    return {
        "options": dict(entry.options),
        "ledger": engine.ledger.as_dict(),
        "readings_kwh": engine.readings(),
        "window_end": None if engine.window_end is None else engine.window_end.isoformat(),
        "last_booking": None
        if booking is None
        else {
            "start": booking.start.isoformat(),
            "end": booking.end.isoformat(),
            "outcome": str(booking.outcome),
            "net_kwh": booking.net_kwh,
            "credit_used": booking.credit_used,
            "credit_added": booking.credit_added,
            "import_price": booking.import_price,
            "export_price": booking.export_price,
        },
    }
