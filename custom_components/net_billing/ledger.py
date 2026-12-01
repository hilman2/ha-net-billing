# Copyright (c) 2026 Manuel Hilgert <hilman2@gmail.com>
"""The netting arithmetic, free of Home Assistant.

A ledger holds the two meter readings at the start of the open interval and
the running totals. When an interval closes, the rise of the import meter
minus the rise of the export meter is the interval's net: a positive net is
billed import, a negative one billed export. Over any run of booked
intervals the billed import minus the billed export therefore equals the raw
import minus the raw export, because each interval starts from the readings
the previous one closed with.

``docs/how-it-works.md`` explains the rules for the user. This module is
where they are decided.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from dataclasses import field
from datetime import UTC
from datetime import datetime
from datetime import timedelta
from datetime import tzinfo
from enum import StrEnum
from typing import Any

#: Revision of the stored shape. A payload with another revision is dropped
#: and the ledger starts again, rather than being misread. Before 1.0 there
#: is no migration.
STORAGE_REVISION = 1

#: Interval lengths in minutes that tile an hour. Only these keep the grid
#: aligned to the clock through a change of daylight saving time, which
#: moves the clock by a whole hour.
VALID_INTERVALS = (1, 2, 3, 4, 5, 6, 10, 12, 15, 20, 30, 60)

#: A rise of a counter that is smaller than this, in kWh, below the reading
#: the interval started from counts as no change. Some sources round a
#: converted value differently from one reading to the next.
DROP_TOLERANCE_KWH = 0.01

#: Average power, in kW, above which the rise of a counter over an interval
#: cannot be real. A source that briefly reports 0 and then its true reading
#: again would otherwise book its whole lifetime total as one interval.
MAX_POWER_KW = 1000.0


class Outcome(StrEnum):
    """What happened to an interval when it closed."""

    BOOKED = "booked"
    """Netted and added to the totals."""
    MERGED = "merged"
    """Netted and added, but it spans more than one interval because no
    booking was possible at the boundaries in between."""
    COUNTER_DROP = "counter_drop"
    """Not booked: a counter is lower than at the start of the interval."""
    IMPLAUSIBLE_JUMP = "implausible_jump"
    """Not booked: a counter rose faster than ``MAX_POWER_KW`` allows."""


def floor_boundary(moment: datetime, minutes: int, zone: tzinfo) -> datetime:
    """The start of the interval that contains ``moment``, in UTC.

    The grid is aligned to the local clock of ``zone``: with 60 minutes in
    India the intervals start at half past the UTC hour.

    Args:
        moment: An aware datetime.
        minutes: The interval length, one of ``VALID_INTERVALS``.
        zone: The local time zone.

    Returns:
        The aware boundary in UTC, never later than ``moment``.
    """
    local = moment.astimezone(zone)
    # replace() keeps the fold, so in the repeated hour of an autumn change
    # the floor stays on the same side of the change as ``moment``.
    floored = local.replace(minute=local.minute // minutes * minutes, second=0, microsecond=0)
    result = floored.astimezone(UTC)
    if result > moment:
        # A local time that does not exist, as in a zone whose clock jumps
        # by 30 minutes. The UTC grid is the next best thing there.
        epoch = moment.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        step = (moment - epoch) // timedelta(minutes=minutes)
        result = epoch + step * timedelta(minutes=minutes)
    return result


def next_boundary(moment: datetime, minutes: int, zone: tzinfo) -> datetime:
    """The first boundary strictly after ``moment``, in UTC.

    Args:
        moment: An aware datetime.
        minutes: The interval length, one of ``VALID_INTERVALS``.
        zone: The local time zone.

    Returns:
        The aware boundary in UTC.
    """
    # Adding in UTC rather than in local time: aware arithmetic in Python
    # adds to the wall clock and would skip or repeat an hour at a change of
    # daylight saving time.
    result = floor_boundary(moment.astimezone(UTC) + timedelta(minutes=minutes), minutes, zone)
    if result <= moment:
        # A clock that changes by half an hour, as on Lord Howe Island, can
        # floor an hourly grid back onto ``moment``. The UTC grid then gives
        # the next boundary, and the local grid takes over again after it.
        epoch = moment.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
        step = (moment - epoch) // timedelta(minutes=minutes) + 1
        result = epoch + step * timedelta(minutes=minutes)
    return result


@dataclass
class PriceAverage:
    """The time-weighted average of a price over the open interval.

    The price that counts for an interval is its average over the interval,
    not a sample. A sample at the start can still show the price of the
    interval before, because a price entity changes a few seconds after the
    boundary; a sample at the end can already show the next one.
    """

    weighted: float = 0.0
    """Sum of price times seconds over the known part of the interval."""
    seconds: float = 0.0
    """Seconds of the interval with a known price."""
    current: float | None = None
    """The price now, or None while it is unknown."""
    since: datetime | None = None
    """When ``current`` started to count. Not stored: after a restart the
    price counts from the first reading."""
    last_known: float | None = None
    """The last price ever seen, the fallback for an interval that saw none."""

    def update(self, price: float | None, now: datetime) -> None:
        """Take a new price reading, None for an unknown price."""
        self._accumulate(now)
        self.current = price
        # close() may have set ``since`` to the coming boundary; the time up to
        # it is counted at the old price already.
        self.since = now if self.since is None else max(now, self.since)
        if price is not None:
            self.last_known = price

    def close(self, now: datetime, end: datetime) -> float | None:
        """End the interval at ``end`` and start the next one there.

        The interval closes shortly before its boundary, so the price now is
        assumed to hold until ``end``.

        Args:
            now: The moment of the booking.
            end: The boundary the interval ends at, not before ``now``.

        Returns:
            The average price of the interval, the last known price if the
            interval had none, or None if no price was ever seen.
        """
        self._accumulate(now)
        if self.current is not None and end > now:
            seconds = (end - now).total_seconds()
            self.weighted += self.current * seconds
            self.seconds += seconds
        average = self.weighted / self.seconds if self.seconds > 0 else self.last_known
        self.weighted = 0.0
        self.seconds = 0.0
        self.since = end
        return average

    def _accumulate(self, now: datetime) -> None:
        if self.current is None or self.since is None:
            return
        # Negative between the booking and the boundary: that time is
        # already counted by close().
        seconds = max((now - self.since).total_seconds(), 0.0)
        self.weighted += self.current * seconds
        self.seconds += seconds
        self.since = max(now, self.since)

    def as_dict(self) -> dict[str, Any]:
        """The stored form."""
        return {
            "weighted": self.weighted,
            "seconds": self.seconds,
            "last_known": self.last_known,
        }

    @classmethod
    def from_dict(cls, data: Any) -> PriceAverage:
        """Read the stored form; anything unreadable starts afresh."""
        if not isinstance(data, dict):
            return cls()
        weighted, seconds = _number(data.get("weighted")), _number(data.get("seconds"))
        return cls(
            weighted=weighted or 0.0,
            seconds=seconds or 0.0,
            last_known=_number(data.get("last_known")),
        )


@dataclass(frozen=True)
class Booking:
    """The result of closing an interval."""

    start: datetime
    end: datetime
    outcome: Outcome
    net_kwh: float | None
    """Import minus export over the interval; None if it was not booked."""
    import_price: float | None
    export_price: float | None


@dataclass
class Ledger:
    """Readings at the start of the open interval and the running totals."""

    import_source: str | None = None
    """Entity id the import reading belongs to."""
    export_source: str | None = None
    window_start: datetime | None = None
    """Start of the open interval, in UTC."""
    base_import: float | None = None
    """Import meter reading in kWh at ``window_start``."""
    base_export: float | None = None
    billed_import: float = 0.0
    """Total netted import in kWh."""
    billed_export: float = 0.0
    import_cost: float = 0.0
    """Total cost of netted import, in the configured currency."""
    export_compensation: float = 0.0
    import_price: PriceAverage = field(default_factory=PriceAverage)
    export_price: PriceAverage = field(default_factory=PriceAverage)
    last_booking: Booking | None = None
    held: bool = False
    """Whether the last booking found a reading that did not fit and left
    the interval open, so the next booking decides about it."""

    @property
    def started(self) -> bool:
        """Whether the open interval has readings to start from."""
        return (
            self.window_start is not None
            and self.base_import is not None
            and self.base_export is not None
        )

    def start(self, import_kwh: float, export_kwh: float, window_start: datetime) -> None:
        """Open an interval at ``window_start`` from these readings, without booking."""
        self.base_import = import_kwh
        self.base_export = export_kwh
        self.window_start = window_start
        self.held = False

    def restart_prices(self, now: datetime, window_start: datetime) -> None:
        """Let the price averages count from ``window_start`` on, dropping what they hold."""
        for average in (self.import_price, self.export_price):
            average.close(now, max(now, window_start))

    def net_so_far(self, import_kwh: float, export_kwh: float) -> float | None:
        """Import minus export since the open interval started, None before it has."""
        if self.base_import is None or self.base_export is None:
            return None
        return (import_kwh - self.base_import) - (export_kwh - self.base_export)

    def close(
        self,
        import_kwh: float,
        export_kwh: float,
        now: datetime,
        end: datetime,
        minutes: int,
    ) -> Booking | None:
        """Close the open interval at the boundary ``end``.

        The readings are those just before ``end``. The next interval starts
        from them, also when this one is not booked, unless a reading does
        not fit for the first time: then the interval stays open.

        Args:
            import_kwh: Import meter reading in kWh.
            export_kwh: Export meter reading in kWh.
            now: The moment of the booking.
            end: The boundary the interval ends at.
            minutes: The interval length, to tell a merged interval.

        Returns:
            What happened, or None if nothing was closed: no interval was open
            and this starts one, or the interval was held open.
        """
        if not self.started or self.window_start is None:
            self.start(import_kwh, export_kwh, end)
            self.restart_prices(now, end)
            return None
        assert self.base_import is not None and self.base_export is not None
        base_import, base_export = self.base_import, self.base_export
        rise_import = import_kwh - base_import
        rise_export = export_kwh - base_export
        start = self.window_start
        hours = max((end - start).total_seconds() / 3600, minutes / 60)
        dropped = rise_import < -DROP_TOLERANCE_KWH or rise_export < -DROP_TOLERANCE_KWH
        jumped = not dropped and max(rise_import, rise_export) / hours > MAX_POWER_KW
        if (dropped or jumped) and not self.held:
            # One reading that does not fit can be a stray, such as a 0 from
            # a source that is starting up. The interval stays open with its
            # old readings and the next booking decides: if the meter is back
            # in line, both intervals are netted as one.
            self.held = True
            return None

        import_price = self.import_price.close(now, end)
        export_price = self.export_price.close(now, end)
        net: float | None = None
        if dropped:
            outcome = Outcome.COUNTER_DROP
            self.start(import_kwh, export_kwh, end)
        elif jumped:
            outcome = Outcome.IMPLAUSIBLE_JUMP
            self.start(import_kwh, export_kwh, end)
        else:
            net = max(rise_import, 0.0) - max(rise_export, 0.0)
            merged = end - start > timedelta(minutes=minutes)
            outcome = Outcome.MERGED if merged else Outcome.BOOKED
            if net > 0:
                self.billed_import += net
                if import_price is not None:
                    self.import_cost += net * import_price
            elif net < 0:
                self.billed_export -= net
                if export_price is not None:
                    self.export_compensation -= net * export_price
            # A meter that reads a little lower, within the tolerance, keeps
            # the reading it started from. Starting from the lower reading
            # would count its way back up as energy.
            self.start(max(import_kwh, base_import), max(export_kwh, base_export), end)

        self.last_booking = Booking(start, end, outcome, net, import_price, export_price)
        return self.last_booking

    def as_dict(self) -> dict[str, Any]:
        """The stored form."""
        return {
            "revision": STORAGE_REVISION,
            "import_source": self.import_source,
            "export_source": self.export_source,
            "window_start": None if self.window_start is None else self.window_start.isoformat(),
            "base_import": self.base_import,
            "base_export": self.base_export,
            "billed_import": self.billed_import,
            "billed_export": self.billed_export,
            "import_cost": self.import_cost,
            "export_compensation": self.export_compensation,
            "import_price": self.import_price.as_dict(),
            "export_price": self.export_price.as_dict(),
            "held": self.held,
        }

    @classmethod
    def from_dict(cls, data: Any) -> Ledger:
        """Read the stored form; anything unreadable starts a fresh ledger."""
        if not isinstance(data, dict) or data.get("revision") != STORAGE_REVISION:
            return cls()
        window_start = None
        if isinstance(raw := data.get("window_start"), str):
            try:
                window_start = datetime.fromisoformat(raw)
            except ValueError:
                return cls()
            if window_start.tzinfo is None:
                window_start = None
        import_source, export_source = data.get("import_source"), data.get("export_source")
        return cls(
            import_source=import_source if isinstance(import_source, str) else None,
            export_source=export_source if isinstance(export_source, str) else None,
            window_start=window_start,
            base_import=_number(data.get("base_import")),
            base_export=_number(data.get("base_export")),
            billed_import=_number(data.get("billed_import")) or 0.0,
            billed_export=_number(data.get("billed_export")) or 0.0,
            import_cost=_number(data.get("import_cost")) or 0.0,
            export_compensation=_number(data.get("export_compensation")) or 0.0,
            import_price=PriceAverage.from_dict(data.get("import_price")),
            export_price=PriceAverage.from_dict(data.get("export_price")),
            held=data.get("held") is True,
        )


def _number(value: Any) -> float | None:
    """A finite float from a stored value, None for anything else."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    return number if math.isfinite(number) else None
