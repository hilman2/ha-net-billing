# Configuration reference

Every option of a meter pair, and every sensor it creates. All options are
set in the UI, when the pair is added and later under **Configure**. There
is no YAML.

## Meters and interval

### Name

Name of the device that holds the sensors. It is also the prefix of their
entity ids: `Grid` gives `sensor.grid_netted_grid_import`. Only asked when
the pair is added.

### Grid import meter

An energy sensor that counts the energy drawn from the grid. Wh, kWh, MWh and
every other energy unit Home Assistant knows are converted to kWh. The meter
is only read.

### Grid export meter

An energy sensor that counts the energy fed into the grid. Same rules as the
import meter. It must be a different sensor.

Choosing other meters later starts the open interval again from the new
meters' readings. The totals of the sensors stay.

### Netting interval

Length of one interval in minutes. Default: 15. The list offers 5, 15, 30 and
60; any whole number that divides an hour evenly can be typed in: 1, 2, 3, 4,
5, 6, 10, 12, 15, 20, 30 or 60. Intervals start at the full hour in the time
zone set in Home Assistant.

### Booking lead time

Under **Advanced**. Seconds before the end of an interval at which it is
booked. Default: 10. Range 3 to 120, and less than half the interval.

### Price of grid import, price of grid export

Each side separately:

- **No price**: no cost sensor for this side. Default.
- **Fixed price**: one price per kWh.
- **Price from an entity**: the current price from a sensor, number or input
  number.

## Prices

Prices are per kWh in the currency set in Home Assistant. An interval is
priced at the average of the price over the interval.

### Price

For a fixed price. May be negative.

### Price entity

For a price from an entity. A price per Wh or MWh (unit `EUR/MWh`, for
instance) is converted to per kWh. A price without such a unit is taken as
per kWh. The currency in the unit is not converted.

### Factor

For a price from an entity. The entity's price, converted to per kWh, is
multiplied by it. Default: 1. Use 0.01 for a price in cents, 1.19 to add 19 %
tax.

### Surcharge

For a price from an entity. Added per kWh after the factor. Default: 0. A
negative value is subtracted.

## Sensors

| Sensor | Unit | State class | Value |
|---|---|---|---|
| Netted grid import | kWh | `total_increasing` | Sum of all positive interval nets. |
| Netted grid export | kWh | `total_increasing` | Sum of all negative interval nets, as a positive number. |
| Netted import cost | currency | `total` | Sum of each interval's netted import times its price. Only with an import price. |
| Netted export compensation | currency | `total` | Sum of each interval's netted export times its price. Only with an export price. |
| Current interval balance | kWh | none | Import minus export since the open interval started. Positive while the interval is net import. |
| Last interval balance | kWh | none | Net of the last interval that was closed. Unknown after a restart until the next booking. Diagnostic. |

The cost and compensation sensors have the state class `total`, not
`total_increasing`, because a negative price lowers them.

**Current interval balance** has the attributes `interval_start` and
`interval_end`.

**Last interval balance** has the attributes:

- `interval_start`, `interval_end`: the span that was closed. More than one
  interval if earlier bookings were not possible.
- `outcome`: `booked`, `merged` (booked, spanning several intervals),
  `counter_drop` or `implausible_jump` (both not booked).
- `import_price`, `export_price`: the average prices the interval was priced
  at, per kWh.

[how-it-works.md](how-it-works.md) explains the outcomes.
