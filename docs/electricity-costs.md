# Electricity tariffs and costs

[README](../README.md) · [All pages](README.md)

What the electricity cost that the device itself used. Under *Settings →
Devices & services → ViCare Extras* choose **Add electricity tariff**: the
first day and the price per kWh including tax. As with the
[gas tariffs](gas-costs.md), a tariff applies from its first
day until the next one begins, and changing one works the costs since its day
out again. There is no standing charge, no bill and no entering of old months.
The price can also come [from a sensor](#price-from-a-sensor), and
the quantities from a [meter of the heat pump](#meter-of-the-heat-pump).

It is made for heat pumps:

- Newer ones report their electricity, for example Vitocal 151-A, 250-A, 252-A
  and 262-A.
- Older ones do not. They need a [meter of the heat
  pump](#meter-of-the-heat-pump) first; without one there is nothing to work out.
- Some report heating, hot water and a total that never add up, like the
  Vitocal 222-S in PyViCare's test data: all their days stay estimated.
- A gas boiler reports the electricity of its pump and fan as a total only. With
  a tariff it gets electricity costs of its own, apart from the gas costs;
  `heating_cost` and `hot_water_cost` are empty there, as the boiler does not
  split it.

**Sensors:** *Electricity cost previous day / previous month / previous year /
this month / this year*, with `energy_kwh`, `heating_cost`, `hot_water_cost`,
`estimated_days`, `missing_days` and a dated `history`.

**Heating season.** To compare whole winters instead of calendar years, choose
the month your heating season starts with under **Start of the heating season**
in the options or on the [settings page](settings-page.md), for example July.
*Electricity cost this heating season* and *Electricity cost previous heating season*
have the same attributes for the twelve months from the first day of that month
on, with a `period` such as `2026/27`. Another month works them out again for the
past too, as far back as the days are known. Days before the first tariff, or
before the first known day, are in `missing_days`: unlike the calendar year, a
season is not completed from Viessmann's yearly values. Without a month there
are no such sensors.

**Statistics** with one value per day, today included:
`vicare_extras:<device>_electricity_cost_heating`, `_dhw` and `_total`. Use
them in a *Statistics graph* card, with *Change* and the period. Deleting the
last electricity tariff deletes them, with their whole history.

**Energy dashboard:**

- **The heat pump is behind the meter of the house** (the usual case): its
  cost is already part of the grid consumption, so do not add it there again.
  Under *Individual devices* add only its kWh: the core integration's *Power
  consumption today* **or** [our daily
  electricity](consumption.md#daily-electricity-in-the-long-term-statistics-opt-in), not
  both. Home Assistant shows no cost for individual devices.
- **It has a contract of its own, and its meter is not in Home Assistant:** add
  its total kWh as another grid consumption, with *Use an entity tracking the
  total costs* and `…_electricity_cost_total`. Take the total, not heating and
  hot water: the cost total has cooling in it as well. The core integration's
  *Power consumption today* is today's; [our daily
  electricity](consumption.md#daily-electricity-in-the-long-term-statistics-opt-in) has closed
  days only, so it is a day behind.

**What counts.** The total is heating + hot water. Viessmann's own total
counts if the device cools (cooling is only in there) or does not tell heating
and hot water apart.

Good to know:

- **One price per day.** With day and night rates enter an average; the cost is
  then a good guess. For a dynamic tariff see
  [Price from a sensor](#price-from-a-sensor).
- **Solar power and batteries:** the device does not know where its electricity
  comes from. The cost is what it would have been from the grid.
- **No standing charge:** it belongs to the meter, not to the device.
- **Devices with gas and electricity** get both costs next to each other, no
  common sum.
- Viessmann's values are not a meter. Whether the heating rod of a heat pump is
  in them is not documented.
- The [daily electricity statistic](consumption.md#daily-electricity-in-the-long-term-statistics-opt-in)
  stays as it is, with or without a tariff.

## Which days are estimated

Viessmann's electricity lists stop for days now and then, see
[Lists that stand still](consumption.md#lists-that-stand-still), and some heat pumps report
values that contradict each other. `estimated_days` counts every day that
Viessmann's own list does not confirm:

- days filled from the month value, and days while a list stands still
- days that only the recorder knows, until the closed month agrees with them:
  it does unless the two differ by more than 5 % and by more than 0.1 kWh a
  day; a recorded day of 0 gets what the month has more
- after Home Assistant was off for more than a day: what the list shows, and
  today, until the list moved on once more and still shows the same
- days and months where the total is not heating + hot water
- every day of a closed month whose list was not seen running yet: right after
  setting up for a few hours, and until the next month if the list stands
  still
- every day of a device that reports only today's value and no lists, for good

A closed month counts only from a list that runs: one seen moving on into the
next day or month. A month that stood still before it was over is not used,
unless the list showed every day after that. A list of only 0 cannot be seen
moving on, and a list that stopped may show 0: such a list counts only while a
running total list says the same as heating, hot water and cooling together.
So the zeros of summer are sure at once on a device with a total list. On one
without, they are sure once the month closed at 0, if its month list was seen
moving on. A month list of only 0, as on a device that never heated, keeps
them estimated from the first month on. If a month is clearly above the
days its list shows, the days the list shows as 0 get what is missing, as an
estimate.

A day is doubtful while the summary goes on and the list stands still. If both
stand still from the same hour on, nothing tells a stop from a day without
use after that hour: such a day counts as sure.

A day without any value is in `missing_days` and not guessed. Where a month
value is known, it fills such days, and then they count as estimated, not as
missing. When a list moves on within a week, the days come back by
themselves. The statistics cannot mark a day.

## Price from a sensor

For a dynamic tariff with a price for every hour or quarter of an hour, an
electricity tariff can take its price from a sensor of Home Assistant: choose
it under **Price sensor** in the tariff, in the dialog or on the
[settings page](settings-page.md). Like every tariff it applies from its
first day on, so the days before keep their fixed price.

- The sensor shows the current price including tax, in the currency of Home
  Assistant per kWh or per MWh, for example `EUR/kWh` or `CHF/MWh`, or in
  hundredths of it: `ct/kWh`, `Rp./kWh`, `p/kWh`, `øre/kWh`. Not for a
  currency without hundredths, like JPY.
- The recorder has to keep the sensor: the costs are worked out from its
  history.
- **Unit price** stays, as the replacement price. It counts while the sensor
  has no value for more than two hours, and for days the recorder has nothing
  of. While Home Assistant is off nobody sees the sensor: its last price goes
  on for two hours, then the replacement price counts until the sensor shows
  one again.

Viessmann tells how much a day used, not at which time. The cost of a day is
therefore the quantity × the average price of that day. That is an estimate:
every such day counts in `estimated_days`, and the attribute `price_source`
of the cost sensors says `sensor`, `fixed` (the replacement price) or `mixed`
for the period. A heat pump that runs in the cheap hours costs less than
this. With a [meter of the heat pump](#meter-of-the-heat-pump) the
costs follow the price of every five minutes instead.

The average of each day is stored in
`.storage/vicare_extras.<entry>.electricity_meter`, because the recorder keeps
the states of a sensor for some days only (10 by default). When a tariff with
a sensor is entered for days in the past, the days the recorder still has get
their price from the sensor, older ones the replacement price. The file
only exists with such a tariff.

## Meter of the heat pump

Viessmann's electricity values come a few times a day, sometimes days late, and
nobody knows whether the heating rod is in them. If the heat pump has a meter
of its own in Home Assistant, the costs can use that instead: **Settings →
Devices & services → ViCare Extras → Add electricity meter**.

- **Meter of the heat pump:** an energy sensor that counts up (Wh, kWh or MWh,
  state class `total` or `total_increasing`), or a power sensor (W or kW,
  state class `measurement`). Energy is better: after a break it still knows
  how much was used, a power sensor does not.
- **Meter of the heating rod** (optional): only if the rod has a meter of its
  own that is not part of the first one. Its electricity is added to heating
  and hot water.
- **The heating rod is on the meter of the heat pump:** only says so in the
  attributes.

The meter counts from the day after it was entered, one meter per device. The
settings page shows it on the electricity tab; it is changed in the dialog. The
quantities come from the five-minute statistics of the recorder. Each five
minutes go to hot water while the heat pump reported `heating.dhw.charging`,
and to heating for the rest: cooling and what the device uses while it rests
are therefore in heating. The costs need an electricity tariff as well. With a
[price from a sensor](#price-from-a-sensor), each five minutes cost what the
sensor showed in their middle. Such a day is no estimate any more, unless the
sensor had no value for more than two hours: then the replacement price counts
for that time.

**A heat pump that reports no electricity of its own** can have a meter too: add
the meter first, then the tariff. Its costs are what the meter counted, from
the first day of the meter on; the days before have no costs. If it does not
report `heating.dhw.charging` either, all of it counts as heating, its days
stay estimated, and `heating_cost` and `hot_water_cost` are empty.
Removing its meter removes its cost sensors; what the counted days cost stays
in the statistics.

The cost sensors of a device with a meter get these attributes:

| Attribute | Meaning |
| --- | --- |
| `energy_source` | `meter`, `viessmann` or `mixed` for the period |
| `metered_days` | days of the period the meter counted |
| `includes_heating_rod` | whether the heating rod is in the costs of the metered days |
| `heating_rod_kwh`, `heating_rod_cost` | only with a meter of the heating rod |

A day counts in `estimated_days` when

- Home Assistant was off for a while: an energy meter counted on, and what it
  had more afterwards is spread evenly over the gap; a power sensor loses it,
- the meter went backwards,
- nobody knows what the heat pump was doing, because there was no data of the
  ViCare integration (`no_state` in the diagnostics): that part is split like
  Viessmann's values of the day, and counts as heating without them. The total
  cost stays exact, only the split is estimated. Gaps of up to ten minutes with
  the same state before and after them are bridged and do not count,
- the meter has nothing of the day, or less than nine tenths of it: ten hours
  are not the day, so it keeps Viessmann's values. The same for the running
  day while the meter is silent. An energy meter that comes back makes up for
  it, and the day is its own again.

**Changing the meter or the price sensor.** When the meter of a device is
changed to another sensor, the days counted so far stay as they are stored. When
a tariff gets another price sensor, its metered days are priced again from the
meter that counted them, as far back as the recorder keeps the states of the
price sensor (10 days by default); older ones are priced at the average of the
day, or at the replacement price. When a meter is removed, its days are
forgotten, and the costs of those days are Viessmann's again.

The daily statistics of a device with a meter, quantities and costs, are named
`(daily, meter)` instead of `(daily, Viessmann)`; their IDs stay the same. What
each day came to is stored in the same file as the prices of a sensor. While a
meter has no values for more than three hours, a repair says so. A heating rod
without a meter is not counted.
