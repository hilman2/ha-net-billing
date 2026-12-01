# Copyright (c) 2026 Manuel Hilgert <hilman2@gmail.com>
"""Set up a meter pair, and change everything about it later.

The config flow and the options flow share their steps: the meters, the
interval and the price modes on the first page, then one page per side that
has a price. There are no presets per country or tariff; every value is the
user's to set.
"""

from __future__ import annotations

from collections.abc import Callable
from collections.abc import Coroutine
from collections.abc import Mapping
from typing import Any

import probatio
from homeassistant.components.sensor import SensorDeviceClass
from homeassistant.const import CONF_NAME
from homeassistant.data_entry_flow import section
from homeassistant.helpers import selector
from homeassistant.helpers.schema_config_entry_flow import SchemaCommonFlowHandler
from homeassistant.helpers.schema_config_entry_flow import SchemaConfigFlowHandler
from homeassistant.helpers.schema_config_entry_flow import SchemaFlowError
from homeassistant.helpers.schema_config_entry_flow import SchemaFlowFormStep
from homeassistant.helpers.schema_config_entry_flow import SchemaOptionsFlowHandler

from .const import CONF_ADVANCED
from .const import CONF_BOOKING_LEAD
from .const import CONF_EXPORT_ENTITY
from .const import CONF_IMPORT_ENTITY
from .const import CONF_INTERVAL
from .const import DEFAULT_BOOKING_LEAD
from .const import DEFAULT_INTERVAL
from .const import DOMAIN
from .const import MAX_BOOKING_LEAD
from .const import MIN_BOOKING_LEAD
from .const import PriceMode
from .const import Side
from .const import conf_price
from .const import conf_price_addend
from .const import conf_price_entity
from .const import conf_price_factor
from .const import conf_price_mode
from .ledger import VALID_INTERVALS

_METER = selector.EntitySelector(
    selector.EntitySelectorConfig(domain="sensor", device_class=SensorDeviceClass.ENERGY)
)
_PRICE_ENTITY = selector.EntitySelector(
    selector.EntitySelectorConfig(domain=["sensor", "number", "input_number"])
)
_PRICE_MODE = selector.SelectSelector(
    selector.SelectSelectorConfig(
        options=[mode.value for mode in PriceMode],
        translation_key="price_mode",
        mode=selector.SelectSelectorMode.LIST,
    )
)
_INTERVAL = selector.SelectSelector(
    selector.SelectSelectorConfig(
        options=["5", "15", "30", "60"],
        translation_key="interval",
        # Any length that tiles an hour can be typed in; the list holds the
        # common ones.
        custom_value=True,
        mode=selector.SelectSelectorMode.DROPDOWN,
    )
)
_LEAD = selector.NumberSelector(
    selector.NumberSelectorConfig(
        min=MIN_BOOKING_LEAD,
        max=MAX_BOOKING_LEAD,
        step=1,
        unit_of_measurement="s",
        mode=selector.NumberSelectorMode.BOX,
    )
)
_AMOUNT = selector.NumberSelector(
    selector.NumberSelectorConfig(step="any", mode=selector.NumberSelectorMode.BOX)
)


def _meter_fields() -> dict[Any, Any]:
    return {
        probatio.Required(CONF_IMPORT_ENTITY): _METER,
        probatio.Required(CONF_EXPORT_ENTITY): _METER,
        probatio.Required(CONF_INTERVAL, default=str(DEFAULT_INTERVAL)): _INTERVAL,
        probatio.Required(conf_price_mode(Side.IMPORT), default=PriceMode.NONE.value): _PRICE_MODE,
        probatio.Required(conf_price_mode(Side.EXPORT), default=PriceMode.NONE.value): _PRICE_MODE,
        probatio.Required(CONF_ADVANCED): section(
            probatio.Schema(
                {probatio.Required(CONF_BOOKING_LEAD, default=DEFAULT_BOOKING_LEAD): _LEAD}
            ),
            {"collapsed": True},
        ),
    }


USER_SCHEMA = probatio.Schema(
    {probatio.Required(CONF_NAME): selector.TextSelector(), **_meter_fields()}
)
INIT_SCHEMA = probatio.Schema(_meter_fields())


async def _validate_meters(
    handler: SchemaCommonFlowHandler, user_input: dict[str, Any]
) -> dict[str, Any]:
    """Refuse a pair that cannot be netted or that another entry already nets."""
    import_entity, export_entity = user_input[CONF_IMPORT_ENTITY], user_input[CONF_EXPORT_ENTITY]
    if import_entity == export_entity:
        raise SchemaFlowError("same_entity")
    try:
        interval = int(str(user_input[CONF_INTERVAL]).strip())
    except ValueError:
        raise SchemaFlowError("invalid_interval") from None
    if interval not in VALID_INTERVALS:
        raise SchemaFlowError("invalid_interval")
    # The booking has to come before the boundary it closes and after the
    # one before it, or two bookings would fall into one interval.
    lead = float(user_input.get(CONF_ADVANCED, {}).get(CONF_BOOKING_LEAD, DEFAULT_BOOKING_LEAD))
    if lead * 2 >= interval * 60:
        raise SchemaFlowError("lead_too_long")

    parent = handler.parent_handler
    own_entry_id = (
        parent.config_entry.entry_id if isinstance(parent, SchemaOptionsFlowHandler) else None
    )
    for entry in parent.hass.config_entries.async_entries(DOMAIN):
        if entry.entry_id == own_entry_id:
            continue
        if (entry.options.get(CONF_IMPORT_ENTITY), entry.options.get(CONF_EXPORT_ENTITY)) == (
            import_entity,
            export_entity,
        ):
            raise SchemaFlowError("duplicate_pair")
    return {**user_input, CONF_INTERVAL: str(interval)}


def _price_schema(
    side: Side,
) -> Callable[[SchemaCommonFlowHandler], Coroutine[Any, Any, probatio.Schema]]:
    """The schema of the price page of ``side``, which depends on its mode."""

    async def schema(handler: SchemaCommonFlowHandler) -> probatio.Schema:
        currency = handler.parent_handler.hass.config.currency
        per_kwh = selector.NumberSelector(
            selector.NumberSelectorConfig(
                step="any",
                unit_of_measurement=f"{currency}/kWh",
                mode=selector.NumberSelectorMode.BOX,
            )
        )
        if handler.options.get(conf_price_mode(side)) == PriceMode.FIXED:
            return probatio.Schema({probatio.Required(conf_price(side)): per_kwh})
        return probatio.Schema(
            {
                probatio.Required(conf_price_entity(side)): _PRICE_ENTITY,
                probatio.Required(conf_price_factor(side), default=1.0): _AMOUNT,
                probatio.Required(conf_price_addend(side), default=0.0): per_kwh,
            }
        )

    return schema


async def _after_meters(options: dict[str, Any]) -> str | None:
    if options.get(conf_price_mode(Side.IMPORT), PriceMode.NONE) != PriceMode.NONE:
        return "import_price"
    return await _after_import_price(options)


async def _after_import_price(options: dict[str, Any]) -> str | None:
    if options.get(conf_price_mode(Side.EXPORT), PriceMode.NONE) != PriceMode.NONE:
        return "export_price"
    return None


_PRICE_STEPS = {
    "import_price": SchemaFlowFormStep(_price_schema(Side.IMPORT), next_step=_after_import_price),
    "export_price": SchemaFlowFormStep(_price_schema(Side.EXPORT)),
}

CONFIG_FLOW = {
    "user": SchemaFlowFormStep(
        USER_SCHEMA, validate_user_input=_validate_meters, next_step=_after_meters
    ),
    **_PRICE_STEPS,
}

OPTIONS_FLOW = {
    "init": SchemaFlowFormStep(
        INIT_SCHEMA, validate_user_input=_validate_meters, next_step=_after_meters
    ),
    **_PRICE_STEPS,
}


class NetBillingConfigFlow(SchemaConfigFlowHandler, domain=DOMAIN):
    """Config flow for one meter pair."""

    config_flow = CONFIG_FLOW
    options_flow = OPTIONS_FLOW
    options_flow_reloads = True

    def async_config_entry_title(self, options: Mapping[str, Any]) -> str:
        """The name the user gave."""
        return str(options[CONF_NAME])
