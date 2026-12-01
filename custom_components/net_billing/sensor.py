# Copyright (c) 2026 Manuel Hilgert <hilman2@gmail.com>
"""The netted totals, their cost, the energy credit and the balance of the open interval."""

from __future__ import annotations

from collections.abc import Callable
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.components.sensor import SensorEntity
from homeassistant.components.sensor import SensorEntityDescription
from homeassistant.components.sensor import SensorStateClass
from homeassistant.const import EntityCategory
from homeassistant.const import UnitOfEnergy
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import NetBillingConfigEntry
from .const import DOMAIN
from .const import PriceMode
from .const import Side
from .engine import NettingEngine


@dataclass(frozen=True, kw_only=True)
class NetBillingSensorDescription(SensorEntityDescription):
    """A sensor and where its value comes from."""

    value_fn: Callable[[NettingEngine], float | None]
    attributes_fn: Callable[[NettingEngine], Mapping[str, Any]] | None = None
    on_readings: bool = False
    """Whether the value changes with every meter reading, not only with a booking."""
    priced_side: Side | None = None
    """The sensor exists only while this side has a price."""
    needs_credit: bool = False
    """The sensor exists only while netted export is kept as a credit."""


def _rounded(value: float | None) -> float | None:
    """``value`` without the noise of float arithmetic."""
    return None if value is None else round(value, 6)


def _iso(moment: datetime | None) -> str | None:
    return None if moment is None else moment.isoformat()


def _interval_attributes(engine: NettingEngine) -> dict[str, Any]:
    return {
        "interval_start": _iso(engine.ledger.window_start),
        "interval_end": _iso(engine.window_end),
    }


def _last_interval_attributes(engine: NettingEngine) -> dict[str, Any]:
    booking = engine.ledger.last_booking
    if booking is None:
        return {}
    return {
        "interval_start": booking.start.isoformat(),
        "interval_end": booking.end.isoformat(),
        "outcome": str(booking.outcome),
        "import_price": _rounded(booking.import_price),
        "export_price": _rounded(booking.export_price),
        "credit_used": _rounded(booking.credit_used),
        "credit_added": _rounded(booking.credit_added),
    }


def _credit_attributes(engine: NettingEngine) -> dict[str, Any]:
    ledger = engine.ledger
    # The lots are sorted by expiry, and a credit that never expires is last.
    lot = ledger.credit_lots[0] if ledger.credit_lots else None
    return {
        "next_expiry": _iso(lot.expires if lot is not None else None),
        "next_expiry_kwh": None if lot is None or lot.expires is None else _rounded(lot.kwh),
        "expired": _rounded(ledger.credit_expired),
    }


def _last_net(engine: NettingEngine) -> float | None:
    booking = engine.ledger.last_booking
    return None if booking is None else booking.net_kwh


SENSORS: tuple[NetBillingSensorDescription, ...] = (
    NetBillingSensorDescription(
        key="netted_import",
        translation_key="netted_import",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=3,
        value_fn=lambda engine: engine.ledger.netted_import,
    ),
    NetBillingSensorDescription(
        key="netted_export",
        translation_key="netted_export",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=3,
        value_fn=lambda engine: engine.ledger.netted_export,
    ),
    NetBillingSensorDescription(
        key="billed_import",
        translation_key="billed_import",
        device_class=SensorDeviceClass.ENERGY,
        state_class=SensorStateClass.TOTAL_INCREASING,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=3,
        value_fn=lambda engine: engine.ledger.billed_import,
        needs_credit=True,
    ),
    NetBillingSensorDescription(
        key="energy_credit",
        translation_key="energy_credit",
        device_class=SensorDeviceClass.ENERGY_STORAGE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=3,
        value_fn=lambda engine: engine.ledger.credit,
        attributes_fn=_credit_attributes,
        needs_credit=True,
    ),
    NetBillingSensorDescription(
        key="import_cost",
        translation_key="import_cost",
        device_class=SensorDeviceClass.MONETARY,
        # Not total_increasing: a negative price lowers the cost.
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=2,
        value_fn=lambda engine: engine.ledger.import_cost,
        priced_side=Side.IMPORT,
    ),
    NetBillingSensorDescription(
        key="export_compensation",
        translation_key="export_compensation",
        device_class=SensorDeviceClass.MONETARY,
        state_class=SensorStateClass.TOTAL,
        suggested_display_precision=2,
        value_fn=lambda engine: engine.ledger.export_compensation,
        priced_side=Side.EXPORT,
    ),
    NetBillingSensorDescription(
        key="interval_balance",
        translation_key="interval_balance",
        device_class=SensorDeviceClass.ENERGY,
        # No state class: the balance goes up and down within an interval
        # and is not a quantity to sum.
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=3,
        value_fn=lambda engine: engine.current_net(),
        attributes_fn=_interval_attributes,
        on_readings=True,
    ),
    NetBillingSensorDescription(
        key="last_interval_balance",
        translation_key="last_interval_balance",
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        suggested_display_precision=3,
        entity_category=EntityCategory.DIAGNOSTIC,
        value_fn=_last_net,
        attributes_fn=_last_interval_attributes,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: NetBillingConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of one meter pair."""
    engine = entry.runtime_data
    settings = engine.settings
    async_add_entities(
        NetBillingSensor(engine, description)
        for description in SENSORS
        if (
            description.priced_side is None
            or settings.pricing(description.priced_side).mode is not PriceMode.NONE
        )
        and (not description.needs_credit or settings.credit is not None)
    )


class NetBillingSensor(SensorEntity):
    """One value of the netting engine."""

    entity_description: NetBillingSensorDescription
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, engine: NettingEngine, description: NetBillingSensorDescription) -> None:
        self.entity_description = description
        self._engine = engine
        entry = engine.entry
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            entry_type=DeviceEntryType.SERVICE,
        )
        if description.device_class is SensorDeviceClass.MONETARY:
            self._attr_native_unit_of_measurement = engine.hass.config.currency

    async def async_added_to_hass(self) -> None:
        """Follow the engine."""
        self.async_on_remove(
            self._engine.add_listener(
                self.async_write_ha_state, readings=self.entity_description.on_readings
            )
        )

    @property
    def native_value(self) -> float | None:
        """The value from the engine, without the noise of float arithmetic."""
        return _rounded(self.entity_description.value_fn(self._engine))

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Details of the interval, for the sensors that have them."""
        if self.entity_description.attributes_fn is None:
            return None
        return self.entity_description.attributes_fn(self._engine)
