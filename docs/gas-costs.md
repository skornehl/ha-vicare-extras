# Gas tariffs and costs

[README](../README.md) · [All pages](README.md)

Under *Settings → Devices & services → ViCare Extras* choose **Add gas
tariff**, or use the [settings page](settings-page.md). A tariff applies from its
date until the next one starts. Enter older ones too, then the costs go back as
far as there are quantities.

| Field | Meaning |
|---|---|
| Valid from | first day of the tariff |
| Calorific value, state number | *Brennwert* and *Zustandszahl* from the gas bill, for m³ → kWh. If you only know the finished factor, enter it as the calorific value. Not asked for devices that report kWh |
| Factor from a gas bill | instead of the calorific value: the kWh of a bill, its first and its last day, see [below](#factor-from-the-gas-bill) |
| Unit price | per kWh including tax, in the currency of Home Assistant |
| Standing charge | per year including tax, optional. Counted per day: a 365th, in leap years a 366th |

A tariff can be changed or deleted at any time. The costs are then worked out
again from its date on; the quantities never change. Deleting the last gas
tariff deletes the gas cost statistics, with their whole history.

**Sensors** for each device with gas: *Gas cost previous day / previous month /
previous year / this month / this year*. Heating, hot water and standing
charge together, with the parts as attributes (`energy_cost`,
`standing_charge`, `heating_cost`, `hot_water_cost`, `gas`, `energy_kwh`). The
sensors of closed periods have a dated `history`. `estimated_days` says how
many days were estimated, `missing_days` how many have no gas value or no
tariff.

**Heating season.** To compare whole winters instead of calendar years, choose
the month your heating season starts with under **Start of the heating season**
in the options or on the [settings page](settings-page.md), for example July.
*Gas cost this heating season* and *Gas cost previous heating season*
have the same attributes for the twelve months from the first day of that month
on, with a `period` such as `2026/27`. Another month works them out again for the
past too, as far back as the days are known. Days before the first tariff, or
before the first known day, are in `missing_days`: unlike the calendar year, a
season is not completed from Viessmann's yearly values. Without a month there
are no such sensors.

**Statistics** with one value per day, today included:

| Statistic | Content |
|---|---|
| `vicare_extras:<device>_gas_cost_heating` | heating, unit price only |
| `vicare_extras:<device>_gas_cost_dhw` | hot water, unit price only |
| `vicare_extras:<device>_gas_cost_total` | heating, hot water and standing charge |

- **Statistics graph card:** choose the statistic, *Change* and the period,
  for example month.
- **Energy dashboard:** open the gas source and choose *Use an entity tracking
  the total costs*: `…_gas_cost_heating` for heating, `…_gas_cost_dhw` for hot
  water. **Never `…_gas_cost_total` next to these two**, it would count
  everything twice. This works with the core integration's gas sensors
  and with [our daily gas statistic](consumption.md#daily-gas-in-the-long-term-statistics-opt-in).
  The cost of a day is one bar at midnight.
  - The **standing charge is not in** heating and hot water, so the dashboard
    shows the cost of the gas alone.
  - If the total gas is your only gas source, for example with a fuel cell or a
    device that reports nothing else, use `…_gas_cost_total` for it. It includes
    the standing charge.

**Where the quantities come from.** With the first tariff ViCare Extras starts
a diary of the gas per day, month and year, so nothing is lost when
Viessmann's lists forget it. For each day and circuit exactly one source
counts, the first one that has it:

1. Viessmann's day list, once it was seen moving on
2. our daily gas statistic, if you import it
3. the long-term statistics of the core integration's *gas consumption today*
   sensors, found even if they were renamed

The statistics of other integrations are only read, never changed. A day on
which such a sensor jumped or stood still is ignored; a day without data around
midnight is incomplete. What is missing comes from Viessmann's month value: the
gas no day accounts for is spread evenly over the missing and incomplete days,
which are then `estimated`. Without a month value incomplete days count with
what was measured, also as `estimated`, and missing days stay empty.

Days of the core sensors are often a little low, because the last reading
before midnight is missing; they are scaled to the month value. They only count
as estimated when they are off by more than 5 % and more than 0.1 m³ (1 kWh)
per day.

## Factor from the gas bill

Viessmann only estimates the m³, so calorific value × m³ rarely gives the kWh
of the bill. With the kWh and the period of a bill the factor is worked out
instead: kWh of the bill ÷ m³ ViCare Extras knows for that period, heating and
hot water together. The form shows the factor before it is saved.

- If every tariff of the billed period uses the bill, the kWh of that period
  are exactly those of the bill.
- The period can begin and end on any day. It does not have to be that of the
  tariff: two tariffs of one billing year use the same bill. A new tariff is
  filled in with the bill of the latest one; empty its kWh to use the calorific
  value instead.
- When the next bill arrives, add a new tariff from the first day of its
  period, also if the price is the same. Putting the new bill into the old
  tariff would change the years before as well.
- Every day of the period needs a gas value; otherwise the form names the
  missing days. Estimated days are fine, so enter old months first, then the
  bill. The days before the boiler was connected to ViCare are missing too,
  although Viessmann lists them as 0: enter those months, and the month it was
  connected as a whole.
- The factor follows when quantities change, for example after entering a month
  again, and the kWh stay those of the bill. If days are missing later, the
  last factor is used. While a bill ends in the running month, the factor rests
  until that month is over.
- A factor outside 5 to 15 is refused: then the period or a quantity is wrong.
- A gas stove on the same meter ends up in the factor, and so in heating and
  hot water.
- Several devices in m³ are added up, for example after a change of the boiler.
  It does not work if one of them reports kWh, nor for a fuel cell in entered
  months, because its own gas is missing there.

## Entering old months

The lists reach back a year at most. Older months, for example from a table of
your own, can be entered as one number per month for heating and hot water:
paste them on the [settings page](settings-page.md), or use the action
[`vicare_extras.import_gas_months`](actions.md#vicare_extrasimport_gas_months):

1. Run it as it is. It only checks, and answers how each month would be used
   and which ones do not fit what is known (`differences`). Closed years are
   compared with Viessmann's year value, as long as the device still has it.
   That is how you notice a table that slipped by a row.
2. Run it again with `dry_run: false`.
3. Enter the tariffs of that time, with the calorific value or a
   [bill](#factor-from-the-gas-bill).

A month is spread evenly over its days: week, month and year are right, the
day view shows equal bars. A statistic cannot mark them as estimated. Entered
months never win against measured values: with days missing they fill the rest,
and where Viessmann has the month they are not used. Only a difference small
enough to be rounding (see above: 5 % or 0.1 m³ per day) is evened out, by
scaling the days of the core sensors to the month. The zeros in Viessmann's
list from before the boiler was connected do not count as a month it has, and
in the month it was connected the entered value counts, as Viessmann only has
the rest of that month.

[`vicare_extras.remove_imported_gas_months`](actions.md#vicare_extrasremove_imported_gas_months)
takes them out again and leaves measured values alone.

## Gas statistic from the diary

With **Import daily gas consumption into long-term statistics** switched on,
[our gas statistic](consumption.md#daily-gas-in-the-long-term-statistics-opt-in) comes from
the diary as soon as there is one (after the first tariff or entered month). It
then also has today's gas, the older days and months from the diary, and the
months you entered. Heating and hot water then match their costs on every day,
so it is the better source for the Energy dashboard; **replace** the core
integration's gas sensor with it, do not add it. It has one bar per day, the
core's sensor one per hour. `…_gas_total` is heating + hot water; where one of
them is only estimated, the total the device measured counts instead.

## Good to know about gas costs

- With the calorific value the costs depend on Viessmann's gas quantities,
  which are estimated by the boiler and not read from the meter. With the
  factor from a bill that no longer matters for the billed period.
- A closed year without days and months is completed from Viessmann's year
  value, if one tariff covers all of it. Only the *previous year* sensor shows
  that, not the statistics.
- With several gas devices each one gets its own costs, without the standing
  charge while both are in use.
- The gas energy sensors keep using the calorific value of the options, so
  their running totals do not jump with a new tariff.
- If you delete all tariffs, the sensors and the cost statistics go, the diary
  stays. Removing ViCare Extras deletes the diary and leaves the statistics.
  Set up again, it takes the gas from our gas statistic; entered months then
  count as measured days and cannot be taken out one by one any more.
- If the diary is lost, costs of days it can no longer work out are taken over
  from the statistics. They stay as they are and do not follow later tariff
  changes; `kept_cost_days` in the diagnostics says how many there are.
