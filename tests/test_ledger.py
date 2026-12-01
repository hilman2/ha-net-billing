# Copyright (c) 2026 Manuel Hilgert <hilman2@gmail.com>
"""The netting arithmetic and the interval grid, without Home Assistant."""

from datetime import UTC
from datetime import datetime
from datetime import timedelta
from zoneinfo import ZoneInfo

import pytest

from custom_components.net_billing.const import CreditRule
from custom_components.net_billing.ledger import Ledger
from custom_components.net_billing.ledger import Outcome
from custom_components.net_billing.ledger import PriceAverage
from custom_components.net_billing.ledger import credit_expiry
from custom_components.net_billing.ledger import floor_boundary
from custom_components.net_billing.ledger import next_boundary

BERLIN = ZoneInfo("Europe/Berlin")
T0 = datetime(2026, 6, 1, 8, 0, tzinfo=UTC)


def _at(minutes: int) -> datetime:
    return T0 + timedelta(minutes=minutes)


def test_nets_per_interval_and_keeps_the_raw_difference():
    ledger = Ledger()
    ledger.start(100.0, 50.0, T0)
    # Import 1.0 and export 0.4 in the first interval, the reverse balance
    # in the second.
    first = ledger.close(101.0, 50.4, _at(15), _at(15), 15)
    second = ledger.close(101.2, 51.0, _at(30), _at(30), 15)

    assert first is not None and first.outcome is Outcome.BOOKED
    assert second is not None and second.outcome is Outcome.BOOKED
    assert ledger.netted_import == pytest.approx(0.6)
    assert ledger.netted_export == pytest.approx(0.4)
    raw = (101.2 - 100.0) - (51.0 - 50.0)
    assert ledger.netted_import - ledger.netted_export == pytest.approx(raw)


def test_a_gap_is_booked_as_one_merged_interval():
    ledger = Ledger()
    ledger.start(100.0, 50.0, T0)
    booking = ledger.close(102.0, 51.0, _at(60), _at(60), 15)

    assert booking is not None and booking.outcome is Outcome.MERGED
    assert ledger.netted_import == pytest.approx(1.0)


@pytest.mark.parametrize(
    ("import_kwh", "outcome"),
    [
        # A new meter that starts again near zero.
        (3.0, Outcome.COUNTER_DROP),
        # A meter whose unit changed from kWh to Wh.
        (100_000.0, Outcome.IMPLAUSIBLE_JUMP),
    ],
)
def test_a_reading_that_holds_and_cannot_be_right_books_nothing(import_kwh, outcome):
    ledger = Ledger()
    ledger.start(100.0, 50.0, T0)
    # The first such reading only holds the interval open.
    assert ledger.close(import_kwh, 50.0, _at(15), _at(15), 15) is None
    booking = ledger.close(import_kwh, 50.0, _at(30), _at(30), 15)

    assert booking is not None and booking.outcome is outcome
    assert (ledger.netted_import, ledger.netted_export) == (0.0, 0.0)
    # The next interval nets from the new readings.
    ledger.close(import_kwh + 0.5, 50.0, _at(45), _at(45), 15)
    assert ledger.netted_import == pytest.approx(0.5)


def test_a_single_stray_zero_books_nothing_extra():
    ledger = Ledger()
    ledger.start(100.0, 50.0, T0)
    assert ledger.close(100.2, 0.0, _at(15), _at(15), 15) is None
    booking = ledger.close(100.4, 50.1, _at(30), _at(30), 15)

    assert booking is not None and booking.outcome is Outcome.MERGED
    assert ledger.netted_import == pytest.approx(0.3)
    assert ledger.netted_export == 0.0


def test_a_reading_that_wobbles_below_its_start_books_nothing():
    ledger = Ledger()
    ledger.start(100.0, 50.0, T0)
    for quarter in range(1, 9):
        export = 49.995 if quarter % 2 else 50.0
        ledger.close(100.0, export, _at(15 * quarter), _at(15 * quarter), 15)

    assert (ledger.netted_import, ledger.netted_export) == (0.0, 0.0)


@pytest.mark.parametrize("minutes", [15, 60])
@pytest.mark.parametrize(
    "start",
    [
        datetime(2026, 10, 24, 22, 0, tzinfo=UTC),  # night of the autumn change
        datetime(2026, 3, 28, 22, 0, tzinfo=UTC),  # night of the spring change
    ],
)
def test_the_grid_keeps_its_pace_through_a_change_of_daylight_saving_time(start, minutes):
    boundary = floor_boundary(start, minutes, BERLIN)
    for _ in range(8 * 60 // minutes):
        following = next_boundary(boundary, minutes, BERLIN)
        assert following - boundary == timedelta(minutes=minutes)
        local = following.astimezone(BERLIN)
        assert local.minute % minutes == 0 and local.second == 0
        boundary = following


def test_the_grid_moves_on_through_a_change_by_half_an_hour():
    # Lord Howe Island moves its clock by 30 minutes, on 4 April 2026 back.
    lord_howe = ZoneInfo("Australia/Lord_Howe")
    boundary = datetime(2026, 4, 4, 12, 0, tzinfo=UTC)
    for _ in range(8):
        following = next_boundary(boundary, 60, lord_howe)
        assert timedelta(0) < following - boundary <= timedelta(minutes=60)
        boundary = following


def test_the_grid_follows_the_local_clock():
    # India is 5:30 ahead of UTC, so hourly intervals start at :30 UTC.
    india = ZoneInfo("Asia/Kolkata")
    moment = datetime(2026, 6, 1, 8, 10, tzinfo=UTC)
    assert floor_boundary(moment, 60, india) == datetime(2026, 6, 1, 7, 30, tzinfo=UTC)


def test_the_price_of_an_interval_is_its_time_weighted_average():
    average = PriceAverage()
    average.update(0.30, T0)
    average.update(0.10, _at(5))
    # Closed 10 seconds before the boundary: the price then holds to the end.
    assert average.close(_at(15) - timedelta(seconds=10), _at(15)) == pytest.approx(
        (0.30 * 5 + 0.10 * 10) / 15
    )
    # An interval without any reading takes the last price.
    average.update(None, _at(15))
    assert average.close(_at(30), _at(30)) == pytest.approx(0.10)


def test_export_offsets_import_at_the_set_ratio():
    ledger = Ledger()
    ledger.start(100.0, 50.0, T0)
    # 1.0 kWh export offsets 0.8 kWh of the 1.0 kWh import.
    ledger.close(101.0, 51.0, _at(15), _at(15), 15, export_offset=0.8)
    assert ledger.netted_import == pytest.approx(0.2)
    # 0.4 kWh import uses up 0.5 kWh of the 2.0 kWh export.
    ledger.close(101.4, 53.0, _at(30), _at(30), 15, export_offset=0.8)
    assert ledger.netted_export == pytest.approx(1.5)
    raw = 1.4 - 0.8 * 3.0
    assert ledger.netted_import - 0.8 * ledger.netted_export == pytest.approx(raw)


def test_credit_covers_later_import_until_it_expires():
    rule = CreditRule(ratio=0.8, months=1)
    ledger = Ledger()
    ledger.start(100.0, 50.0, T0)
    ledger.import_price.update(0.30, T0)
    # 1.0 kWh netted export earns 0.8 kWh credit on 1 June.
    ledger.close(100.0, 51.0, _at(15), _at(15), 15, credit=rule, zone=BERLIN)
    assert ledger.credit == pytest.approx(0.8)
    # 0.5 kWh netted import is taken from it and costs nothing.
    ledger.close(100.5, 51.0, _at(30), _at(30), 15, credit=rule, zone=BERLIN)
    assert ledger.netted_import == pytest.approx(0.5)
    assert ledger.billed_import == 0.0
    assert ledger.import_cost == 0.0
    # The rest expires at the end of 1 July, local time: midnight in Berlin
    # is 22:00 UTC.
    july = datetime(2026, 7, 1, 22, 15, tzinfo=UTC)
    ledger.start(100.5, 51.0, july - timedelta(minutes=15))
    ledger.close(101.5, 51.0, july, july, 15, credit=rule, zone=BERLIN)
    assert ledger.billed_import == pytest.approx(1.0)
    assert ledger.credit == 0.0
    assert ledger.credit_expired == pytest.approx(0.3)


def test_a_credit_on_the_31st_expires_with_the_shorter_month():
    end = datetime(2027, 3, 31, 12, 0, tzinfo=UTC)
    # Valid to the end of 30 April, which is 22:00 UTC in summer time.
    assert credit_expiry(end, 1, BERLIN) == datetime(2027, 4, 30, 22, 0, tzinfo=UTC)
    assert credit_expiry(end, 0, BERLIN) is None


def test_the_stored_form_reads_back():
    ledger = Ledger(import_source="sensor.a", export_source="sensor.b")
    ledger.start(100.0, 50.0, T0)
    ledger.import_price.update(0.25, T0)
    ledger.close(101.0, 50.0, _at(15), _at(15), 15)
    ledger.close(101.0, 52.0, _at(30), _at(30), 15, credit=CreditRule(0.8, 12), zone=BERLIN)
    assert ledger.credit_lots

    restored = Ledger.from_dict(ledger.as_dict())
    assert restored.as_dict() == ledger.as_dict()
    assert Ledger.from_dict({"revision": 0, "netted_import": 5}).netted_import == 0.0
