# Copyright (c) 2026 Manuel Hilgert <hilman2@gmail.com>
"""Constants and the settings of one config entry."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Any

DOMAIN = "net_billing"

CONF_IMPORT_ENTITY = "import_entity"
CONF_EXPORT_ENTITY = "export_entity"
CONF_INTERVAL = "interval"
CONF_ADVANCED = "advanced"
CONF_BOOKING_LEAD = "booking_lead"
CONF_RULES = "rules"
CONF_EXPORT_OFFSET = "export_offset"
CONF_CREDIT = "credit"
CONF_CREDIT_RATIO = "credit_ratio"
CONF_CREDIT_MONTHS = "credit_months"

DEFAULT_INTERVAL = 15

#: Seconds before a boundary at which the interval is booked. See
#: ``docs/how-it-works.md`` for why the booking comes before the boundary.
DEFAULT_BOOKING_LEAD = 10
MIN_BOOKING_LEAD = 3
MAX_BOOKING_LEAD = 120

DEFAULT_EXPORT_OFFSET = 1.0
DEFAULT_CREDIT_RATIO = 1.0
#: Months a credit stays valid; 0 means it never expires.
DEFAULT_CREDIT_MONTHS = 0
MAX_CREDIT_MONTHS = 120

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


def conf_price_changes(side: Side) -> str:
    """Option key of the scheduled price changes of ``side``.

    The value is a list of dicts, each with ``start`` (ISO datetime with
    offset) and the terms it sets: ``price`` for a fixed price, ``factor``
    and ``addend`` for a price from an entity.
    """
    return f"{side}_price_changes"


@dataclass(frozen=True)
class PriceTerms:
    """The values that turn a price source into the price of one side.

    A fixed price is ``fixed``. A price from an entity is converted to the
    currency per kWh, then multiplied by ``factor`` and ``addend`` is added.
    That covers a spot price without fees, a price in cents and a price
    without tax.
    """

    fixed: float | None = None
    factor: float = 1.0
    addend: float = 0.0


@dataclass(frozen=True)
class PriceChange:
    """Terms that take over at ``start``."""

    start: datetime
    terms: PriceTerms

    def as_option(self) -> dict[str, Any]:
        """The form kept in the entry options."""
        terms = self.terms
        if terms.fixed is not None:
            return {"start": self.start.isoformat(), "price": terms.fixed}
        return {"start": self.start.isoformat(), "factor": terms.factor, "addend": terms.addend}


def read_price_changes(options: Mapping[str, Any], side: Side) -> list[PriceChange]:
    """The scheduled price changes of ``side``, earliest first.

    Changes that do not suit the current price mode are left out: a mode
    change on the first page drops them, but an entry can still hold them.
    """
    mode = options.get(conf_price_mode(side))
    changes = []
    for raw in options.get(conf_price_changes(side)) or []:
        try:
            start = datetime.fromisoformat(raw["start"])
            if start.tzinfo is None:
                continue
            if mode == PriceMode.FIXED and "price" in raw:
                terms = PriceTerms(fixed=float(raw["price"]))
            elif mode == PriceMode.ENTITY and "factor" in raw:
                terms = PriceTerms(factor=float(raw["factor"]), addend=float(raw["addend"]))
            else:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        changes.append(PriceChange(start, terms))
    return sorted(changes, key=lambda change: change.start)


@dataclass(frozen=True)
class Pricing:
    """How the price of one side is found, now and after each scheduled change."""

    mode: PriceMode
    entity: str | None = None
    terms: PriceTerms = PriceTerms()
    """The terms before the first change."""
    changes: tuple[PriceChange, ...] = ()
    """Earliest first."""

    def terms_at(self, moment: datetime) -> PriceTerms:
        """The terms that hold at ``moment``."""
        terms = self.terms
        for change in self.changes:
            if change.start > moment:
                break
            terms = change.terms
        return terms

    def next_change(self, moment: datetime) -> datetime | None:
        """The start of the first change after ``moment``, None if there is none."""
        return next((change.start for change in self.changes if change.start > moment), None)

    @classmethod
    def from_options(cls, options: Mapping[str, Any], side: Side) -> Pricing:
        """Read the pricing of ``side`` from the entry options."""
        try:
            mode = PriceMode(options.get(conf_price_mode(side), PriceMode.NONE))
        except ValueError:
            mode = PriceMode.NONE
        changes = tuple(read_price_changes(options, side))
        if mode is PriceMode.FIXED and options.get(conf_price(side)) is not None:
            return cls(
                mode, terms=PriceTerms(fixed=float(options[conf_price(side)])), changes=changes
            )
        if mode is PriceMode.ENTITY and options.get(conf_price_entity(side)):
            return cls(
                mode,
                entity=str(options[conf_price_entity(side)]),
                terms=PriceTerms(
                    factor=float(options.get(conf_price_factor(side), 1.0)),
                    addend=float(options.get(conf_price_addend(side), 0.0)),
                ),
                changes=changes,
            )
        return cls(PriceMode.NONE)


@dataclass(frozen=True)
class CreditRule:
    """How netted export is kept as a credit against later netted import."""

    ratio: float
    """kWh of credit per kWh of netted export."""
    months: int
    """Months a credit stays valid, 0 for no expiry."""


@dataclass(frozen=True)
class Settings:
    """Everything one config entry configures, read once from its options."""

    import_entity: str
    export_entity: str
    interval: int
    """Interval length in minutes."""
    booking_lead: float
    """Seconds before the boundary at which an interval is booked."""
    export_offset: float
    """kWh of import that one kWh of export offsets within an interval."""
    credit: CreditRule | None
    """None while netted export is not kept as a credit."""
    import_pricing: Pricing
    export_pricing: Pricing

    @classmethod
    def from_options(cls, options: Mapping[str, Any]) -> Settings:
        """Read the settings from the entry options."""
        advanced = options.get(CONF_ADVANCED) or {}
        rules = options.get(CONF_RULES) or {}
        credit = None
        if rules.get(CONF_CREDIT):
            credit = CreditRule(
                ratio=float(rules.get(CONF_CREDIT_RATIO, DEFAULT_CREDIT_RATIO)),
                months=int(rules.get(CONF_CREDIT_MONTHS, DEFAULT_CREDIT_MONTHS)),
            )
        return cls(
            import_entity=str(options[CONF_IMPORT_ENTITY]),
            export_entity=str(options[CONF_EXPORT_ENTITY]),
            interval=int(options.get(CONF_INTERVAL, DEFAULT_INTERVAL)),
            booking_lead=float(advanced.get(CONF_BOOKING_LEAD, DEFAULT_BOOKING_LEAD)),
            export_offset=float(rules.get(CONF_EXPORT_OFFSET, DEFAULT_EXPORT_OFFSET)),
            credit=credit,
            import_pricing=Pricing.from_options(options, Side.IMPORT),
            export_pricing=Pricing.from_options(options, Side.EXPORT),
        )

    def pricing(self, side: Side) -> Pricing:
        """The pricing of ``side``."""
        return self.import_pricing if side is Side.IMPORT else self.export_pricing
