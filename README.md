# ViCare Extras

[![Marketplace: custom repository](https://img.shields.io/badge/Marketplace-Custom-41BDF5?style=for-the-badge&logo=homeassistant&logoColor=white)](https://www.home-assistant.io/integrations/marketplace/#custom-repositories)
[![Release](https://img.shields.io/github/v/release/skornehl/ha-vicare-extras?style=for-the-badge&color=6366F1)](https://github.com/skornehl/ha-vicare-extras/releases)
[![Home Assistant 2026.1+](https://img.shields.io/badge/Home%20Assistant-2026.1%2B-18BCF2?style=for-the-badge&logo=homeassistant&logoColor=white)](https://www.home-assistant.io/)
[![Checks](https://img.shields.io/github/actions/workflow/status/skornehl/ha-vicare-extras/validate.yml?branch=main&style=for-the-badge&label=checks)](https://github.com/skornehl/ha-vicare-extras/actions/workflows/validate.yml)
[![License](https://img.shields.io/github/license/skornehl/ha-vicare-extras?style=for-the-badge&color=9333EA)](LICENSE)
![AI assisted](https://img.shields.io/badge/AI-assisted-8B5CF6?style=for-the-badge)
[![Buy Me a Coffee](https://img.shields.io/badge/Buy%20Me%20a%20Coffee-support-yellow?style=for-the-badge&logo=buymeacoffee&logoColor=black)](https://buymeacoffee.com/skornehl)
[![PayPal](https://img.shields.io/badge/PayPal-support-blue?style=for-the-badge&logo=paypal&logoColor=white)](https://paypal.me/Kornehl)

Home Assistant custom integration that exposes the Viessmann ViCare API
features the core [`vicare`](https://www.home-assistant.io/integrations/vicare/)
integration does not turn into entities - for example heat production,
malfunction state and device messages, burner stop reasons, DHW hygiene
(legionella protection), holiday programs and schedules.

It is an **add-on to the core integration, not a replacement**:

- no login of its own - it reuses the core ViCare config entry
- **no API calls of its own** - it reads the feature payload the core
  integration already fetched into PyViCare's cache. The free Viessmann API
  tier allows roughly 1450 calls per day, which the core integration
  already uses up almost completely with three devices, so any extra
  polling would hit the rate limit
- entities are attached to the existing ViCare devices

## Use cases

- **Know when the boiler needs you.** *Malfunction* and the status messages
  show when the boiler locks out or reports an error, *System pressure
  outside normal range* when the water needs topping up. A notification
  tells you before the house gets cold.
- **Legionella protection from Home Assistant.** Switch it on, set the
  temperature, the day and the start time, or start a run right away, for
  example after a holiday.
- **Holidays from your calendar.** An automation schedules the holiday
  program when the calendar says you are away, and moves its end when you
  come back early.
- **How efficient is the heat pump?** The COP per month and year, and the
  daily electricity in the Energy dashboard, come from Viessmann's own
  meters.
- **Gas energy that matches your bill.** With the calorific value from your
  gas bill, gas use is shown in kWh instead of Viessmann's 10 kWh/m³
  estimate.
- **How much gas did we use last month?** Gas per previous day, week, month
  and year, with the dated values Viessmann still keeps, and on request as
  daily values in the Energy dashboard.
- **What did the gas cost, and the electricity of the heat pump?** Enter your
  tariffs with the date they start, and see the cost per day, month and year,
  also for the past.
- **A dynamic electricity tariff and a meter of your own.** The price can come
  from a sensor with the price of every hour or quarter of an hour, and the
  quantities from a meter of the heat pump in Home Assistant instead of
  Viessmann's values.
- **Schedules without the app.** Set, copy or reset days of the heating, hot
  water and circulation schedules from scripts, for example a different hot
  water plan for the weekend.

## Supported devices

ViCare Extras works with the devices the core
[ViCare integration](https://www.home-assistant.io/integrations/vicare/) sets
up: Viessmann gas boilers, heat pumps and the other devices connected to the
ViCare cloud. An entity is only created when the device reports the feature
behind it, so what you get depends on the model.

Known to work:

- Vitodens 200 (E3), gas condensing boiler: the device ViCare Extras is
  developed on
- Vitodens 111 on a Vitoconnect Heatbox2 (OpenTherm, API model
  `OT_Heating_System_69`), gas condensing boiler: values and
  `execute_command`
- Vitodens 300-W, gas condensing boiler: gas sensors
- Vitocal 250-A, heat pump: electricity history and COP
- Vitocal 200-A (CU401B S 64), heat pump: electricity costs with an external
  meter and a price sensor. It reports no electricity consumption of its own
- Vitocal 200-S, heat pump (may be shown as "E3 Vitocal 16"): additional
  sensors; it reports the SEER and the hysteresis of cooling

In use, not confirmed in detail: Vitocal 150-A.

Not supported:

- devices the core ViCare integration does not set up, for example Viessmann
  devices that are not connected to the ViCare cloud
- values the API does not report for a device; gas energy only for devices
  that report gas in m³, gas history only for the periods a device reports
  (a Vitodens 050-W reports no past days, weeks, months or years as lists),
  and COP only for devices without gas consumption (heat pumps)

## What you get

### Read (since v0.1)

Enabled by default (tested on a Vitodens 200 / E3):

| Entity | Feature |
|---|---|
| Heat produced, heating and DHW (today / month / year) - on gas boilers **an estimate**: Viessmann derives it as gas m³ × 10 kWh/m³, it is not measured (heat pumps report their own value) | `heating.heat.production.summary.*` |
| Hydraulic separator temperature | `heating.sensors.temperature.hydraulicSeparator` (the core entity stays empty on gas boilers) |
| Target supply temperature per heating circuit | `heating.circuits.{x}.temperature` (the core reads it per circuit from Home Assistant 2027.1 on) |
| Internal boiler pump (running) and its set output in % | `heating.boiler.pumps.internal`, `heating.boiler.pumps.internal.target` |
| Malfunction, external locks (the heating lock is deprecated, see below) | `device.lock.*`, `heating.external.lock` |
| Status / service / info messages (count + entries) | `device.messages.*.raw` |
| Burner stop counters by reason | `device.timeseries.burner.stops` |
| Legionella protection running | `heating.dhw.hygiene` |
| Holiday / holiday at home (with start/end) | `heating.operating.programs.holiday*` |
| Schedules for heating circuit, DHW, circulation (entries as attributes) | `*.schedule` |
| Forced-from-schedule, energy saving (with reason), summer eco (deprecated, see below) | `heating.circuits.N.operating.programs.*` |
| Boiler target temperature | `heating.boiler.temperature` |
| API data from (diagnostic timestamp, one per device) | time of the core integration's last API fetch |

Since v0.7 the fetch time is this one sensor instead of an `api_data_from`
attribute on every entity: an attribute that changes on every poll makes the
recorder write a new row for every entity each time.

Burner stops come in two windows: "total" counts since the counter reset,
"last stops" covers the most recent stops (46 on a Vitodens 200), not a time
span, so it can go down. The same features also report the burner runtime in
seconds over both windows (`timeAllStops`, `timeLastStops`). These are
duration sensors ("Burner runtime"), disabled by default; earlier versions
mislabeled them as a stop reason "time limit".

**Deprecated by Viessmann:** two of these values come from features the API
marks as deprecated (removal announced for 2024-09-15), though some devices
still report them. Their entities stay, but new installations get them
disabled; entities that already exist keep their state.

- *External lock heating* (`heating_external_lock`, `heating.external.lock`)
  is replaced by *External lock device* (`device_external_lock`,
  `device.lock.external`).
- *Summer eco circuit N* (`circuit_N_program_summerEco`,
  `heating.circuits.N.operating.programs.summerEco`) is replaced by the energy
  saving program, *Energy saving mode circuit N*
  (`circuit_N_program_reducedEnergySaving`), and the eco program
  (`heating.circuits.N.operating.programs.eco`, the *Eco* preset of the core
  climate entity).

### More data points (since v1.3)

From the Viessmann data point list. Each entity is created only when the
device reports the feature; the right column says what it means according to
Viessmann.

| Entity | Feature | Meaning |
|---|---|---|
| System pressure outside normal range (problem) | `heating.configuration.pressure.total` + `heating.sensors.pressure.supply` | on when the pressure is outside default ± normal delta (1.0-2.0 bar on a Vitodens 200); the limits, the maximum and the error threshold are attributes |
| Ignition time statistics, ionization monitoring statistics, water pressure peaks (diagnostic) | `device.timeseries.ignitionTimeSteps`, `.monitoringIonization`, `.water.pressure.peaks` | frequency in statistical classes: the state is the sum, `class_N` and `class_N_last` are attributes. Viessmann does not document the class boundaries |
| Primary circuit target temperature | `heating.boiler.temperature.current` | set temperature of the primary heating circuit (despite the name, not a measured value) |
| Calculated outside temperature | `heating.calculated.temperature.outside` | outside temperature with the damping applied |
| Outside temperature damping (diagnostic) | `heating.configuration.temperature.outside.DampingFactor` | damping of the outside temperature |
| Burner N target temperature | `heating.burners.N.demand.temperature` | target burner temperature |
| Allengra return temperature | `heating.sensors.temperature.allengra` | return temperature of the Allengra sensor |
| Summer eco function circuit N, Summer eco threshold circuit N | `heating.circuits.N.configuration.summerEco.absolute` | summer eco on/off and its outside temperature threshold |
| Minimum / maximum supply temperature circuit N | `heating.circuits.N.temperature.levels` | limits of the supply temperature |
| Energy saving mode normal / comfort, cooling energy saving mode reduced / normal / comfort, per circuit (with reason) | `heating.circuits.N.operating.programs.*EnergySaving` | energy saving while that program is scheduled |
| Scald protection | `heating.dhw.scaldProtection` | DHW scald protection active |
| Hot water hysteresis (diagnostic) | `heating.dhw.temperature.hysteresis` | the single hysteresis value of heat pumps; switch-on and switch-off values are numbers in the core |
| Hot water minimum / maximum / default temperature (diagnostic) | `heating.dhw.temperature.levels` | DHW temperature range |
| Buffer, central heating and hot water cylinder size (diagnostic) | `heating.configuration.*CylinderSize` | configured size in liters, 0 = none |
| House heating load, house orientation (diagnostic) | `heating.configuration.houseHeatingLoad`, `.houseOrientation` | heating load per m² and year, orientation in degrees |
| Gas type (diagnostic) | `heating.gas.configuration.type`, else the deprecated `heating.configuration.gasType` | configured gas type |
| Internal pump / hot water cylinder pump default limit (diagnostic) | `heating.configuration.internalPumps`, `.dhwCylinderPump` | default pump limit in %, minimum and maximum as attributes |
| Logbook (count + entries) | `device.messages.logbook` | the up to five latest logbook entries of the controller |
| Device status, D6 errors (diagnostic) | `device.status`, `device.messages.errors.counter.d6` | whether the device is OK, number of D6 errors |
| Maintenance mode, external demand | `device.maintenance`, `device.demand.external` | maintenance mode state, demand by an external influence |
| Wireless remote controller (diagnostic) | `tcu.features.wirelessRemoteController` | whether a wireless remote controller can be connected |
| Burner N error status, target modulation, start preconditions (diagnostic), oxygen | `heating.burners.N.errorStatus`, `.demand.modulation`, `.preConditions`, `.sensors.o2` | `errorStatus` replaces the deprecated `heating.burners.N.automatic` |
| Flue gas temperature, flue gas oxygen | `heating.flue.sensors.temperature.main`, `heating.flue.sensors.o2.lambda` | measured flue gas temperature, oxygen from the lambda sensor (sensor status as attribute) |
| Total burner modulation, system return temperature | `heating.burners.modulation.total`, `heating.sensors.temperature.systemReturn` | values of a cascade |
| Common return temperature, common supply target temperature | `heating.boiler.sensors.temperature.commonReturn`, `heating.temperature.commonSupply` | |
| Return boost target temperature, return boost temperature | `heating.increasedReturn.temperature`, `heating.sensors.temperature.increasedReturn` | return temperature increase, e.g. behind a buffer |
| Boiler circuit pump, hot water pump secondary circuit (running) | `heating.boiler.pumps.circuit`, `heating.dhw.pumps.secondary` | |
| Internal pump 1 / 2 default limit (diagnostic) | `heating.configuration.internalPumpOne`, `.internalPumpTwo` | like the internal pumps above |
| Minimum / maximum flow temperature (diagnostic) | `heating.configuration.flow.temperature.min`, `.max` | |
| Hot water cylinder maximum temperature (diagnostic) | `heating.dhw.configuration.temperature.dhwCylinder.max`, else the deprecated `heating.configuration.dhw.temperature.dhwCylinder.max` | |
| Anode current (diagnostic), hot water cylinder frost protection | `heating.dhw.sensors.dhwCylinder.rustSurveillance.anode`, `heating.dhw.dhwCylinder.frostprotection` | current of the anode control sensor in mA |
| Zone connected / zone heat demand circuit N | `heating.circuits.N.zone.mode`, `.zone.demand` | whether a zone is connected to the circuit, whether one of its zones needs heat |
| Heating hysteresis switch-on / switch-off circuit N (diagnostic) | `heating.circuits.N.heating.hysteresis.switch` | relative to the circuit's target temperature |
| Cooling hysteresis activation / deactivation threshold circuit N (diagnostic, since v1.11) | `heating.circuits.N.cooling.hysteresis` | with the unit the device reports |
| COP photovoltaic (since v1.11) | `heating.cop.photovoltaic` | the heat pump's own figure, by its name for operation with photovoltaic power. It replaces `heating.cop.green`; how it is calculated is not known. It was 0 in all public data seen so far |
| SEER cooling (since v1.11) | `heating.seer.cooling` | seasonal energy efficiency ratio of cooling, reported by the heat pump |
| Secondary circulation pump circuit N, dew point detector circuit N (diagnostic) | `heating.circuits.N.circulation.secondaryPump`, `.sensors.humidity.dewpoint` | |
| Room temperature sensor status circuit N (diagnostic, since v1.9.1) | `heating.circuits.N.sensors.temperature.room`, property `status` | whether the room temperature sensor of the circuit is connected, as reported by Viessmann: `connected`, on other temperature sensors also `notConnected` and `error`. The temperature itself is in the core |
| Schedule hot water circuit N (+ today) | `heating.circuits.N.dhw.schedule` | hot water schedule of one circuit |

Several features of the second block are in no PyViCare test fixture, so
their property names come from the description. Such an entity is only
created when the property it reads is there; otherwise the feature stays a
generic diagnostic.

These features had disabled generic entities before (see below); those are
removed now that the curated entities exist. The room temperature sensor
status never had one: without the property `status` there is no entity. In
automations check whether it is `connected`; it is not known which other
values a room sensor reports.

What the core integration covers is derived from the PyViCare getters it
calls, last updated for Home Assistant 2026.12.2 (heat pumps, buffers,
ventilation, solar, ESS, TRVs, rooms, water softeners).

Every other enabled feature property that the core integration does not
cover is created as a **disabled diagnostic entity**, so everything the API
reports is reachable. Excluded on purpose: `device.setDefaultValues`
(factory reset), house location, daylight saving, serial numbers.

### Write (since v0.2)

Every command is validated against the definition the API ships with the
feature (`isExecutable`, min/max/stepping/enum/regEx, schedule rules) before
it is sent. One command costs one API call plus one refresh.

| Entity / service | Command |
|---|---|
| Switch *Legionella protection* | `heating.dhw.hygiene` `setEnabled` |
| Button *Start legionella protection now* | `heating.dhw.hygiene` `activate` |
| Number *Legionella protection temperature* | `heating.dhw.temperature.hygiene` `setTemperature` |
| Select *Legionella protection day* (daily or a weekday) + Time *Legionella protection start time* (10-minute steps) | `heating.dhw.hygiene.trigger` `triggerDaily` / `triggerOncePerWeek` |
| Switch *Hold schedule program circuit N* (since v1.3): keeps the program the schedule started running until switched off | `heating.circuits.N.operating.programs.forcedLastFromSchedule` `activate` / `deactivate` |
| `vicare_extras.set_holiday` / `change_holiday_end` / `cancel_holiday` | `heating.operating.programs.holiday` / `holidayAtHome` |
| `vicare_extras.execute_command` (opt-in, see below) | any other command of any feature, same validation (blocked: factory reset) |

A legionella trigger that runs on several (but not all) weekdays, set in the
ViCare app, shows no day option; changing only its time is refused instead of
silently turning it into a daily trigger.

**`execute_command` is admin-only.** A non-admin user who runs a script that
calls it gets "Unauthorized"; automations are not affected. The holiday and
schedule actions are normal user actions, like the entities of this
integration.

**`execute_command` is opt-in.** It can send any command of any feature, so
it is off for new installations. Turn it on in the integration options
("Allow raw API commands"). Installations that existed before 1.0.0 are
migrated with it switched on, so their automations keep working. Parameters
are always validated against the API's own constraints; a parameter type the
integration cannot validate, or a format rule (regEx) it cannot evaluate, is
refused instead of sent.

When several devices support an action, `device_id` is required (before 1.0.0
the first device was used silently). The fields of every action are listed
under [Actions](#actions).

### Schedules (since v0.3)

`schedule` is `heating` (the lowest heating circuit with an enabled
schedule, or the circuit whose device you choose; before 1.0.0 always circuit
1), `heating_circuit_N`, `dhw` or `circulation`. The API only accepts a whole
week, so day-level services read the current week, change the requested days
and send it back.

| Service | What it does |
|---|---|
| `vicare_extras.set_schedule_day` | replace the slots of one or more days, e.g. `entries: [{start: "05:30", end: "06:30"}]` (mode defaults to `on` / `normal`) |
| `vicare_extras.copy_schedule_day` | copy one day to other days |
| `vicare_extras.reset_schedule_day` | reset one day to the boiler default |
| `vicare_extras.reset_schedule` | reset the whole week (save it with `get_schedule` first) |
| `vicare_extras.get_schedule` | return the week, allowed modes and limits as service response |

Plus a sensor *Schedule … today* per schedule showing today's slots. A slot
may end at `24:00` but not start there. The fields are listed under
[Schedule actions](#schedule-actions).

### Gas energy (since v0.4)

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

For closed periods see [Gas history](#gas-history-since-v15).

Why not an efficiency sensor: Viessmann's "heat production" is exactly
gas m³ × 10 kWh/m³ (checked against two years of data), so heat/gas would
always be the same constant.

### Electricity history and heat pump COP (since v1.4)

Heat pumps (and gas boilers, for their auxiliary power) report electricity
use per day, week, month and year
(`heating.power.consumption.heating/.dhw/.total`). The core integration shows
the running periods; ViCare Extras adds the **closed** ones, read from the
same cached data (no extra API calls):

- **Electricity heating / hot water / total, previous day / week / month /
  year** (kWh; day and month enabled by default). Attributes: `period`
  (e.g. `2026-12-03`, `2026-W48`, `2026-11`, `2025`) and `history` with
  all closed periods Viessmann still keeps (7 days, 4 weeks, 12 months,
  1 year), each with its date - also after Home Assistant was offline.
- **COP heating / hot water, last month / last year** = heat produced ÷
  electricity used from Viessmann's summaries, with both values as
  attributes. Heat pumps only: on gas boilers the electricity is just the
  auxiliary power. There is no COP for single past days: the API reports
  heat only as summaries (today, last 7 days, month, year), not per closed
  day, and today's heat and electricity are updated at different times.
  While the two summaries report different months (or years), the COP is
  unknown; as long as both still report the period before, it shows that
  period's COP.

Index 0 of the arrays is the period of the feature's own timestamp (checked
against a Vitocal 250-A: the arrays move on at local midnight, weeks start on
Monday). `...ValueReadAt` lags behind and is only passed through as
`value_read_at`. The dates use Home Assistant's time zone, so it has to be
the one of the installation. While the feature's timestamp is not in the
running period (for the previous day: not from today), the array may already
have moved on, or not yet; the sensor is then unknown and leaves out `period`
and `history`. With a regular poll this only lasts until the next update.
The state is not reset at midnight itself, so an automation running right at
a period change should check `period` before using the value.

Viessmann sometimes stops moving an array while its timestamp stays current
(a Vitocal 250-A in December 2026: on 8 Dec the previous day still showed
3 Dec). ViCare Extras checks every array and makes the sensor unknown, without
`period` and `history`; the attribute `array_check` says why:

- `frozen`: the period changed (midnight, Monday, the 1st, New Year) but the
  array stayed exactly the same, which a shift would not have done. It
  counts again as soon as it changes. Kept across restarts. Arrays with the
  same value every day (all zeros in summer) can stay the same when they
  shift and are never called frozen.
- `inconsistent`: for a closed period, total is not heating + hot water
  (+ cooling), although it added up on this device before (remembered; some
  devices never add up, they are not affected). It cannot tell which array
  is wrong, so all three are unknown, unless one of them is already known
  to be frozen.
- `inconsistent` also: the days of the running week do not add up to the
  week, or the months of the running year to the year, although they did
  on this device before (remembered per circuit). This catches a stuck week
  or month array long before its period changes. A day array seen moving on
  into today is trusted over the week; otherwise, if only one of the two
  changed in the last 24 hours, that one is trusted.

The diagnostics list the status of every array under `electricity_arrays`.
They also list the running period (index 0) on its own, as `day[0]`,
`week[0]`, `month[0]` and `year[0]`: `implausible` when total is below
heating + hot water (only on devices where the closed periods add up), or
when today's heat produced ÷ electricity of heating or hot water is above 10
once at least 5 kWh of heat were made (not on gas boilers). It is `ok` again
as soon as both fit. ViCare Extras has no sensor for the running period (the
core integration shows it), and the closed periods and their import are not
affected.

#### Daily electricity in the long-term statistics (opt-in)

Enable **Import daily electricity into long-term statistics** in the
integration options to write every closed day of these arrays as an external
statistic (`vicare_extras:<device>_electricity_heating`, `_dhw`, `_total`,
kWh). Add it under *Energy → Individual devices* (or as grid consumption).

- Days missed while Home Assistant was offline are filled in after the
  restart, as long as Viessmann still has them (7 closed days).
- Only arrays seen moving on into the running day are written, never a
  frozen or inconsistent one (see above). Right after installing or
  updating, the first import can therefore take until the next midnight.
- **1.4.0 could import wrong days:** from a frozen array it wrote the old
  values under new dates. If you enabled the import in 1.4.0, check the
  days since then under *Developer tools → Statistics*. Days still in
  Viessmann's 7-day window are rewritten correctly once the array moves
  again; fix older ones there with *Adjust sum*.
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

### Gas history (since v1.5)

Most gas boilers report gas use per day, week, month and year
(`heating.gas.consumption.heating/.dhw/.total`); each period they report gets
its own sensor. The core integration shows
the running periods; ViCare Extras adds the **closed** ones, read from the
same cached data (no extra API calls):

- **Gas heating / hot water / total, previous day / week / month / year**
  (day and month enabled by default), with the attributes `period` and
  `history` as for [electricity](#electricity-history-and-heat-pump-cop-since-v14).
  `history` has every closed period the device keeps: 7 days, 12 months, and
  depending on the boiler 4 to 52 weeks and 1 or 2 years.
- The unit is the one the API reports: newer boilers **m³**, older ones
  **kWh**. Nothing is converted. Without a known unit no sensor is created,
  and if the unit changes later the sensor is unknown until a restart.
- The calorific value does not apply here. Closed months and years in kWh
  are already there as *Gas energy … last month* and *last year* (disabled by
  default, see [Gas energy](#gas-energy-since-v04)).

The arrays are checked like the electricity ones (`array_check` is `frozen`
or `inconsistent`, the diagnostics list them under `gas_arrays`), with these
differences:

- Older boilers read the week, month and year less often than the days. Days
  and week, or months and year, therefore only count as `inconsistent` when
  the week or year is ahead by more than two days' gas.
- On a device with a fuel cell the total includes its gas, so there only a
  total below heating + hot water is `inconsistent`.
- The running period is not judged: on a Vitodens 200-W today's total stayed
  behind heating + hot water for hours.

In summer Viessmann may not update the heating values for a day or more. *Gas
heating previous day* is then unknown until the next update.

#### Daily gas in the long-term statistics (opt-in)

Enable **Import daily gas consumption into long-term statistics** to write
every closed day as an external statistic (`vicare_extras:<device>_gas_heating`,
`_dhw`, `_total`) in m³ or kWh, as the API reports it. Add it under *Energy →
Gas consumption*.

- It is an option of its own: importing electricity does not import gas.
- Everything else is as for
  [electricity](#daily-electricity-in-the-long-term-statistics-opt-in): one
  day late, 7 days are filled in, the first import can take until the next
  midnight. Add `_total` **or** `_heating` and `_dhw`, not all three, and not
  next to the core integration's gas sensor or a real gas meter (double
  counting).
- With a gas tariff or entered months it comes from the diary and has more, see
  [Gas statistic from the diary](#gas-statistic-from-the-diary).
- If the API changes the unit of a device, nothing more is written and the log
  says so: m³ and kWh cannot share one sum. Delete the statistic under
  *Developer tools → Statistics* to start again (**this deletes its
  history**). Once there is a gas diary, also remove ViCare Extras and set it
  up again: the diary keeps the old unit.

### Gas tariffs and costs (since v1.6)

Under *Settings → Devices & services → ViCare Extras* choose **Add gas
tariff**. A tariff applies from its date until the next one starts. Enter
older ones too, then the costs go back as far as there are quantities.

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
  and with [our daily gas statistic](#daily-gas-in-the-long-term-statistics-opt-in).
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
which such a sensor jumped or stood still is ignored. A day without data around
midnight is incomplete. What is missing comes from Viessmann's month value: the
gas of the month that no day accounts for is spread evenly over the missing and
incomplete days. These days are `estimated`. Without a month value incomplete
days count with what was measured, also as `estimated`, and missing days stay
empty.

Days of the core sensors are often a little low, because the last reading
before midnight is missing; they are scaled to the month value. They only count
as estimated when they are off by more than 5 % and more than 0.1 m³ (1 kWh)
per day.

#### Factor from the gas bill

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

#### Entering old months

The lists reach back a year at most. Older months, for example from a table of
your own, can be entered with the action
[`vicare_extras.import_gas_months`](#vicare_extrasimport_gas_months): one
number per month for heating and hot water.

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

[`vicare_extras.remove_imported_gas_months`](#vicare_extrasremove_imported_gas_months)
takes them out again and leaves measured values alone.

#### Gas statistic from the diary

With **Import daily gas consumption into long-term statistics** switched on,
[our gas statistic](#daily-gas-in-the-long-term-statistics-opt-in) comes from
the diary as soon as there is one (after the first tariff or entered month). It
then also has today's gas, the older days and months from the diary, and the
months you entered. Heating and hot water then match their costs on every day,
so it is the better source for the Energy dashboard; **replace** the core
integration's gas sensor with it, do not add it. It has one bar per day, the
core's sensor one per hour. `…_gas_total` is heating + hot water; where one of
them is only estimated, the total the device measured counts instead.

Good to know:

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

### Settings page (since v1.7)

The gear of ViCare Extras (*Settings → Devices & services → ViCare Extras*)
opens a page for administrators with everything about the gas and electricity
costs in one place. It stores exactly what the dialogs and actions store, with the same
checks, and only what you changed.

![The tariffs and bills on the settings page](docs/settings-gas.png)

- **Overview:** the costs of yesterday, last month, this year and last year,
  and what is missing: days inside a tariff without a gas value, a bill that no
  longer gives a factor, no tariff at all. Electricity costs are shown once
  there is an electricity tariff. Only a device without gas is asked for one:
  the auxiliary power of a gas boiler needs none.
- **Gas:** the tariffs with their prices (in cents where the currency has them)
  and their costs so far. A **bill** is entered once and goes into every tariff
  of its time; the page shows the factor while you type, and before saving which
  tariffs get it. If a tariff that runs on already has an older bill of its own,
  it keeps it: a new tariff with the same prices begins on the first day of the
  new bill instead, so the years before do not change. The page says so before
  saving; delete that new tariff to undo it.
- **Electricity** (since v1.9, for devices that report their electricity): the
  [electricity tariffs](#electricity-tariffs-and-costs-since-v19), a date and a
  price each, as in their dialog.
- **Old months:** paste month, heating and hot water from a spreadsheet (tab,
  semicolon or spaces; decimal comma or point; 2021-08, 08/2021 or 08.2021; a
  first line with headers is understood). It is checked like
  [`import_gas_months`](#vicare_extrasimport_gas_months) before anything is
  saved. Below are all known months by year with where they come from; entered
  ones can be changed and taken out.
- **More:** the options of the integration.

![Old months on the settings page](docs/settings-months.png)

If somebody else changed something in the meantime, nothing is saved and the
page says so; your changes stay. Changes you did not save are kept when you
leave the page. After an update the page says when it is not the same version as
ViCare Extras: reload it then.

To have the gear open the options dialog again, choose *⋮ → Reconfigure* and
switch off *Settings page*. The page stays at `/vicare-extras-settings`.

### Electricity tariffs and costs (since v1.9)

What the electricity cost that the device itself used. Under *Settings →
Devices & services → ViCare Extras* choose **Add electricity tariff**: the
first day and the price per kWh including tax. As with the
[gas tariffs](#gas-tariffs-and-costs-since-v16), a tariff applies from its first
day until the next one begins, and changing one works the costs since its day
out again. There is no standing charge, no bill and no entering of old months.
The price can also come [from a sensor](#price-from-a-sensor-since-v110), and
the quantities from a [meter of the heat pump](#meter-of-the-heat-pump-since-v110).

It is made for heat pumps. Newer ones report their electricity (for example
Vitocal 151-A, 250-A, 252-A, 262-A), older ones do not: they need a
[meter of the heat pump](#meter-of-the-heat-pump-since-v110) first, and
without one there is nothing to work out. Some report heating, hot water and a total that never add
up, like the Vitocal 222-S in PyViCare's test data: all their days stay
estimated. A gas boiler reports the electricity of its pump and fan as a
total only. With a tariff it gets electricity costs of its own, apart from the
gas costs; `heating_cost` and `hot_water_cost` are empty there, as the boiler
does not split it.

**Sensors:** *Electricity cost previous day / previous month / previous year /
this month / this year*, with `energy_kwh`, `heating_cost`, `hot_water_cost`,
`estimated_days`, `missing_days` and a dated `history`.

**Statistics** with one value per day, today included:
`vicare_extras:<device>_electricity_cost_heating`, `_dhw` and `_total`. Use
them in a *Statistics graph* card, with *Change* and the period. Deleting the
last electricity tariff deletes them, with their whole history.

**Energy dashboard:**

- **The heat pump is behind the meter of the house** (the usual case): its
  cost is already part of the grid consumption, so do not add it there again.
  Under *Individual devices* add only its kWh: the core integration's *Power
  consumption today* **or** [our daily
  electricity](#daily-electricity-in-the-long-term-statistics-opt-in), not
  both. Home Assistant shows no cost for individual devices.
- **It has a contract of its own, and its meter is not in Home Assistant:** add
  its total kWh as another grid consumption, with *Use an entity tracking the
  total costs* and `…_electricity_cost_total`. Take the total, not heating and
  hot water: the cost total has cooling in it as well. The core integration's
  *Power consumption today* is today's; [our daily
  electricity](#daily-electricity-in-the-long-term-statistics-opt-in) has closed
  days only, so it is a day behind.

**What counts.** The total is heating + hot water. Viessmann's own total
counts if the device cools (cooling is only in there) or does not tell heating
and hot water apart.

**What is only estimated.** Viessmann's electricity lists stop for days now and
then, see [above](#electricity-history-and-heat-pump-cop-since-v14), and some
heat pumps report values that contradict each other. `estimated_days` counts
every day that Viessmann's own list does not confirm:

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

Good to know:

- **One price per day.** With day and night rates enter an average; the cost is
  then a good guess. For a dynamic tariff see
  [Price from a sensor](#price-from-a-sensor-since-v110).
- **Solar power and batteries:** the device does not know where its electricity
  comes from. The cost is what it would have been from the grid.
- **No standing charge:** it belongs to the meter, not to the device.
- **Devices with gas and electricity** get both costs next to each other, no
  common sum.
- Viessmann's values are not a meter. Whether the heating rod of a heat pump is
  in them is not documented.
- The [daily electricity statistic](#daily-electricity-in-the-long-term-statistics-opt-in)
  stays as it is, with or without a tariff.
- **Going back** to a version before 1.9 and deleting ViCare Extras there
  leaves the file `.storage/vicare_extras.<entry>.electricity_diary` behind:
  that version does not know it. Delete it by hand.

#### Price from a sensor (since v1.10)

For a dynamic tariff with a price for every hour or quarter of an hour, an
electricity tariff can take its price from a sensor of Home Assistant: choose
it under **Price sensor** in the tariff, in the dialog or on the
[settings page](#settings-page-since-v17). Like every tariff it applies from its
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
this. With a [meter of the heat pump](#meter-of-the-heat-pump-since-v110) the
costs follow the price of every five minutes instead.

The average of each day is stored in
`.storage/vicare_extras.<entry>.electricity_meter`, because the recorder keeps
the states of a sensor for some days only (10 by default). When a tariff with
a sensor is entered for days in the past, the days the recorder still has get
their price from the sensor, older ones the replacement price. The file
only exists with such a tariff.

Going back to v1.9 works: it uses the replacement price as the fixed price of
the tariff, and leaves the file alone. Deleting ViCare Extras there leaves the
file behind; delete it by hand.

#### Meter of the heat pump (since v1.10)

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
are therefore in heating. The costs need an electricity tariff, as before.

A heat pump that reports no electricity of its own can have a meter too: add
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

When the meter of a device is changed to another sensor, the days counted so
far stay as they are stored. If their tariff gets another price sensor later,
they are priced again from the sensor that counted them, as far as the
recorder still has it. When a meter is removed, its days are forgotten, and
the costs of those days are Viessmann's again.

The daily statistics of a device with a meter, quantities and costs, are named `(daily, meter)`
instead of `(daily, Viessmann)`; their IDs stay the same.

With a [price from a sensor](#price-from-a-sensor-since-v110), each five
minutes of the meter cost what the sensor showed in their middle. Such a day
is no estimate any more, unless the sensor had no value for more than two
hours: then the replacement price counts for that time.

While a meter has no values for more than three hours, a repair says so. What
each day came to is stored in the same file as the prices of a sensor,
`.storage/vicare_extras.<entry>.electricity_meter`.

Limits:

- A heat pump that does not report its electricity to Viessmann gets costs only
  with a meter, and only from the first day of the meter on.
- A [price from a sensor](#price-from-a-sensor-since-v110) is worked out again
  only as far back as the recorder keeps the states of the sensor (10 days by
  default). When a tariff gets another sensor later, older metered days are
  priced at the average of the day, or at the replacement price.
- A heating rod without a meter is not counted.
- v1.9 does not know the meter: going back there leaves it in place unused, and
  the costs use Viessmann's values again.

## Actions

All actions have the optional field `device_id`: the ViCare device to use.
It is required when several devices support the action; with one device
leave it out. Dates are `YYYY-MM-DD`, days are `mon`, `tue`, `wed`, `thu`,
`fri`, `sat` and `sun`.

Rooms, and from Home Assistant 2027.1 on heating circuits, are devices of their
own. Such a device stands for the ViCare device it belongs to. If you choose a
heating circuit, `heating` in the schedule actions means that circuit, and a
schedule or feature of another circuit is refused. The schedule actions do not
take a room.

### `vicare_extras.set_holiday`

Schedules the holiday program for a date range. From Home Assistant 2027.1 on
the core has `vicare.schedule_holiday` for this, see
[Values that moved into the core integration](#values-that-moved-into-the-core-integration).

| Field | Required | Description |
|---|---|---|
| `program` | yes | `holiday` (away) or `holiday_at_home` |
| `start` | yes | first day |
| `end` | yes | last day, not before `start` |

### `vicare_extras.change_holiday_end`

Moves the end of a holiday program. While the program runs, its end date is
changed. A program that has not started yet is scheduled again with its
start and the new end.

| Field | Required | Description |
|---|---|---|
| `program` | yes | `holiday` or `holiday_at_home` |
| `end` | yes | new last day, not before the start |

### `vicare_extras.cancel_holiday`

Ends a running holiday program or cancels a scheduled one. From Home Assistant
2027.1 on the core has `vicare.cancel_holiday` for this.

| Field | Required | Description |
|---|---|---|
| `program` | yes | `holiday` or `holiday_at_home` |

### `vicare_extras.execute_command`

Sends one command of any feature. Admin only, and it has to be allowed in
the options (see [Write](#write-since-v02)). The parameters are checked
against the API's own definition of the command first. The diagnostics list
every feature with its commands and parameters.

| Field | Required | Description |
|---|---|---|
| `feature` | yes | feature name, e.g. `heating.dhw.temperature.hygiene` |
| `command` | yes | command name, e.g. `setTemperature` |
| `params` | no | parameters as an object, e.g. `{"targetTemperature": 65}`; default `{}` |

### `vicare_extras.import_gas_months`

Enters the gas of old months, see [Entering old months](#entering-old-months).
Admin only.

| Field | Required | Description |
|---|---|---|
| `months` | yes | list with `month` (`2021-08`) and `heating`, `hot_water` or both, in the unit of the device (m³ or kWh). Only closed months. A month entered again replaces the old value |
| `dry_run` | no | only check, store nothing; default `true` |

```yaml
action: vicare_extras.import_gas_months
data:
  dry_run: true
  months:
    - {month: "2021-08", heating: 10.0, hot_water: 12.5}
    - {month: "2021-09", heating: 45.0, hot_water: 13.0}
```

The answer has

- `differences`: the months that are off by more than 5 % and more than 0.1 m³
  (1 kWh) per day, from Viessmann's month (`viessmann`) or from the measured
  days (`measured`). `difference` is the entered value minus the known one.
- `years`: for each closed year the total with the entered months, how many
  days are still missing, and Viessmann's year value if the device has it.
- `months`: every month with its `use`: `whole_month` (nothing else is known),
  `missing_days` (fills what was not measured) or `not_needed`.
- `writes_gas_statistic`: `false` if the gas import is switched off in the
  options; the months then only count for the costs.

### `vicare_extras.remove_imported_gas_months`

Takes entered months out again. Admin only. The answer lists them in the form
`import_gas_months` takes.

| Field | Required | Description |
|---|---|---|
| `first_month` | no | first month, e.g. `2021-08`; empty: from the oldest one |
| `last_month` | no | last month; empty: to the newest one |

### Schedule actions

Every schedule action has the required field `schedule`:

| `schedule` | Schedule |
|---|---|
| `heating` | the heating circuit whose device is chosen, otherwise the lowest one with an enabled schedule |
| `heating_circuit_N` | heating circuit N, e.g. `heating_circuit_1` |
| `dhw` | hot water |
| `circulation` | hot water circulation pump |

The limits (slots per day, time steps, allowed modes, overlaps) come from the
device; `get_schedule` shows them.

#### `vicare_extras.set_schedule_day`

Replaces the time slots of one or more days.

| Field | Required | Description |
|---|---|---|
| `schedule` | yes | see above |
| `days` | yes | list of days |
| `entries` | yes | list of slots, each with `start` and `end` (`HH:MM`; `end` may be `24:00`, `start` may not) and an optional `mode`. Without a mode the schedule's only mode or `normal` is used; a schedule with several modes and no `normal` needs one. |

#### `vicare_extras.copy_schedule_day`

Copies the slots of one day to other days.

| Field | Required | Description |
|---|---|---|
| `schedule` | yes | see above |
| `source_day` | yes | the day to copy |
| `target_days` | yes | list of days to overwrite |

#### `vicare_extras.reset_schedule_day`

Resets one day to the device's default.

| Field | Required | Description |
|---|---|---|
| `schedule` | yes | see above |
| `day` | yes | the day |

#### `vicare_extras.reset_schedule`

Resets the whole week to the device's default. Save it with `get_schedule`
first.

| Field | Required | Description |
|---|---|---|
| `schedule` | yes | see above |

#### `vicare_extras.get_schedule`

Returns the schedule as the action's response.

| Field | Required | Description |
|---|---|---|
| `schedule` | yes | see above |

The response:

| Key | Content |
|---|---|
| `feature` | the API feature, e.g. `heating.dhw.schedule` |
| `active` | whether the schedule is active |
| `entries` | the slots per day, each with `start`, `end`, `mode` and `position` |
| `summary` | each day as text, e.g. `05:30–06:30, 17:00–22:00 (comfort)`, `–` without slots |
| `modes` | the allowed modes |
| `default_mode` | the mode outside the slots |
| `max_entries_per_day` | the most slots a day may have |
| `resolution_minutes` | times must be in steps of this many minutes |

## Examples

The entity IDs depend on your device's name; replace them with yours.

### Notification on a malfunction or low pressure

```yaml
automation:
  - alias: "Heating needs attention"
    triggers:
      - trigger: state
        entity_id:
          - binary_sensor.vitodens_200_malfunction
          - binary_sensor.vitodens_200_system_pressure_outside_normal_range
        to: "on"
        for: "00:10:00"
    actions:
      - action: notify.notify
        data:
          title: "Heating"
          message: "{{ trigger.to_state.name }}: please check the boiler."
```

### Holiday program from an all-day calendar event

Schedules the program the day before an all-day event with "holiday" in its
title starts. The calendar's end is exclusive, so the last day is one day
earlier.

```yaml
automation:
  - alias: "Holiday program from the calendar"
    triggers:
      - trigger: calendar
        event: start
        offset: "-12:00:00"
        entity_id: calendar.family
    conditions:
      - condition: template
        value_template: "{{ 'holiday' in trigger.calendar_event.summary | lower }}"
    actions:
      - action: vicare_extras.set_holiday
        data:
          program: holiday
          start: "{{ trigger.calendar_event.start[:10] }}"
          end: >-
            {{ (strptime(trigger.calendar_event.end[:10], '%Y-%m-%d')
                - timedelta(days=1)).strftime('%Y-%m-%d') }}
```

### Weekend hot water plan, with the old one saved

```yaml
script:
  hot_water_weekend:
    alias: "Hot water: weekend plan"
    sequence:
      - action: vicare_extras.get_schedule
        data:
          schedule: dhw
        response_variable: saved
      - action: persistent_notification.create
        data:
          title: "Hot water schedule before the change"
          message: "{{ saved.summary.items() | map('join', ': ') | join(', ') }}"
      - action: vicare_extras.set_schedule_day
        data:
          schedule: dhw
          days: [sat, sun]
          entries:
            - start: "07:00"
              end: "10:00"
            - start: "18:00"
              end: "21:00"
```

## Values that moved into the core integration

Some values started here and were later added to the core ViCare integration.
At startup ViCare Extras checks, per device, whether the loaded `vicare`
integration (the built-in one or a custom copy) defines the value **and** has
actually created the entity for that device and it is enabled (entity
registry). Only then the
Extras entity is not created, its feature is not offered as a generic
diagnostic either, and an old Extras entity of it is removed from the entity
registry. With an older Home Assistant, or a device the core does not create
the value for, everything stays as before.

| Extras entity | Core entity | Core pull request | In Home Assistant |
|---|---|---|---|
| Internal boiler pump (`boiler_pump_internal`) | Internal pump (binary sensor) | [#193054](https://github.com/home-assistant/core/pull/193054) | 2026.12 |
| Boiler pump target output (`boiler_pump_internal_target`) | Internal pump target modulation | [#193054](https://github.com/home-assistant/core/pull/193054) | 2026.12 |
| generic `heating.boiler.pumps.internal.current` | Internal pump modulation | [#193054](https://github.com/home-assistant/core/pull/193054) | 2026.12 |
| Holiday (`holiday`) | Holiday (binary sensor), with Holiday start and end sensors | [#189621](https://github.com/home-assistant/core/pull/189621) | 2026.12 |
| Holiday at home (`holiday_at_home`) | Holiday at home (binary sensor), with its start and end sensors | [#189621](https://github.com/home-assistant/core/pull/189621) | 2026.12 |
| Heat produced heating today (`heat_production_heating_currentDay`) | Heating heat production today | [#192458](https://github.com/home-assistant/core/pull/192458) | 2026.12 |
| Heat produced hot water today (`heat_production_dhw_currentDay`) | DHW heat production today | [#192458](https://github.com/home-assistant/core/pull/192458) | 2026.12 |
| generic `heating.heat.production.current` | Heat production | [#192458](https://github.com/home-assistant/core/pull/192458) | 2026.12 |
| Hydraulic separator temperature (`hydraulic_separator_temperature`) | Hydraulic separator temperature (on gas boilers from PyViCare 2.66.0 on) | [#192703](https://github.com/home-assistant/core/pull/192703) | 2026.12 |
| generic `heating.heatingRod.runtime` | Heating rod runtime level 1 and 2 | [#191289](https://github.com/home-assistant/core/pull/191289) | 2026.12 |
| generic `fht.valve.state` (floor heating) | Valve (binary sensor) | [#154271](https://github.com/home-assistant/core/pull/154271) | 2025.11 |
| generic `water.softener.salt.level.days` | Salt supply | [#191742](https://github.com/home-assistant/core/pull/191742) | 2026.12 |
| generic `water.consumption.flow.current` | Water flow | [#191742](https://github.com/home-assistant/core/pull/191742) | 2026.12 |
| generic `water.consumption.summary`, `currentDay` and `total` | Water consumption today, Water consumption | [#191742](https://github.com/home-assistant/core/pull/191742) | 2026.12 |
| generic `rooms.N.sensors.humidity`, `value` | Humidity, per room | [#189617](https://github.com/home-assistant/core/pull/189617) | 2026.12 |
| generic `rooms.N.sensors.openWindow` | Window (binary sensor), per room | [#189839](https://github.com/home-assistant/core/pull/189839) | 2026.12 |
| generic `rooms.N.condensationRisk` | Condensation risk (binary sensor), per room | [#189839](https://github.com/home-assistant/core/pull/189839) | 2026.12 |
| Legionella protection running (`dhw_hygiene_active`) | DHW legionella protection | [#194939](https://github.com/home-assistant/core/pull/194939) | 2027.1 (merged, not in 2026.12.x) |
| Boiler target temperature (`boiler_target_temperature`) | Boiler target temperature | [#194940](https://github.com/home-assistant/core/pull/194940) | 2027.1 (merged, not in 2026.12.x) |
| Malfunction (`malfunction`) | Malfunction lock | [#194930](https://github.com/home-assistant/core/pull/194930) | not merged yet |
| External lock device (`device_external_lock`) | External lock | [#194930](https://github.com/home-assistant/core/pull/194930) | not merged yet |
| Target supply temperature circuit N (`circuit_N_target_supply_temperature`) | Target supply temperature, per heating circuit | [#192754](https://github.com/home-assistant/core/pull/192754) | 2027.1 (merged, not in 2026.12.x) |
| Burner stops by reason, total (`burner_stops_<reason>_allstops`) | One burner stop sensor per reason, such as Normal burner stops | [#195089](https://github.com/home-assistant/core/pull/195089) | 2027.1 (merged, not in 2026.12.x) |
| generic `heating.power.consumption.current` | Power consumption | [#195299](https://github.com/home-assistant/core/pull/195299) | 2027.1 (merged, not in 2026.12.x) |
| generic `photovoltaic.string.N.power` and `photovoltaic.string.N.voltage` | PV string N power, PV string N voltage | [#196136](https://github.com/home-assistant/core/pull/196136) | 2027.1 (merged, not in 2026.12.x) |
| Hold schedule program circuit N, switch (`circuit_N_hold_schedule_program`) | Extended heating (switch), per heating circuit | [#197124](https://github.com/home-assistant/core/pull/197124) | not merged yet |
| generic `heating.device.fuel.current`, `heating.configuration.fuel.capacity` and `heating.device.fuel.minimal` (pellet boilers) | Fuel level, Fuel capacity, Fuel minimum | [#196348](https://github.com/home-assistant/core/pull/196348) | not merged yet |
| Legionella protection, switch (`dhw_hygiene_enabled`) | DHW legionella protection (switch) | [#195475](https://github.com/home-assistant/core/pull/195475) | not merged yet |
| Legionella protection temperature (`dhw_hygiene_temperature`) | DHW legionella protection temperature | [#195475](https://github.com/home-assistant/core/pull/195475) | not merged yet |

A row whose pull request is not merged yet changes nothing until a Home
Assistant release has the core entity. The same goes for a merged row whose
release is still to come. Checked against Home Assistant 2026.12.2.
Each heating circuit, room and photovoltaic string is checked on its own: a
circuit the core has no entity for keeps its Extras entity.

A core entity that is disabled does not count. The core creates its burner stop
sensors disabled, so the Extras counters stay until you enable the core ones;
after the next start of Home Assistant, Extras leaves out each counter whose
core sensor is enabled. The voltage of a photovoltaic string works the same way.

Some values stay in Extras next to a core entity, because the core shows less:

- **Service messages:** core [#194930](https://github.com/home-assistant/core/pull/194930)
  adds a "Service message" binary sensor that only says whether there is one.
  The Extras sensor keeps the count and the entries.
- **Legionella protection:** the core shows whether it runs, and with core
  [#195475](https://github.com/home-assistant/core/pull/195475) it switches it on and
  off and sets its temperature. The start time and weekday, and *Start
  legionella protection now*, stay writable entities of Extras.
- **Heat production:** the core shows today's value. The last 7 days, the
  month and the year stay in Extras.
- **Burner stops:** the core counts the total of each reason in heating. The
  last stops, the burner runtime and the stops during hot water heating stay
  in Extras.
- **Water softener:** the core has today's water and the total. The last 7
  days (`water.consumption.summary`, `lastSevenDays`) stay in Extras.
- **Extended heating:** the core gets the switch. The Extras binary sensor that
  shows whether the program runs stays.

Some actions exist in the core as well. Those of Extras stay and work as before;
use whichever you like:

| Extras action | Core action | Core pull request | In Home Assistant |
|---|---|---|---|
| `vicare_extras.set_holiday` | `vicare.schedule_holiday` | [#189772](https://github.com/home-assistant/core/pull/189772) | 2027.1 (merged, not in 2026.12.x) |
| `vicare_extras.cancel_holiday` | `vicare.cancel_holiday` | [#189772](https://github.com/home-assistant/core/pull/189772) | 2027.1 (merged, not in 2026.12.x) |
| `vicare_extras.change_holiday_end` | none | | |
| `vicare_extras.get_schedule`, `set_schedule_day` with `schedule: circulation` | `vicare.get_circulation_schedule`, `vicare.set_circulation_schedule` | [#185711](https://github.com/home-assistant/core/pull/185711) | 2026.11 |
| the same with `schedule: dhw` | `vicare.get_hot_water_schedule`, `vicare.set_hot_water_schedule` | [#197252](https://github.com/home-assistant/core/pull/197252) | 2027.1 (merged, not in 2026.12.x) |
| `vicare_extras.copy_schedule_day`, `reset_schedule`, `reset_schedule_day` | none | | |

The core holiday actions take a climate entity as their target, the schedule
actions the water heater, not a device. The holiday dates are called
`start_date` and `end_date`. The core sets a whole week; days you leave out keep
their slots.

### Keeping the entity IDs

When ViCare Extras removes an entity that the core took over, it raises a
repair: Settings -> System -> Repairs -> **ViCare Extras values moved into the
ViCare integration**. The repair lists each old Extras entity ID with the core
entity that has the value now, and the automations and scripts that use
either of them. **Hand on** gives each core entity the old Extras entity ID, so
automations, scripts and dashboards keep working without changes. Name, icon,
area and labels you gave the Extras entity go to the core entity, unless it
has its own.

Nothing is renamed without that click: the core entity ID may be one you
chose, and automations may already use it. If you ignore the repair, switch
your automations to the core entities yourself.

The history of the old entity ID goes on under the core entity. The few
values the core entity recorded under its own ID before the repair stay
there; the recorder logs that it cannot move them, because the old entity ID
already has a history. Disabled Extras entities and generic diagnostics are
not listed. A move is skipped, and stays in the repair, while the core entity
is missing or another entity uses the old entity ID.

## Reporting new data points (since v1.10)

When a device reports a data point that neither the core integration nor
ViCare Extras knows, the repair **new data points found** appears under
Settings -> System -> Repairs. It shows a report and a link that opens a
filled-in issue on GitHub, in the browser or in the GitHub app; you read it
there and submit it yourself. ViCare Extras sends nothing and makes no API call
for it. If the text is missing there, copy the report from the repair. A very
long report is cut in the link, and its last line says so.

- **In the report:** the names and types of the data points (for example
  `heating.circuits.{n}.sensors.temperature.floor: value [number]`), the model
  of the device and the versions of ViCare Extras and Home Assistant. No
  values, serial numbers, installation or gateway IDs; a part of a name that
  looks like an ID is replaced by `{id}`.
- **Once per data point:** after **Done** or *Ignore* it is not brought up
  again, also when it vanishes and comes back. Only others raise the repair
  again.
- **Known** are the data points a named entity of ViCare Extras reads, and
  those that PyViCare, the library of the core integration, reads or has in its
  public test data. Not all of them have an entity of their own; you find most
  of the others among the disabled diagnostics.

## Devices, data and availability

- **Pushed updates:** ViCare Extras listens to the core coordinators and
  re-reads the cache right after each core fetch; its own 30-second cache
  read is only a fallback. Still no API call of its own.
- **Stale data is unavailable:** when the core's last fetch is older than
  3× its update interval (at least 5 minutes) or the core fetch failed, the
  entities go unavailable instead of showing old values. *API data from*
  stays available and shows the time of the last fetch.
- **Several ViCare accounts:** devices of all loaded ViCare config entries
  are used.
- **New devices and features** get their entities without a restart. At
  startup, entities that are no longer provided (option changed, value moved
  to the core, feature gone) are removed from the entity registry - only for
  devices whose data is present at that moment. A device the core no longer
  reports can be deleted from the device page.

## Languages

Entity names, options, actions and error messages are translated (English,
German, Dutch) and follow the language set in Home Assistant. Attribute names
are English (`note`, `entries`, `entries_total`, ...); long lists in
attributes are cut to 20 entries so the recorder keeps them. Entity IDs of new installations are generated from the
English names, so YAML examples work for everyone. Existing entities keep their
entity IDs. Generic diagnostic entities keep their technical feature names.
Translations for more languages are welcome: `custom_components/vicare_extras/translations/`.

## Installation

ViCare Extras is not in the catalog of the Marketplace and will not get there
while it reads the core integration's internals
([hacs/default#14913](https://github.com/hacs/default/pull/14913)). Add it as a
custom repository instead:

[![Open in Home Assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=skornehl&repository=ha-vicare-extras&category=integration)

1. Add the repository and install **ViCare Extras**:
   - **Home Assistant 2026.11 and later (Marketplace):** Settings ->
     Marketplace -> Add from link, enter `skornehl/ha-vicare-extras`, select
     Add, then open the repository and select Install. Repositories added from
     a link need a GitHub connection, also for finding updates.
   - **Before 2026.11 (HACS):** HACS -> three dots -> Custom repositories ->
     `https://github.com/skornehl/ha-vicare-extras`, type Integration, install
2. Restart Home Assistant if it asks for it (always with HACS)
3. Settings -> Devices & services -> Add integration -> **ViCare Extras**
4. Optionally enter the calorific value of your gas (*Brennwert*, kWh/m³,
   from your gas bill) to get gas energy in kWh. You can add it later in the
   options; read [Gas energy](#gas-energy-since-v04) before changing it.

Requires the core ViCare integration to be set up.

### Options

Settings -> Devices & services -> ViCare Extras -> Configure:

| Option | Default | What it does |
|---|---|---|
| Calorific value | empty | gas energy sensors in kWh, see [Gas energy](#gas-energy-since-v04) |
| Allow raw API commands | off (on for installations from before 1.0.0) | allows `execute_command`, see [Write](#write-since-v02) |
| Import daily electricity into long-term statistics | off | see [Daily electricity in the long-term statistics](#daily-electricity-in-the-long-term-statistics-opt-in) |
| Import daily gas consumption into long-term statistics | off | see [Daily gas in the long-term statistics](#daily-gas-in-the-long-term-statistics-opt-in) |

Prices are not an option but entries of their own, see
[Gas tariffs and costs](#gas-tariffs-and-costs-since-v16) and
[Electricity tariffs and costs](#electricity-tariffs-and-costs-since-v19). The
gear opens the [settings page](#settings-page-since-v17) with these options
under *More*; *⋮ → Reconfigure* gives the gear back to the options dialog.

## Removal

1. Settings -> Devices & services -> ViCare Extras -> three dots -> Delete.
   This removes its entities from the ViCare devices; the core integration
   and its devices stay.
2. Uninstall it in the Marketplace (or in HACS) and restart Home Assistant.

## Troubleshooting

- **Entities unavailable:** check *API data from* on the device. If it is
  old, the core ViCare integration is not fetching (rate limit, login,
  polling disabled); ViCare Extras only shows what the core fetched.
- **"ViCare Extras cannot read the ViCare integration" repair:** a Home
  Assistant update changed the core internals; update ViCare Extras.
- **"Old ViCare copy detected" repair, or only a gateway (for example a
  Heatbox2) without values:** an old ViCare integration copied into
  `custom_components/vicare` (Home Assistant 2024.6 or older) gives its
  devices no serial, so a gateway and its boiler look like one device, and
  ViCare Extras shows the one with the most data. Make a backup, remove the
  folder `custom_components/vicare` and restart Home Assistant; the built-in
  ViCare integration takes over the existing entry. Old Extras entities that
  stay unavailable afterwards can be deleted.
- **An action says several devices support it:** pass `device_id`.
- **`execute_command` is switched off:** allow raw API commands in the options.
- **Costs are missing or look wrong:** `missing_days` and `estimated_days` of
  the sensor tell how much is known. The diagnostics show under `gas_costs` and
  `electricity_costs` which source the days come from.
- **"The meter of the heat pump has no values" repair:** the meter or the
  meter of the heating rod has no five-minute statistics, or none for more than
  three hours. Check that the sensor exists, has a state class and is not
  excluded from the recorder. Until it is back, the costs use Viessmann's
  values as an estimate. See
  [Meter of the heat pump](#meter-of-the-heat-pump-since-v110).
- **"The price sensor ... does not exist" in the log:** the sensor of an
  electricity tariff was renamed or removed. Choose the new one in the tariff;
  until then its replacement price counts.
- **"The stored electricity prices and meter values cannot be read" in the
  log:** usually after going back to an older version. The file
  `.storage/vicare_extras.<entry>.electricity_meter` is left as it is, and the
  costs use Viessmann's values and the replacement price.
- **"The gas diary cannot be read" in the log** (or the electricity diary): usually after going back to
  an older release. The file is left as it is and no cost is changed; update
  ViCare Extras again.
- **Diagnostics:** Settings -> Devices & services -> ViCare Extras -> three
  dots -> Download diagnostics. Contains the feature payload with serials,
  installation/gateway IDs, URLs, network data and coordinates removed -
  please attach it to issues. Your prices are not in it; Viessmann's gas
  and electricity lists are part of the payload.
- **Debug logging:**

  ```yaml
  logger:
    logs:
      custom_components.vicare_extras: debug
  ```

## Caveat

The integration reads internals of the core integration
(`entry.runtime_data.devices`, PyViCare's `service._cache`). If a Home
Assistant update changes them, ViCare Extras raises a repair issue and goes
unavailable; the core integration keeps working.
This is also why it is not in the catalog of the Marketplace. The values that fit
the core integration move there step by step instead (see
[Values that moved into the core integration](#values-that-moved-into-the-core-integration)).

## Support

If this saves you time, you can [buy me a coffee](https://buymeacoffee.com/skornehl).
