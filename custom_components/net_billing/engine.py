# Copyright (c) 2026 Manuel Hilgert <hilman2@gmail.com>
"""Feeds the ledger from Home Assistant and books each interval on time.

The engine watches the two meters and the price entities, and books the
open interval ``Settings.booking_lead`` seconds before each boundary of the
grid. ``docs/how-it-works.md`` says why the booking comes before the
boundary and what happens to readings that do not fit.

The ledger is written with every booking, before the sensors show it, so a
crash can lose an interval but never book one twice.
"""

from __future__ import annotations

import logging
import math
from collections.abc import Callable
from datetime import datetime
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_UNIT_OF_MEASUREMENT
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.const import STATE_UNKNOWN
from homeassistant.const import UnitOfEnergy
from homeassistant.core import CALLBACK_TYPE
from homeassistant.core import Event
from homeassistant.core import EventStateChangedData
from homeassistant.core import HomeAssistant
from homeassistant.core import callback
from homeassistant.helpers.event import async_call_later
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util
from homeassistant.util.unit_conversion import EnergyConverter

from .const import DOMAIN
from .const import PAIR_WAIT_SECONDS
from .const import PriceMode
from .const import Settings
from .const import Side
from .ledger import Booking
from .ledger import Ledger
from .ledger import Outcome
from .ledger import PriceAverage
from .ledger import floor_boundary
from .ledger import next_boundary

_LOGGER = logging.getLogger(__name__)

STORAGE_VERSION = 1

#: Seconds after a change of a price before the ledger is written. The price
#: average is the only thing a crash in between loses.
PRICE_SAVE_DELAY = 60


def storage_key(entry_id: str) -> str:
    """Key of the store that holds the ledger of an entry."""
    return f"{DOMAIN}.{entry_id}"


class NettingEngine:
    """Nets the two meters of one config entry, interval by interval."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, settings: Settings) -> None:
        self.hass = hass
        self.entry = entry
        self.settings = settings
        self.ledger = Ledger()
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, storage_key(entry.entry_id)
        )
        self._lead = timedelta(seconds=settings.booking_lead)
        self._unsubscribe: list[CALLBACK_TYPE] = []
        self._cancel_timer: CALLBACK_TYPE | None = None
        self._cancel_price_timer: CALLBACK_TYPE | None = None
        self._deferred = False
        self._next_end: datetime | None = None
        self._booking_listeners: list[Callable[[], None]] = []
        self._reading_listeners: list[Callable[[], None]] = []
        self._warned: set[str] = set()

    async def async_start(self) -> None:
        """Restore the ledger, start watching and schedule the first booking."""
        self.ledger = Ledger.from_dict(await self._store.async_load())
        ledger, settings = self.ledger, self.settings
        if (ledger.import_source, ledger.export_source) != (
            settings.import_entity,
            settings.export_entity,
        ):
            # Other meters than the stored readings belong to. Their readings
            # say nothing about the new meters, so the open interval starts
            # again; the totals stay.
            ledger.import_source = settings.import_entity
            ledger.export_source = settings.export_entity
            ledger.window_start = ledger.base_import = ledger.base_export = None

        now = dt_util.utcnow()
        for side in Side:
            if settings.pricing(side).mode is PriceMode.NONE:
                # A price left over from an earlier configuration must not
                # price the intervals from now on.
                self._set_price_average(side, PriceAverage())
            else:
                self._price_average(side).update(self._price(side, now), now)

        self._unsubscribe.append(
            async_track_state_change_event(
                self.hass, [settings.import_entity, settings.export_entity], self._on_reading
            )
        )
        price_entities = [
            entity
            for side in Side
            if (entity := settings.pricing(side).entity) is not None
            and settings.pricing(side).mode is PriceMode.ENTITY
        ]
        if price_entities:
            self._unsubscribe.append(
                async_track_state_change_event(self.hass, price_entities, self._on_price)
            )
        self._try_start(now)
        self._schedule(now + self._lead)
        self._schedule_price_change(now)

    async def async_stop(self) -> None:
        """Stop watching and write the ledger."""
        for unsubscribe in self._unsubscribe:
            unsubscribe()
        self._unsubscribe.clear()
        for cancel in (self._cancel_timer, self._cancel_price_timer):
            if cancel is not None:
                cancel()
        self._cancel_timer = self._cancel_price_timer = None
        await self._store.async_save(self.ledger.as_dict())

    @callback
    def add_listener(self, listener: Callable[[], None], readings: bool = False) -> CALLBACK_TYPE:
        """Call ``listener`` after every booking, and with ``readings`` after every reading too."""
        listeners = self._reading_listeners if readings else self._booking_listeners
        listeners.append(listener)

        @callback
        def remove() -> None:
            listeners.remove(listener)

        return remove

    @property
    def window_end(self) -> datetime | None:
        """The boundary the next booking closes the open interval at."""
        if self.ledger.window_start is None:
            return None
        return self._next_end

    def readings(self) -> tuple[float, float] | None:
        """Both meter readings in kWh, or None while one of them is unusable."""
        import_kwh = self._energy_reading(self.settings.import_entity)
        export_kwh = self._energy_reading(self.settings.export_entity)
        if import_kwh is None or export_kwh is None:
            return None
        return import_kwh, export_kwh

    def current_net(self) -> float | None:
        """The net in kWh of the open interval so far, as it would be booked now."""
        readings = self.readings()
        if readings is None:
            return None
        return self.ledger.net_so_far(*readings, self.settings.export_offset)

    @callback
    def _on_reading(self, event: Event[EventStateChangedData]) -> None:
        self._try_start(dt_util.utcnow())
        for listener in list(self._reading_listeners):
            listener()

    @callback
    def _on_price(self, event: Event[EventStateChangedData]) -> None:
        now = dt_util.utcnow()
        for side in Side:
            pricing = self.settings.pricing(side)
            if pricing.mode is PriceMode.ENTITY and pricing.entity == event.data["entity_id"]:
                self._price_average(side).update(self._price(side, now), now)
        self._store.async_delay_save(self.ledger.as_dict, PRICE_SAVE_DELAY)

    @callback
    def _schedule_price_change(self, after: datetime) -> None:
        """Wake up at the next scheduled price change of either side."""
        starts = [
            start
            for side in Side
            if (start := self.settings.pricing(side).next_change(after)) is not None
        ]
        if starts:
            self._cancel_price_timer = async_track_point_in_utc_time(
                self.hass, self._on_price_change, min(starts)
            )

    @callback
    def _on_price_change(self, scheduled: datetime) -> None:
        # The change took effect at ``scheduled``, even if the timer runs
        # later, so the price average switches there.
        self._cancel_price_timer = None
        for side in Side:
            if self.settings.pricing(side).mode is not PriceMode.NONE:
                self._price_average(side).update(self._price(side, scheduled), scheduled)
        self._store.async_delay_save(self.ledger.as_dict, PRICE_SAVE_DELAY)
        self._schedule_price_change(scheduled)

    @callback
    def _try_start(self, now: datetime) -> None:
        """Open the first interval as soon as both meters can be read."""
        if self.ledger.started or (readings := self.readings()) is None:
            return
        # Labelled by the boundary the booking at the next boundary will
        # close, so a start within the lead time is not taken for a gap.
        zone = dt_util.get_default_time_zone()
        window_start = floor_boundary(now + self._lead, self.settings.interval, zone)
        self.ledger.start(*readings, window_start)
        self.ledger.restart_prices(now, window_start)
        self._store.async_delay_save(self.ledger.as_dict, PRICE_SAVE_DELAY)

    @callback
    def _schedule(self, after: datetime) -> None:
        """Schedule the booking for the first boundary after ``after``."""
        boundary = next_boundary(after, self.settings.interval, dt_util.get_default_time_zone())
        self._next_end = boundary
        self._cancel_timer = async_track_point_in_utc_time(
            self.hass, self._on_timer, boundary - self._lead
        )

    @callback
    def _on_timer(self, scheduled: datetime) -> None:
        # The timer passes the time it was due, not the time it runs. After
        # a suspended host they are hours apart, and the booking has to see
        # the gap to net it as one interval.
        now = dt_util.utcnow()
        self._cancel_timer = None
        if not self._deferred and self._source_just_reported(now):
            # The meters of one device are often written one after the
            # other. Booking in between would pair the new reading of one
            # with the old reading of the other.
            self._deferred = True
            self._cancel_timer = async_call_later(self.hass, PAIR_WAIT_SECONDS, self._on_timer)
            return
        self._deferred = False
        # One second of slack, as the timer can fire a hair before its time.
        end = floor_boundary(
            now + self._lead + timedelta(seconds=1),
            self.settings.interval,
            dt_util.get_default_time_zone(),
        )
        # Never before now plus the lead time, or the next timer would be due
        # at once and close nothing.
        self._schedule(max(end, now + self._lead))
        self.hass.async_create_task(self._async_book(now, end), eager_start=True)

    def _source_just_reported(self, now: datetime) -> bool:
        threshold = now - timedelta(seconds=PAIR_WAIT_SECONDS)
        for entity_id in (self.settings.import_entity, self.settings.export_entity):
            state = self.hass.states.get(entity_id)
            if state is not None and state.last_reported > threshold:
                return True
        return False

    async def _async_book(self, now: datetime, end: datetime) -> None:
        if self.ledger.window_start is not None and self.ledger.window_start >= end:
            return
        if (readings := self.readings()) is None:
            _LOGGER.debug(
                "%s: a meter cannot be read at %s; the interval stays open and "
                "is booked together with the next one",
                self.entry.title,
                end.isoformat(),
            )
            return
        settings = self.settings
        booking = self.ledger.close(
            *readings,
            now,
            end,
            settings.interval,
            settings.export_offset,
            settings.credit,
            dt_util.get_default_time_zone(),
        )
        if booking is not None:
            self._log_booking(booking)
        elif self.ledger.held:
            _LOGGER.info(
                "%s: a meter reading at %s does not fit; the interval stays open and "
                "the next booking decides about it",
                self.entry.title,
                end.isoformat(),
            )
        # Written before the sensors show the new totals. Shown first, a crash
        # before the write would restore the old totals, and Home Assistant
        # would read their fall as a meter reset and count them again.
        await self._store.async_save(self.ledger.as_dict())
        for listener in list(self._booking_listeners) + list(self._reading_listeners):
            listener()

    def _log_booking(self, booking: Booking) -> None:
        if booking.outcome in (Outcome.COUNTER_DROP, Outcome.IMPLAUSIBLE_JUMP):
            _LOGGER.warning(
                "%s: interval %s to %s not booked (%s); netting starts again from the "
                "current readings",
                self.entry.title,
                booking.start.isoformat(),
                booking.end.isoformat(),
                booking.outcome,
            )
        elif booking.outcome is Outcome.MERGED:
            _LOGGER.info(
                "%s: %s to %s booked as one interval, as no booking was possible in between",
                self.entry.title,
                booking.start.isoformat(),
                booking.end.isoformat(),
            )

    def _price_average(self, side: Side) -> PriceAverage:
        return self.ledger.import_price if side is Side.IMPORT else self.ledger.export_price

    def _set_price_average(self, side: Side, average: PriceAverage) -> None:
        if side is Side.IMPORT:
            self.ledger.import_price = average
        else:
            self.ledger.export_price = average

    def _number(self, entity_id: str) -> tuple[float, str | None] | None:
        state = self.hass.states.get(entity_id)
        if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
            return None
        try:
            value = float(state.state)
        except ValueError:
            return None
        if not math.isfinite(value):
            return None
        unit = state.attributes.get(ATTR_UNIT_OF_MEASUREMENT)
        return value, unit if isinstance(unit, str) else None

    def _energy_reading(self, entity_id: str) -> float | None:
        """The meter reading of ``entity_id`` in kWh."""
        if (number := self._number(entity_id)) is None:
            return None
        value, unit = number
        if unit not in EnergyConverter.VALID_UNITS:
            self._warn_once(
                entity_id,
                "%s: %s has the unit %s, which is not an energy unit; it is not read",
                self.entry.title,
                entity_id,
                unit,
            )
            return None
        return EnergyConverter.convert(value, unit, UnitOfEnergy.KILO_WATT_HOUR)

    def _price(self, side: Side, moment: datetime) -> float | None:
        """The price of ``side`` at ``moment``, in the currency per kWh.

        A price from an entity is its current state, converted to per kWh,
        with the factor and the addend that hold at ``moment`` applied.
        """
        pricing = self.settings.pricing(side)
        terms = pricing.terms_at(moment)
        if pricing.mode is PriceMode.FIXED:
            return terms.fixed
        if pricing.entity is None or (number := self._number(pricing.entity)) is None:
            return None
        value, unit = number
        # "EUR/MWh" is converted to per kWh. A price without an energy unit
        # is taken as per kWh, as Home Assistant's own Energy dashboard does.
        per = unit.rsplit("/", 1)[-1].strip() if unit and "/" in unit else None
        if per in EnergyConverter.VALID_UNITS:
            value *= EnergyConverter.convert(1.0, UnitOfEnergy.KILO_WATT_HOUR, per)
        return value * terms.factor + terms.addend

    def _warn_once(self, key: str, message: str, *args: Any) -> None:
        if key not in self._warned:
            self._warned.add(key)
            _LOGGER.warning(message, *args)
