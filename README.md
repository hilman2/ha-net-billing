<picture>
  <source media="(prefers-color-scheme: dark)" srcset="custom_components/net_billing/brand/dark_logo.png">
  <img alt="Net Billing" src="custom_components/net_billing/brand/logo.png" height="64">
</picture>

# Net Billing for Home Assistant

Many utilities do not bill the energy that flows in and out of your grid
connection. They bill the **net of each interval**: per 15 minutes or per
hour, import minus export, and only the remainder counts. This integration
takes any two energy meters of Home Assistant, one for grid import and one
for grid export, and works out those billed quantities. It does not matter
where the readings come from: a Shelly, a P1 reader, an IR reading head or an
inverter.

You get two energy sensors for the Energy dashboard, netted grid import and
netted grid export, and with a price, the cost and the compensation that go
with them.

> **This is an estimate.** Your bill is made from your utility's meter. The
> integration nets the readings Home Assistant sees, on Home Assistant's
> clock.

## Is this for you?

It is if your utility nets import against export per interval and bills the
result. As far as we could verify in December 2026:

| Where | Interval | Rule |
|---|---|---|
| Portugal, self-consumption (UPAC) | 15 minutes | ERSE Regulamento n.º 2/2023, art. 34 |
| Spain, self-consumption | 1 hour | RD 244/2019, art. 3; kept hourly by the Resolución of 28 March 2025 |
| Poland, prosumers | 1 hour | Ustawa o OZE, art. 4 ust. 2b |
| California, NEM 2.0 | 1 hour (residential) | Only the non-bypassable charges. Energy charges are netted per time-of-use period over the month, which this integration does not model. |

It is **not** for:

- California NEM 3.0 (Net Billing Tariff). Despite the name, it bills import
  and export separately (PG&E Advice Letter 6848-E).
- Germany. We found no interval netting for households; the meter only sums
  the three phases at each instant.
- The Netherlands from 2027, when net metering ends.

Rules change. Check your own tariff before you rely on the figures.

The interval, the netting rules and the prices are entirely yours to set:
there are no presets per country. Export can offset import at a ratio other
than one to one, and netted export can be kept as an energy credit that
covers later import and expires after a number of months, as in Poland's
net-metering for prosumers. An annual balance, which nets a whole year
regardless of order, is not modelled.

## Installation

1. In HACS, open the menu, choose **Custom repositories** and add
   `https://github.com/hilman2/ha-net-billing` as an integration.
2. Install **Net Billing** and restart Home Assistant.

It needs Home Assistant 2026.10 or later.

## Setting it up

Go to **Settings > Devices & services > Add integration** and pick **Net
Billing**. You choose:

- the meter that counts grid import and the meter that counts grid export
  (any energy sensor, in Wh, kWh or MWh),
- the netting interval, 15 minutes unless you change it,
- under **Netting rules**, if your tariff needs them: the ratio at which
  export offsets import, and an energy credit,
- for import and for export separately: no price, a fixed price, or a price
  entity such as a spot price sensor.

Under **Configure** you can also schedule price changes ahead, each from a
date and time.

Each meter pair is one entry; you can add more. Everything can be changed
later under **Configure**. [docs/configuration.md](docs/configuration.md)
lists every option and every sensor.

## Using it in the Energy dashboard

Under **Settings > Dashboards > Energy**, in **Electricity grid**, choose
**Add grid connection** and select:

- **Energy imported from grid**: Netted grid import
- **Energy exported to grid**: Netted grid export
- **Cost tracking**: Use an entity tracking the total costs, then Netted
  import cost
- **Export compensation**: Use an entity tracking the total compensation,
  then Netted export compensation

If you set no price in the integration, you can also give the dashboard a
price entity or a static price there.

With an energy credit, keep **Netted grid import** in the dashboard. The
cost sensor already leaves out the import taken from the credit, and
**Billed grid import** shows the import that is billed.

**Use the netted sensors in one grid connection only**, and do not keep a
second grid connection with the raw meters. Both describe the same grid
connection, so the dashboard would count it twice.

What changes in the dashboard:

- **Energy imported from and exported to the grid get smaller**, by the same
  amount. Your home's total consumption stays as it was.
- **Self-consumed solar and self-sufficiency rise.** With netted sensors
  they are billing figures, not the physical flow at the meter.
- **Each interval appears when it is booked**, a few seconds before it
  ends, in the hour it belongs to. The interval in progress is not in the
  dashboard yet; the sensor **Current interval balance** shows it live.
- **History starts when you switch.** The dashboard shows the raw meters up
  to then and the netted sensors from then on.

## How it works

Per interval, `net = (import at end − import at start) − (export at end −
export at start)`. A positive net counts as import, a negative one as export.
Over any run of intervals, netted import minus netted export equals raw
import minus raw export, as long as export offsets import one to one.

[docs/how-it-works.md](docs/how-it-works.md) explains when an interval is
booked, how prices are averaged and changed, how the energy credit works, and
what happens after a restart, a gap or a meter replacement.

## License

MIT, see [LICENSE](LICENSE).
