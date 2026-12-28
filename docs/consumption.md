# Gas and electricity use

[README](../README.md) · [All pages](README.md)

Viessmann keeps gas and electricity use in lists per day, week, month and
year. The core integration shows the running periods; ViCare Extras adds the
**closed** ones, read from the same cached data (no extra API calls).

## Gas energy

Set the calorific value (*Brennwert*, kWh/m³, from your gas bill) in the
integration options to get **gas energy in kWh** (today / month / year,
heating and DHW) = gas m³ × calorific value - the real energy input.

- Only for devices that report gas in **m³**. If the API already reports
  kWh, no gas energy sensor is created (the core integration shows those
  values; multiplying them would give ~11× too much).
- Empty the field in the options to remove the gas energy sensors.
- **Changing the calorific value changes the statistics.** The sensors are
  `total_increasing`; a new value rescales the whole running total, and the
  long-term statistics (Energy dashboard) record that as a jump. For the
  Energy dashboard prefer the core integration's gas sensor in **m³** with a
  price per m³ - it does not depend on this value.

Why not an efficiency sensor: Viessmann's "heat production" is exactly
gas m³ × 10 kWh/m³, so heat/gas would always be the same constant.

For closed periods see [Gas history](#gas-history).

## Gas history

Most gas boilers report `heating.gas.consumption.heating/.dhw/.total`; each
period they report gets its own sensor:

- **Gas heating / hot water / total, previous day / week / month / year**
  (day and month enabled by default). Attributes: `period` (e.g.
  `2026-12-03`, `2026-W48`, `2026-11`, `2025`) and `history` with every closed
  period the device keeps, each with its date - also after Home Assistant was
  offline: 7 days, 12 months, and depending on the boiler 4 to 52 weeks and 1
  or 2 years.
- The unit is the one the API reports: newer boilers **m³**, older ones
  **kWh**. Nothing is converted. Without a known unit no sensor is created,
  and if the unit changes later the sensor is unknown until a restart.
- The calorific value does not apply here. Closed months and years in kWh
  are already there as *Gas energy … last month* and *last year* (disabled by
  default, see [Gas energy](#gas-energy)).

In summer Viessmann may not update the heating values for a day or more. *Gas
heating previous day* is then unknown until the next update.

## Electricity history and heat pump COP

Heat pumps, and gas boilers for their auxiliary power, report
`heating.power.consumption.heating/.dhw/.total`:

- **Electricity heating / hot water / total, previous day / week / month /
  year** (kWh; day and month enabled by default), with `period` and `history`
  as for gas: 7 days, 4 weeks, 12 months, 1 year.
- **COP heating / hot water, last month / last year** = heat produced ÷
  electricity used from Viessmann's summaries, with both values as
  attributes. Heat pumps only: on gas boilers the electricity is just the
  auxiliary power. There is no COP for single past days: the API reports
  heat only as summaries (today, last 7 days, month, year), not per closed
  day, and today's heat and electricity are updated at different times.
  While the two summaries report different months (or years), the COP is
  unknown; as long as both still report the period before, it shows that
  period's COP.

## Lists that stand still

The dates of the lists use Home Assistant's time zone, so it has to be the one
of the installation. While Viessmann's timestamp of a list is not in the running
period (for the previous day: not from today), it is not clear whether the list
has already moved on. The sensor is then unknown and leaves out `period` and
`history`; with a regular poll this only lasts until the next update. The state
is not reset at midnight itself, so an automation running right at a period
change should check `period` before using the value. Viessmann's
`...ValueReadAt` lags behind and is only passed through as `value_read_at`.

Viessmann sometimes stops moving a list while its timestamp stays current.
ViCare Extras checks every list and makes the sensor unknown, without `period`
and `history`; the attribute `array_check` says why:

- `frozen`: the period changed (midnight, Monday, the 1st, New Year) but the
  list stayed exactly the same, which a shift would not have done. It
  counts again as soon as it changes. Kept across restarts. Lists with the
  same value every day (all zeros in summer) can stay the same when they
  shift and are never called frozen.
- `inconsistent`: for a closed period, total is not heating + hot water
  (+ cooling), although it added up on this device before (remembered; some
  devices never add up, they are not affected). It cannot tell which list
  is wrong, so all three are unknown, unless one of them is already known
  to be frozen.
- `inconsistent` also: the days of the running week do not add up to the
  week, or the months of the running year to the year, although they did
  on this device before (remembered per circuit). This catches a stuck week
  or month list long before its period changes. A day list seen moving on
  into today is trusted over the week; otherwise, if only one of the two
  changed in the last 24 hours, that one is trusted.

For gas there are two differences:

- Older boilers read the week, month and year less often than the days. Days
  and week, or months and year, therefore only count as `inconsistent` when
  the week or year is ahead by more than two days' gas.
- On a device with a fuel cell the total includes its gas, so there only a
  total below heating + hot water is `inconsistent`.

The diagnostics list the status of every list under `gas_arrays` and
`electricity_arrays`. For electricity they also list the running period on its
own, as `day[0]`, `week[0]`, `month[0]` and `year[0]`: `implausible` when total
is below heating + hot water (only on devices where the closed periods add up),
or when today's heat produced ÷ electricity of heating or hot water is above 10
once at least 5 kWh of heat were made (not on gas boilers). It is `ok` again as
soon as both fit. The closed periods and their import are not affected. The
running period of gas is not judged.

## Daily values in the long-term statistics (opt-in)

Two options write every closed day of these lists as an external statistic, for
the Energy dashboard and the statistics cards. Importing one does not import the
other.

### Daily electricity in the long-term statistics (opt-in)

Enable **Import daily electricity into long-term statistics** to write
`vicare_extras:<device>_electricity_heating`, `_dhw` and `_total` in kWh. Add
them under *Energy → Individual devices* (or as grid consumption).

- Days missed while Home Assistant was offline are filled in after the
  restart, as long as Viessmann still has them (7 closed days).
- Only lists seen moving on into the running day are written, never a
  frozen or inconsistent one (see [above](#lists-that-stand-still)). Right after
  installing or updating, the first import can therefore take until the next
  midnight.
- The whole window is written again when it changes, so a day Viessmann
  corrects afterwards is updated; a day is never counted twice.
- Add either `_total` **or** `_heating` and `_dhw` to the Energy dashboard,
  not all three (double counting), and not next to a real meter that
  already measures the heat pump.
- The values come one day late: *Today* stays empty, yesterday fills in
  once Viessmann closes the day.
- The day is stored in the hour starting at local midnight (Home
  Assistant's time zone, which has to be the installation's): day, month
  and year views are exact, the hourly view shows one bar per day.
- If you change Home Assistant's time zone after the first import, the
  stored days sit under the old time zone. Fixing that means deleting the
  three statistics (*Developer tools → Statistics*), and **that deletes
  their whole history**: only the last 7 days can be written again. Take a
  backup first if you need the older data. Then reload ViCare Extras (or
  restart Home Assistant) so the next fetch writes the 7 days at once;
  otherwise it happens with the next new day or after an hour.
- Switching the option off stops the import; the statistics stay (delete
  them under *Developer tools → Statistics*).

### Daily gas in the long-term statistics (opt-in)

Enable **Import daily gas consumption into long-term statistics** to write
`vicare_extras:<device>_gas_heating`, `_dhw` and `_total` in m³ or kWh, as the
API reports it. Add them under *Energy → Gas consumption*.

- Everything not said here is as for
  [electricity](#daily-electricity-in-the-long-term-statistics-opt-in): one
  day late, 7 days are filled in, the first import can take until the next
  midnight. Add `_total` **or** `_heating` and `_dhw`, not all three, and not
  next to the core integration's gas sensor or a real gas meter (double
  counting).
- With a gas tariff or entered months it comes from the diary and has more, see
  [Gas statistic from the diary](gas-costs.md#gas-statistic-from-the-diary).
- If the API changes the unit of a device, nothing more is written and the log
  says so: m³ and kWh cannot share one sum. Delete the statistic under
  *Developer tools → Statistics* to start again (**this deletes its
  history**). Once there is a gas diary, also remove ViCare Extras and set it
  up again: the diary keeps the old unit.
