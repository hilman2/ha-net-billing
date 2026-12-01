# Copyright (c) 2026 Manuel Hilgert <hilman2@gmail.com>
"""Set up a meter pair, and change everything about it later.

The config flow and the options flow share their steps: the meters, the
interval, the netting rules and the price modes on the first page, then one
page per side that has a price. The options flow adds a page per priced side
for price changes scheduled ahead. There are no presets per country or
tariff; every value is the user's to set.
"""

from __future__ import annotations

from collections.abc import Callable
from collections.abc import Coroutine
from collections.abc import Mapping
from datetime import datetime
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
from homeassistant.util import dt as dt_util

from .const import CONF_ADVANCED
from .const import CONF_BOOKING_LEAD
from .const import CONF_CREDIT
from .const import CONF_CREDIT_MONTHS
from .const import CONF_CREDIT_RATIO
from .const import CONF_EXPORT_ENTITY
from .const import CONF_EXPORT_OFFSET
from .const import CONF_IMPORT_ENTITY
from .const import CONF_INTERVAL
from .const import CONF_RULES
from .const import DEFAULT_BOOKING_LEAD
from .const import DEFAULT_CREDIT_MONTHS
from .const import DEFAULT_CREDIT_RATIO
from .const import DEFAULT_EXPORT_OFFSET
from .const import DEFAULT_INTERVAL
from .const import DOMAIN
from .const import MAX_BOOKING_LEAD
from .const import MAX_CREDIT_MONTHS
from .const import MIN_BOOKING_LEAD
from .const import PriceChange
from .const import PriceMode
from .const import PriceTerms
from .const import Side
from .const import conf_price
from .const import conf_price_addend
from .const import conf_price_changes
from .const import conf_price_entity
from .const import conf_price_factor
from .const import conf_price_mode
from .const import read_price_changes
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
_MONTHS = selector.NumberSelector(
    selector.NumberSelectorConfig(
        min=0,
        max=MAX_CREDIT_MONTHS,
        step=1,
        mode=selector.NumberSelectorMode.BOX,
    )
)

#: Fields of the page for scheduled price changes. They describe one change
#: to add and are not kept in the options themselves.
CHANGE_KEEP = "keep_changes"
CHANGE_FROM = "change_from"
CHANGE_PRICE = "change_price"
CHANGE_FACTOR = "change_factor"
CHANGE_ADDEND = "change_addend"

#: Set by the page for scheduled price changes when it added one, so that the
#: page comes again for the next. Removed before the options are saved.
_ADD_ANOTHER = "_add_another"


def _meter_fields() -> dict[Any, Any]:
    return {
        probatio.Required(CONF_IMPORT_ENTITY): _METER,
        probatio.Required(CONF_EXPORT_ENTITY): _METER,
        probatio.Required(CONF_INTERVAL, default=str(DEFAULT_INTERVAL)): _INTERVAL,
        probatio.Required(conf_price_mode(Side.IMPORT), default=PriceMode.NONE.value): _PRICE_MODE,
        probatio.Required(conf_price_mode(Side.EXPORT), default=PriceMode.NONE.value): _PRICE_MODE,
        probatio.Required(CONF_RULES): section(
            probatio.Schema(
                {
                    probatio.Required(CONF_EXPORT_OFFSET, default=DEFAULT_EXPORT_OFFSET): _AMOUNT,
                    probatio.Required(CONF_CREDIT, default=False): selector.BooleanSelector(),
                    probatio.Required(CONF_CREDIT_RATIO, default=DEFAULT_CREDIT_RATIO): _AMOUNT,
                    probatio.Required(CONF_CREDIT_MONTHS, default=DEFAULT_CREDIT_MONTHS): _MONTHS,
                }
            ),
            {"collapsed": True},
        ),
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


async def _init_schema(handler: SchemaCommonFlowHandler) -> probatio.Schema:
    _fold_past_changes(handler.options, dt_util.utcnow())
    return probatio.Schema(_meter_fields())


def _fold_past_changes(options: dict[str, Any], now: datetime) -> None:
    """Make the latest change that has started the price of its side, and drop it.

    The price pages then show the price that holds now, and the list of
    changes holds only those still to come. Folding the same options twice
    changes nothing.
    """
    for side in Side:
        changes = read_price_changes(options, side)
        past = [change for change in changes if change.start <= now]
        if not past:
            continue
        terms = past[-1].terms
        if terms.fixed is not None:
            options[conf_price(side)] = terms.fixed
        else:
            options[conf_price_factor(side)] = terms.factor
            options[conf_price_addend(side)] = terms.addend
        options[conf_price_changes(side)] = [
            change.as_option() for change in changes if change.start > now
        ]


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
    rules = user_input.get(CONF_RULES, {})
    if float(rules.get(CONF_EXPORT_OFFSET, DEFAULT_EXPORT_OFFSET)) <= 0:
        raise SchemaFlowError("invalid_offset")
    if float(rules.get(CONF_CREDIT_RATIO, DEFAULT_CREDIT_RATIO)) <= 0:
        raise SchemaFlowError("invalid_credit_ratio")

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

    cleaned = {
        **user_input,
        CONF_INTERVAL: str(interval),
        CONF_RULES: {**rules, CONF_CREDIT_MONTHS: int(rules.get(CONF_CREDIT_MONTHS, 0))},
    }
    for side in Side:
        # Scheduled changes set the terms of one price mode; under another
        # mode they mean nothing.
        if handler.options.get(conf_price_mode(side)) != user_input[conf_price_mode(side)]:
            cleaned[conf_price_changes(side)] = []
    return cleaned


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


def _change_label(change: PriceChange, currency: str) -> str:
    when = dt_util.as_local(change.start).strftime("%Y-%m-%d %H:%M")
    terms = change.terms
    if terms.fixed is not None:
        return f"{when}: {terms.fixed:g} {currency}/kWh"
    return f"{when}: × {terms.factor:g} + {terms.addend:g} {currency}/kWh"


def _changes_schema(
    side: Side,
) -> Callable[[SchemaCommonFlowHandler], Coroutine[Any, Any, probatio.Schema]]:
    """The schema of the page for scheduled price changes of ``side``."""

    async def schema(handler: SchemaCommonFlowHandler) -> probatio.Schema:
        currency = handler.parent_handler.hass.config.currency
        changes = read_price_changes(handler.options, side)
        fields: dict[Any, Any] = {}
        if changes:
            fields[
                probatio.Optional(
                    CHANGE_KEEP, default=[change.start.isoformat() for change in changes]
                )
            ] = selector.SelectSelector(
                selector.SelectSelectorConfig(
                    options=[
                        selector.SelectOptionDict(
                            value=change.start.isoformat(), label=_change_label(change, currency)
                        )
                        for change in changes
                    ],
                    multiple=True,
                    mode=selector.SelectSelectorMode.LIST,
                )
            )
        fields[probatio.Optional(CHANGE_FROM)] = selector.DateTimeSelector()
        per_kwh = selector.NumberSelector(
            selector.NumberSelectorConfig(
                step="any",
                unit_of_measurement=f"{currency}/kWh",
                mode=selector.NumberSelectorMode.BOX,
            )
        )
        if handler.options.get(conf_price_mode(side)) == PriceMode.FIXED:
            fields[probatio.Optional(CHANGE_PRICE)] = per_kwh
        else:
            fields[probatio.Optional(CHANGE_FACTOR)] = _AMOUNT
            fields[probatio.Optional(CHANGE_ADDEND)] = per_kwh
        return probatio.Schema(fields)

    return schema


def _validate_changes(
    side: Side,
) -> Callable[[SchemaCommonFlowHandler, dict[str, Any]], Coroutine[Any, Any, dict[str, Any]]]:
    """Turn the page for scheduled price changes of ``side`` into its list of changes."""

    async def validate(
        handler: SchemaCommonFlowHandler, user_input: dict[str, Any]
    ) -> dict[str, Any]:
        changes = read_price_changes(handler.options, side)
        keep = set(user_input.get(CHANGE_KEEP, []))
        kept = {change.start: change for change in changes if change.start.isoformat() in keep}
        result: dict[str, Any] = {}
        if raw := user_input.get(CHANGE_FROM):
            local = dt_util.parse_datetime(raw)
            if local is None:
                raise SchemaFlowError("invalid_change_time")
            if local.tzinfo is None:
                local = local.replace(tzinfo=dt_util.get_default_time_zone())
            start = dt_util.as_utc(local)
            if start <= dt_util.utcnow():
                raise SchemaFlowError("change_in_past")
            if handler.options.get(conf_price_mode(side)) == PriceMode.FIXED:
                if user_input.get(CHANGE_PRICE) is None:
                    raise SchemaFlowError("change_without_price")
                terms = PriceTerms(fixed=float(user_input[CHANGE_PRICE]))
            else:
                current = PriceTerms(
                    factor=float(handler.options.get(conf_price_factor(side), 1.0)),
                    addend=float(handler.options.get(conf_price_addend(side), 0.0)),
                )
                factor, addend = user_input.get(CHANGE_FACTOR), user_input.get(CHANGE_ADDEND)
                if factor is None and addend is None:
                    raise SchemaFlowError("change_without_price")
                terms = PriceTerms(
                    factor=current.factor if factor is None else float(factor),
                    addend=current.addend if addend is None else float(addend),
                )
            kept[start] = PriceChange(start, terms)
            result[_ADD_ANOTHER] = True
        result[conf_price_changes(side)] = [kept[start].as_option() for start in sorted(kept)]
        return result

    return validate


def _next_step(
    after: str, steps: tuple[str, ...]
) -> Callable[[dict[str, Any]], Coroutine[Any, Any, str | None]]:
    """The step after ``after`` among ``steps``, skipping the pages of sides without a price."""

    async def next_step(options: dict[str, Any]) -> str | None:
        # ``options`` is the dict the flow saves, so the marker has to go
        # from it here, whichever way the flow goes on.
        if options.pop(_ADD_ANOTHER, False):
            return after
        following = steps[steps.index(after) + 1 :] if after in steps else steps
        for step in following:
            side = Side.IMPORT if step.startswith(Side.IMPORT) else Side.EXPORT
            if options.get(conf_price_mode(side), PriceMode.NONE) != PriceMode.NONE:
                return step
        return None

    return next_step


_CONFIG_PRICE_STEPS = ("import_price", "export_price")
_OPTIONS_PRICE_STEPS = (
    "import_price",
    "import_price_changes",
    "export_price",
    "export_price_changes",
)


def _price_steps(steps: tuple[str, ...]) -> dict[str, SchemaFlowFormStep]:
    flow = {}
    for step in steps:
        side = Side.IMPORT if step.startswith(Side.IMPORT) else Side.EXPORT
        if step.endswith("_changes"):
            flow[step] = SchemaFlowFormStep(
                _changes_schema(side),
                validate_user_input=_validate_changes(side),
                next_step=_next_step(step, steps),
            )
        else:
            flow[step] = SchemaFlowFormStep(_price_schema(side), next_step=_next_step(step, steps))
    return flow


CONFIG_FLOW = {
    "user": SchemaFlowFormStep(
        USER_SCHEMA,
        validate_user_input=_validate_meters,
        next_step=_next_step("user", _CONFIG_PRICE_STEPS),
    ),
    **_price_steps(_CONFIG_PRICE_STEPS),
}

OPTIONS_FLOW = {
    "init": SchemaFlowFormStep(
        _init_schema,
        validate_user_input=_validate_meters,
        next_step=_next_step("init", _OPTIONS_PRICE_STEPS),
    ),
    **_price_steps(_OPTIONS_PRICE_STEPS),
}


class NetBillingConfigFlow(SchemaConfigFlowHandler, domain=DOMAIN):
    """Config flow for one meter pair."""

    config_flow = CONFIG_FLOW
    options_flow = OPTIONS_FLOW
    options_flow_reloads = True

    def async_config_entry_title(self, options: Mapping[str, Any]) -> str:
        """The name the user gave."""
        return str(options[CONF_NAME])
