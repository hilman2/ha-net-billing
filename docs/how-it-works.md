# How the netting works

You do not need this page to use the integration. The
[README](../README.md) covers setup and the Energy dashboard,
[configuration.md](configuration.md) every option. This page explains when an
interval is booked and what the integration does when the readings are not
clean.

## The rule

For each interval:

```text
net = (import_end − import_start) − (export_end − export_start)
```

A positive net is added to **Netted grid import**, a negative one to
**Netted grid export**. Each interval starts from the readings the previous
one ended with, so over any run of booked intervals:

```text
netted import − netted export = raw import − raw export
```

Netting can only make both figures smaller than the raw ones, never larger.

## Why the interval is booked before its end

The netted sensors are `total_increasing`, and such a sensor can only go up.
So the net of an interval can only be added once it is known, at the end of
the interval. But Home Assistant's statistics count a rise of a sensor in the
hour in which it happens. A booking a moment after 11:00 would put the
interval from 10:45 to 11:00 into the hour from 11:00 to 12:00, and with
hourly netting the whole hour would move. The bars of the Energy dashboard
would then lag one interval behind the solar production.

So each interval is booked **10 seconds before its end** (the
[booking lead time](configuration.md#booking-lead-time)), from the readings
at that moment. The netting window thus runs 10 seconds ahead of the clock:
the energy of the last 10 seconds of an interval is netted in the next one.
How much that matters was measured on 71 days of 10-second readings of a
FranklinWH system
([hilman2/ha-sunspec2#200](https://github.com/hilman2/ha-sunspec2/issues/200)):
moving a 15-minute grid by 1 to 14 minutes changed the daily totals by at
most 0.01 kWh.

### What we decided against: external statistics

Home Assistant also lets an integration write hourly statistics directly
with a timestamp of its choosing, as the Opower integration does. That would
also put each interval into its hour. We use sensors instead:

- The Energy dashboard does not accept a price entity or a fixed price for
  such statistics, only a cost statistic.
- Sensors work in automations, in `utility_meter` and in history graphs.
- Statistics written that way stay in the database when the integration is
  removed, unless it deletes them itself.

With the booking before the boundary, sensors put each interval into the
right hour too, so the statistics would bring nothing extra.

## Two meters that update at different moments

The two meters are read at the moment of the booking, each with its latest
value. The meters of one device often report one after the other, a few
milliseconds apart. If one of them reported less than a second before the
booking, the booking waits one second, so that the new reading of one meter
is not paired with the old reading of the other.

A meter that reports rarely moves its energy between intervals: one that
reports every 5 minutes can put up to 5 minutes of its energy into the next
interval. Meters that report every few seconds give the closest result.

## Prices

The price of an interval is the average of the price over the interval,
weighted by time. A spot price entity changes a few seconds after the
interval starts, so a single reading at the start can still show the price
of the interval before, and one at the end can already show the next.

The price entity is converted to per kWh, multiplied by the factor and
increased by the surcharge. An interval in which the price entity was never
readable is priced at the last known price. Without any known price, the
interval adds energy but no cost.

## When an interval cannot be booked

### A meter is unavailable, or Home Assistant was off

If a meter cannot be read at the moment of a booking, the interval stays open.
The next booking at which both meters can be read closes everything since the
last booking, and nets it **as one interval**. The same happens after Home
Assistant was off across one or more boundaries.

This nets more energy against each other than per-interval netting would, so
it can only make both netted figures smaller. The span is booked in the hour
in which the booking happens. **Last interval balance** shows it with the
outcome `merged`.

### A meter goes back

If a meter reads more than 0.01 kWh below its reading at the start of the
interval, the meter was replaced or misread. The interval is not booked
(`counter_drop`), and the next interval starts from the current readings.
Smaller drops count as no change, as some sources round a converted value
differently from one reading to the next.

### A meter jumps

If a meter rose faster than an average of 1000 kW over the interval, the
interval is not booked either (`implausible_jump`). This happens when a
source briefly reports 0 and then its full reading again.

Both cases are written to the log as a warning.

## Restarts

The readings at the start of the open interval, the totals and the price
average are saved in Home Assistant's storage, as `net_billing.<entry id>`.
After a restart within the same interval, netting goes on where it stopped.
The ledger is written with every booking, before the sensors show the new
totals, so a crash can lose one interval but never book one twice.

Removing the entry deletes this storage. The history of the sensors stays in
the recorder as for any other sensor.

## Daylight saving time

Intervals are aligned to the local clock, and only lengths that divide an
hour evenly are allowed. A change of daylight saving time moves the clock by
a whole hour, so the grid stays on the clock through it, and every interval
keeps its length. In a zone whose offset is not a whole number of hours, such
as India, hourly intervals start at the local full hour.
