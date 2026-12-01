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

### Netting rules

Under **Netting rules**.

#### Export offset ratio

kWh of import that one kWh of export offsets within an interval. Default: 1.
Greater than 0. With 0.8, an interval with 1.0 kWh import and 2.0 kWh export
uses up 1.25 kWh of the export to offset the import; the other 0.75 kWh are
netted export.

#### Keep netted export as energy credit

Off by default. When on, each kWh of netted export adds to an energy credit,
and netted import is taken from the credit first. Only the import not taken
from it is billed and priced. Turning it off keeps the credit as it is;
turning it on again goes on with it.

#### Credit per kWh of netted export

kWh of credit for one kWh of netted export. Default: 1. Greater than 0. Only
with an energy credit.

#### Credit validity in months

Months a credit stays valid. Default: 0, no expiry. 0 to 120. A credit earned
on 15 March with 12 months is valid to the end of 15 March of the next year,
local time; one earned on 31 March with 1 month to the end of 30 April. Only
with an energy credit.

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

## Price changes

Only under **Configure**, one page per side with a price, after its price
page. A change sets new values from a date and time, local time:

- for a fixed price: the price,
- for a price from an entity: the factor and the surcharge. One left empty
  stays as it is.

The time must lie in the future. To add a change, enter its time and values
and submit; the page comes again for the next one. Submit with an empty time
to go on. Clear a change in **Scheduled changes** to remove it.

Once a change has taken over, the price page shows its values, and the list
holds only the changes still to come. Choosing another price mode for a side
removes its changes.

## Sensors

| Sensor | Unit | State class | Value |
|---|---|---|---|
| Netted grid import | kWh | `total_increasing` | Sum of all positive interval nets. |
| Netted grid export | kWh | `total_increasing` | Sum of all negative interval nets, as a positive number. |
| Billed grid import | kWh | `total_increasing` | Netted import not taken from the energy credit. Only with an energy credit. |
| Energy credit | kWh | `measurement` | The credit now. Only with an energy credit. |
| Netted import cost | currency | `total` | Sum of each interval's billed import times its price. Only with an import price. |
| Netted export compensation | currency | `total` | Sum of each interval's netted export times its price. Only with an export price. |
| Current interval balance | kWh | none | The net of the open interval so far, as it would be booked now. Positive while the interval is net import. |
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
- `credit_used`, `credit_added`: kWh taken from and added to the energy
  credit.

**Energy credit** has the attributes:

- `next_expiry`: when the next part of the credit expires; none if nothing
  expires.
- `next_expiry_kwh`: how much expires then.
- `expired`: total credit that expired unused, in kWh.

[how-it-works.md](how-it-works.md) explains the outcomes.
