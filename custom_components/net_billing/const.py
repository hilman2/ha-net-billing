# Copyright (c) 2026 Manuel Hilgert <hilman2@gmail.com>
"""Constants and the settings of one config entry."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

DOMAIN = "net_billing"

CONF_IMPORT_ENTITY = "import_entity"
CONF_EXPORT_ENTITY = "export_entity"
CONF_INTERVAL = "interval"
CONF_ADVANCED = "advanced"
CONF_BOOKING_LEAD = "booking_lead"

DEFAULT_INTERVAL = 15

#: Seconds before a boundary at which the interval is booked. See
#: ``docs/how-it-works.md`` for why the booking comes before the boundary.
DEFAULT_BOOKING_LEAD = 10
MIN_BOOKING_LEAD = 3
MAX_BOOKING_LEAD = 120

#: Seconds the booking waits when a source reported just before it, so that
#: the other source of the same device can report too. Must stay below
#: ``MIN_BOOKING_LEAD``, or a deferred booking would fall after the boundary.
PAIR_WAIT_SECONDS = 1.0


class Side(StrEnum):
    """The two directions at the grid connection."""

    IMPORT = "import"
    EXPORT = "export"


class PriceMode(StrEnum):
    """Where the price of one side comes from."""

    NONE = "none"
    FIXED = "fixed"
    ENTITY = "entity"


def conf_price_mode(side: Side) -> str:
    """Option key of the price mode of ``side``."""
    return f"{side}_price_mode"


def conf_price(side: Side) -> str:
    """Option key of the fixed price of ``side``."""
    return f"{side}_price"


def conf_price_entity(side: Side) -> str:
    """Option key of the price entity of ``side``."""
    return f"{side}_price_entity"


def conf_price_factor(side: Side) -> str:
    """Option key of the factor applied to the price entity of ``side``."""
    return f"{side}_price_factor"


def conf_price_addend(side: Side) -> str:
    """Option key of the amount added to the price entity of ``side``."""
    return f"{side}_price_addend"


@dataclass(frozen=True)
class Pricing:
    """How the price of one side is found.

    A price from an entity is converted to the currency per kWh, then
    multiplied by ``factor`` and ``addend`` is added. That covers a spot
    price without fees, a price in cents and a price without tax.
    """

    mode: PriceMode
    fixed: float | None = None
    entity: str | None = None
    factor: float = 1.0
    addend: float = 0.0

    @classmethod
    def from_options(cls, options: Mapping[str, Any], side: Side) -> Pricing:
        """Read the pricing of ``side`` from the entry options."""
        try:
            mode = PriceMode(options.get(conf_price_mode(side), PriceMode.NONE))
        except ValueError:
            mode = PriceMode.NONE
        if mode is PriceMode.FIXED and options.get(conf_price(side)) is not None:
            return cls(mode, fixed=float(options[conf_price(side)]))
        if mode is PriceMode.ENTITY and options.get(conf_price_entity(side)):
            return cls(
                mode,
                entity=str(options[conf_price_entity(side)]),
                factor=float(options.get(conf_price_factor(side), 1.0)),
                addend=float(options.get(conf_price_addend(side), 0.0)),
            )
        return cls(PriceMode.NONE)


@dataclass(frozen=True)
class Settings:
    """Everything one config entry configures, read once from its options."""

    import_entity: str
    export_entity: str
    interval: int
    """Interval length in minutes."""
    booking_lead: float
    """Seconds before the boundary at which an interval is booked."""
    import_pricing: Pricing
    export_pricing: Pricing

    @classmethod
    def from_options(cls, options: Mapping[str, Any]) -> Settings:
        """Read the settings from the entry options."""
        advanced = options.get(CONF_ADVANCED) or {}
        return cls(
            import_entity=str(options[CONF_IMPORT_ENTITY]),
            export_entity=str(options[CONF_EXPORT_ENTITY]),
            interval=int(options.get(CONF_INTERVAL, DEFAULT_INTERVAL)),
            booking_lead=float(advanced.get(CONF_BOOKING_LEAD, DEFAULT_BOOKING_LEAD)),
            import_pricing=Pricing.from_options(options, Side.IMPORT),
            export_pricing=Pricing.from_options(options, Side.EXPORT),
        )

    def pricing(self, side: Side) -> Pricing:
        """The pricing of ``side``."""
        return self.import_pricing if side is Side.IMPORT else self.export_pricing
