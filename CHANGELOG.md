# Changelog

All notable changes to ViCare Extras. The format is based on
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/). The dates are those of
the [GitHub releases](https://github.com/skornehl/ha-vicare-extras/releases)
(1.4.4 has only a tag); betas are part of the version they led to.

"The core" is the ViCare integration of Home Assistant. Which value the core has
from which Home Assistant version on is listed under
[Values that moved into the core integration](docs/core-overlap.md).

## [Unreleased]

### Added

- *Solar yield total* of a solar thermal system
  (`heating.solar.power.cumulativeProduced`). It was a disabled generic
  diagnostic before; that one is removed, so use the new sensor if you had
  enabled it. ([#132])

## [1.14.0] - 2026-12-30

### Added

- *Connection* of each device (`gateway.devices`): whether the gateway reports it
  as online, for example a wireless room control with empty batteries. ([#124])
- An example automation and a
  [blueprint](docs/actions.md#notification-when-a-device-is-offline) that send a
  message when a device is offline and when it is connected again. ([#126])

### Fixed

- A value that is no finite number (`NaN`, `Infinity`) or of another type than
  expected, such as text for a temperature, is shown as unknown. On older
  versions of Home Assistant it also kept other entities from updating. As
  consumption of a day it is left out: it made the gas or electricity diary
  unreadable, and with it all costs. A diary that was saved with such a day can
  be read again. ([#127])

## [1.13.0] - 2026-12-29

### Added

- **Costs per heating season:** choose the month your heating season starts with,
  and each device with a tariff gets the sensors *cost this heating season* and
  *cost previous heating season* for gas and electricity, with the same
  attributes as the other cost sensors. ([#119])
- *Defrosting thermal energy* of a heat pump
  (`heating.outdoor.defrosting.thermalEnergy`). It was a disabled generic
  diagnostic before; that one is removed, so use the new sensor if you had
  enabled it. ([#121])

## [1.12.0] - 2026-12-28

### Added

- Issue forms for bug reports and feature requests, a
  [security policy](SECURITY.md) with private reporting on GitHub, and a
  [contributing guide](CONTRIBUTING.md). ([#112])

### Changed

- The report about new data points has their current values, so it can be told
  what they are. Values that may be personal are masked; which ones is listed in
  [Reporting new data points](docs/reporting-new-data-points.md#masked-values).
  ([#113])
- The README is short now; the details are in [docs/](docs/README.md), and the
  links in the repairs lead there. ([#110])

### Fixed

- A data point whose unit is not text, or a feature that is malformed otherwise,
  no longer stops the setup of ViCare Extras. ([#115])

## [1.11.0] - 2026-12-28

### Added

- *COP photovoltaic* (`heating.cop.photovoltaic`, replaces the deprecated
  `heating.cop.green`), *SEER cooling* (`heating.seer.cooling`) and, per circuit,
  the activation and deactivation threshold of the cooling hysteresis
  (`heating.circuits.N.cooling.hysteresis`, diagnostic). They were disabled
  generic diagnostics before; those are removed, so use the new sensor if you had
  enabled one. ([#105])

## [1.10.0] - 2026-12-27

### Added

- **Price from a sensor:** an electricity tariff can take its price from a sensor
  of Home Assistant, for a tariff with a price for every hour or quarter of an
  hour. The price of the tariff stays as the replacement price while the sensor
  has no value. Units: the currency per kWh or MWh, or cents per kWh. ([#75], [#81])
- **Meter of the heat pump:** an energy or power sensor of the heat pump, and one
  of the heating rod if it has its own, takes the place of Viessmann's daily
  values from the next day on. Heating and hot water are told apart by what the
  heat pump was doing. It also works for a heat pump that reports no electricity
  to Viessmann. Gaps of up to ten minutes in the hot water state are bridged if
  the state is the same before and after. ([#76], [#82], [#87], [#88], [#97])
- With both, each five minutes of the meter cost what the price sensor showed
  then. ([#77])
- The settings page has the price sensor of a tariff and shows the meters. ([#78])
- **Report new data points:** a repair shows a short report and a link to a
  filled-in GitHub issue when a device reports data points that neither the core
  nor ViCare Extras knows. Nothing is sent automatically. ([#93], [#99])

Going back to 1.9.1 works: it uses the replacement price as the fixed price of
the tariff and Viessmann's values instead of the meter. It leaves the files
`.storage/vicare_extras.<entry>.electricity_meter` and
`.storage/vicare_extras.<entry>.datapoints` behind.

## [1.9.1] - 2026-12-27

### Added

- *Room temperature sensor status circuit N* (diagnostic): whether the room
  temperature sensor of the circuit is connected, as Viessmann reports it. ([#94])

## [1.9.0] - 2026-12-18

### Added

- **Electricity tariffs and costs:** a first day and a price per kWh, like a gas
  tariff. Each device gets electricity costs per day, month and year, with
  sensors and statistics. Days that Viessmann's own lists do not confirm are
  counted as estimated. ([#70])
- An electricity tab on the settings page, and the electricity costs in its
  overview. ([#71])

### Fixed

- The help for a gas price on the settings page said to enter euros, while the
  field takes cents. ([#71])

Going back to a version before 1.9 and deleting ViCare Extras there leaves the
file `.storage/vicare_extras.<entry>.electricity_diary` behind.

## [1.8.0] - 2026-12-17

### Added

- The actions take the device of a heating circuit, which Home Assistant has from
  2027.1 on. `heating` in the schedule actions then means that circuit, and a
  schedule of another circuit is refused. ([#66])

### Changed

- Diagnostics that the core has as well are no longer shown twice: water
  softener, rooms, the valve of a floor heating and, from Home Assistant 2027.1
  on, photovoltaic strings. ([#66])

## [1.7.0] - 2026-12-16

### Added

- **Settings page** for administrators, opened by the gear of ViCare Extras: an
  overview of the costs, the gas tariffs and bills, the old months and the
  options. The options dialog is still there: switch off *Settings page* under
  *⋮ → Reconfigure*. ([#61], [#62], [#63])

### Changed

- Inside, costs no longer depend on gas only. Nothing changes for gas. ([#60])

## [1.6.0] - 2026-12-16

### Added

- **Gas tariffs and costs:** a tariff has the date it starts, the price per kWh,
  the standing charge and the calorific value. Each device gets cost sensors for
  the previous day, month and year and for the running month and year, plus daily
  cost statistics. ([#53])
- **Old months:** the action `import_gas_months` enters the gas of months from
  before ViCare Extras, `remove_imported_gas_months` takes them out again.
  ([#55], [#59])
- **Factor from the gas bill:** a tariff can take the kWh and the period of a bill
  instead of the calorific value. ([#56], [#59])

### Changed

- With a tariff or an entered month, the daily gas statistic comes from the diary
  of ViCare Extras and also has the older and entered months. ([#55])

## [1.5.0] - 2026-12-16

### Added

- **Gas history:** gas for heating, hot water and in total of the previous day,
  week, month and year, with the dated values Viessmann still keeps. ([#50])
- Option to import the daily gas into the long-term statistics, off by default.
  ([#50])

### Fixed

- The repair that hands entity IDs on to the core can be opened on Home Assistant
  2026.1 again. ([#52])

## [1.4.6] - 2026-12-11

### Fixed

- The diagnostics flag an implausible running period of the electricity lists as
  `implausible`. Closed periods, their sensors and the statistics import are
  unchanged. ([#44])

## [1.4.5] - 2026-12-10

### Fixed

- A month list that stopped after it had moved on on the 1st no longer makes the
  year `inconsistent`. Only a day list that moved on into today is trusted over
  its week. ([#42])

## [1.4.4] - 2026-12-10

### Fixed

- Week and month lists of the electricity that no longer add up are found long
  before their period changes: the days of the running week have to add up to the
  week, the months of the running year to the year. ([#40])

## [1.4.3] - 2026-12-10

### Fixed

- An old, manually installed copy of the ViCare integration (Home Assistant
  2024.6 or older) no longer hides the boiler behind its gateway. A repair points
  to the built-in ViCare integration. ([#38])

## [1.4.2] - 2026-12-09

### Changed

- Stale core data is logged at info level, once when it goes and once when it is
  back. It used to be a warning, with nothing on recovery. ([#34])
- Setup and update errors are translated. ([#34])

## [1.4.1] - 2026-12-08

### Fixed

- The electricity sensors of closed periods no longer show values from lists that
  Viessmann stopped updating. They are unknown then, and the attribute
  `array_check` says `frozen` or `inconsistent`. ([#32])
- The statistics import only writes days from lists it has seen move on at
  midnight. After updating, the first import can take until the next midnight.
  ([#32])

**1.4.0 could import wrong days** from a frozen list: old values under new dates.
If you enabled the import in 1.4.0, check those days under *Developer tools →
Statistics*. Days still in Viessmann's 7-day window are rewritten correctly once
the list moves again; fix older ones there with *Adjust sum*.

## [1.4.0] - 2026-12-08

### Added

- **Electricity history:** electricity for heating, hot water and in total of the
  previous day, week, month and year, with all closed periods Viessmann still
  keeps. ([#29])
- *COP heating* and *COP hot water* of the last month and the last year, for heat
  pumps only. ([#29])
- Option to import the daily electricity into the long-term statistics, off by
  default. It could import wrong days, see 1.4.1. ([#30])

### Changed

- The note that *Heat produced* is an estimate only appears on devices with gas
  data. ([#29])

## [1.3.0] - 2026-12-02

### Added

- *Hold schedule program circuit N* (switch): keeps the program the schedule
  started running until you switch it off. ([#25])
- *System pressure outside normal range* (problem sensor): compares the system
  pressure with the range the boiler is configured for. ([#25])
- More values from the Viessmann data point list: statistics and settings of the
  installation as diagnostics, more values of the boiler and of each heating
  circuit. ([#25], [#26])

### Changed

- The new entities replace the disabled generic diagnostics of the same features,
  which are removed. ([#25])
- No duplicate generic diagnostics for values the core shows in Home Assistant
  2026.11: heat pumps, buffers, ventilation, solar, battery storage, TRVs. ([#26])

## [1.2.0] - 2026-11-30

### Changed

- Today's heat production and the hydraulic separator are handed over to the core
  with Home Assistant 2026.12. The last 7 days, the month and the year stay.
  ([#22])
- The legionella protection switch and its temperature are handed over once the
  core has them. The start time, the weekday and the start button stay. ([#20])
- The generic diagnostics for the current heat production, the heating rod runtime
  and the current power consumption are left out once the core has them. ([#22])
- The summer eco program and *External lock heating* are disabled by default on
  new installations, because Viessmann marks both as deprecated. ([#20])

## [1.1.0] - 2026-11-28

### Added

- **A repair keeps your entity IDs** when a value moves into the core: *Hand on*
  gives the core entity the entity ID, name, icon, area and labels of the Extras
  entity. Nothing is renamed without that click. ([#18])

### Changed

- More values are handed over once a Home Assistant release has them in the core:
  holiday and holiday at home, legionella protection running, boiler target
  temperature, malfunction and external lock device, target supply temperature
  per heating circuit, burner stops by reason. ([#16], [#17])
- Only enabled core entities count: while the core entity is disabled, the Extras
  one stays. ([#17])

## [1.0.0] - 2026-11-25

First stable release, after a full code review. The unique IDs of all entities
are unchanged. ([#15])

### Added

- Diagnostics download with private data redacted.
- All error messages and options are translated (English, German, Dutch).
- Devices and features that appear later are added without a reload, stale devices
  are removed.
- Updates follow the core coordinator at once; polling stays as a fallback.

### Changed

- **Breaking:** `execute_command` is admin-only and opt-in (*Allow raw API
  commands* in the options). Installations from before 1.0.0 keep it switched on.
- **Breaking:** actions without `device_id` fail when several devices support
  them, instead of using the first one.
- **Breaking:** `schedule: heating` means the lowest heating circuit with an
  enabled schedule instead of always circuit 1.
- **Breaking:** the attribute `hinweis` is now `note`, with English text.
- **Breaking:** gas energy sensors only exist for devices that report gas in m³.
  Devices that report kWh got values about 11× too high; their sensors are
  removed.
- **Breaking:** entities become unavailable when the core has not fetched for a
  while or its fetch failed, instead of showing old values.
- **Breaking:** entities that ViCare Extras no longer provides are removed from
  the entity registry at startup.

### Fixed

- The calorific value can be cleared in the options.
- Commands are checked more strictly: unknown parameter types, patterns that
  cannot be evaluated and slots starting at 24:00 are refused.
- An Extras entity is only skipped if the core really created the matching entity
  for that device; a custom `vicare` integration counts as well.
- Devices of all loaded ViCare entries are read.
- Legionella protection is unknown instead of off when its state is missing, and a
  trigger on several weekdays is no longer rewritten to daily.
- The repair about changed core internals is raised only for real changes.

## [0.8.0] - 2026-11-24

### Changed

- Values the core already provides are skipped, and old Extras entities of them
  are removed. First case: the internal boiler pump, in the core from Home
  Assistant 2026.12 on. ([#14])

## [0.7.2] - 2026-11-19

### Fixed

- The burner runtime (`timeAllStops`, `timeLastStops`) was shown as a stop reason
  "Time limit". It is now a duration sensor in seconds. If you had enabled *Burner
  runtime (total)*, *Developer tools → Statistics* may report a changed unit;
  update it to `s`. ([#12])
- The "last" burner stop counters are named "last stops": they cover the most
  recent stops, not a time span. ([#12])

## [0.7.1] - 2026-11-18

### Changed

- Releases carry `vicare_extras.zip` and HACS installs from it. No change to the
  integration. ([#11])

## [0.7.0] - 2026-11-13

### Changed

- **Breaking:** the sensor *API data from*, one per device, replaces the attribute
  `api_data_from` of every entity. The attribute changed with every API poll, and
  Home Assistant wrote a new row for every entity each time. ([#10])

## [0.6.3] - 2026-11-10

### Changed

- Badges in the README. No change to the integration. ([#9])

## [0.6.2] - 2026-10-26

### Fixed

- The schedule sensors and `get_schedule` showed the German text "keine Zeiten"
  for a day without entries. An empty day is now "–". ([#8])

## [0.6.1] - 2026-10-26

### Fixed

- Dutch entity names follow the terminology of the core. ([#7])

## [0.6.0] - 2026-10-26

### Added

- Entity names in English, German and Dutch. Entity IDs of new installations are
  generated from the English names; existing ones are kept. ([#6])

### Changed

- The legionella protection day has language-neutral options (`daily`, `mon` …
  `sun`) with translated names. ([#6])

## [0.5.3] - 2026-10-26

### Fixed

- Old, manually installed copies of the ViCare integration that have no serial
  per device are read. ([#5])

## [0.5.2] - 2026-10-26

### Fixed

- All entities stayed empty with PyViCare 2.60 or older, which some custom ViCare
  integrations bring along. ([#4])

## [0.5.1] - 2026-10-26

### Added

- Target supply temperature per heating circuit. ([#2])
- Internal boiler pump and its set output, before only generic diagnostics. ([#2])

### Fixed

- `'HeatPump' object has no attribute 'accessor'` with custom ViCare integrations
  and an older PyViCare. ([#3])

## [0.4.0] - 2026-10-12

### Added

- Calorific value in the options, for gas energy sensors in kWh.

### Changed

- The heat production sensors are marked as an estimate of Viessmann.

## [0.3.1] - 2026-10-12

### Fixed

- hassfest validation. No change to the integration.

## [0.3.0] - 2026-10-12

### Added

- Actions to set, copy and reset days of a schedule, to reset a whole schedule and
  to read it, and a sensor with today's slots per schedule.

## [0.2.2] - 2026-10-12

### Fixed

- `change_holiday_end` also works for a holiday that has not started yet.
- Integer temperatures stay integers.

## [0.2.1] - 2026-10-12

### Fixed

- Entities no longer lag one step behind after a write.
- A clear message when the legionella day or time is changed while the function is
  disabled.

## [0.2.0] - 2026-10-12

### Added

- Legionella protection can be controlled: switch, start button, temperature, day
  and start time.
- Actions for the holiday programs, and `execute_command` for any other command.
  Every command is checked against the API's own constraints.

## [0.1.1] - 2026-10-12

### Added

- Brand icon.

## [0.1.0] - 2026-10-12

First release: read-only entities for ViCare API features the core does not show,
such as heat production, malfunction and messages, burner stop reasons, legionella
protection, holiday programs and schedules. It reads the data of the core, without
a login or API calls of its own.

[Unreleased]: https://github.com/skornehl/ha-vicare-extras/compare/v1.14.0...main
[1.14.0]: https://github.com/skornehl/ha-vicare-extras/compare/v1.13.0...v1.14.0
[1.13.0]: https://github.com/skornehl/ha-vicare-extras/compare/v1.12.0...v1.13.0
[1.12.0]: https://github.com/skornehl/ha-vicare-extras/compare/v1.11.0...v1.12.0
[1.11.0]: https://github.com/skornehl/ha-vicare-extras/compare/v1.10.0...v1.11.0
[1.10.0]: https://github.com/skornehl/ha-vicare-extras/compare/v1.9.1...v1.10.0
[1.9.1]: https://github.com/skornehl/ha-vicare-extras/compare/v1.9.0...v1.9.1
[1.9.0]: https://github.com/skornehl/ha-vicare-extras/compare/v1.8.0...v1.9.0
[1.8.0]: https://github.com/skornehl/ha-vicare-extras/compare/v1.7.0...v1.8.0
[1.7.0]: https://github.com/skornehl/ha-vicare-extras/compare/v1.6.0...v1.7.0
[1.6.0]: https://github.com/skornehl/ha-vicare-extras/compare/v1.5.0...v1.6.0
[1.5.0]: https://github.com/skornehl/ha-vicare-extras/compare/v1.4.6...v1.5.0
[1.4.6]: https://github.com/skornehl/ha-vicare-extras/compare/v1.4.5...v1.4.6
[1.4.5]: https://github.com/skornehl/ha-vicare-extras/compare/v1.4.4...v1.4.5
[1.4.4]: https://github.com/skornehl/ha-vicare-extras/compare/v1.4.3...v1.4.4
[1.4.3]: https://github.com/skornehl/ha-vicare-extras/compare/v1.4.2...v1.4.3
[1.4.2]: https://github.com/skornehl/ha-vicare-extras/compare/v1.4.1...v1.4.2
[1.4.1]: https://github.com/skornehl/ha-vicare-extras/compare/v1.4.0...v1.4.1
[1.4.0]: https://github.com/skornehl/ha-vicare-extras/compare/v1.3.0...v1.4.0
[1.3.0]: https://github.com/skornehl/ha-vicare-extras/compare/v1.2.0...v1.3.0
[1.2.0]: https://github.com/skornehl/ha-vicare-extras/compare/v1.1.0...v1.2.0
[1.1.0]: https://github.com/skornehl/ha-vicare-extras/compare/v1.0.0...v1.1.0
[1.0.0]: https://github.com/skornehl/ha-vicare-extras/compare/v0.8.0...v1.0.0
[0.8.0]: https://github.com/skornehl/ha-vicare-extras/compare/v0.7.2...v0.8.0
[0.7.2]: https://github.com/skornehl/ha-vicare-extras/compare/v0.7.1...v0.7.2
[0.7.1]: https://github.com/skornehl/ha-vicare-extras/compare/v0.7.0...v0.7.1
[0.7.0]: https://github.com/skornehl/ha-vicare-extras/compare/v0.6.3...v0.7.0
[0.6.3]: https://github.com/skornehl/ha-vicare-extras/compare/v0.6.2...v0.6.3
[0.6.2]: https://github.com/skornehl/ha-vicare-extras/compare/v0.6.1...v0.6.2
[0.6.1]: https://github.com/skornehl/ha-vicare-extras/compare/v0.6.0...v0.6.1
[0.6.0]: https://github.com/skornehl/ha-vicare-extras/compare/v0.5.3...v0.6.0
[0.5.3]: https://github.com/skornehl/ha-vicare-extras/compare/v0.5.2...v0.5.3
[0.5.2]: https://github.com/skornehl/ha-vicare-extras/compare/v0.5.1...v0.5.2
[0.5.1]: https://github.com/skornehl/ha-vicare-extras/compare/v0.4.0...v0.5.1
[0.4.0]: https://github.com/skornehl/ha-vicare-extras/compare/v0.3.1...v0.4.0
[0.3.1]: https://github.com/skornehl/ha-vicare-extras/compare/v0.3.0...v0.3.1
[0.3.0]: https://github.com/skornehl/ha-vicare-extras/compare/v0.2.2...v0.3.0
[0.2.2]: https://github.com/skornehl/ha-vicare-extras/compare/v0.2.1...v0.2.2
[0.2.1]: https://github.com/skornehl/ha-vicare-extras/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/skornehl/ha-vicare-extras/compare/v0.1.1...v0.2.0
[0.1.1]: https://github.com/skornehl/ha-vicare-extras/compare/v0.1.0...v0.1.1
[0.1.0]: https://github.com/skornehl/ha-vicare-extras/releases/tag/v0.1.0
[#2]: https://github.com/skornehl/ha-vicare-extras/pull/2
[#3]: https://github.com/skornehl/ha-vicare-extras/pull/3
[#4]: https://github.com/skornehl/ha-vicare-extras/pull/4
[#5]: https://github.com/skornehl/ha-vicare-extras/pull/5
[#6]: https://github.com/skornehl/ha-vicare-extras/pull/6
[#7]: https://github.com/skornehl/ha-vicare-extras/pull/7
[#8]: https://github.com/skornehl/ha-vicare-extras/pull/8
[#9]: https://github.com/skornehl/ha-vicare-extras/pull/9
[#10]: https://github.com/skornehl/ha-vicare-extras/pull/10
[#11]: https://github.com/skornehl/ha-vicare-extras/pull/11
[#12]: https://github.com/skornehl/ha-vicare-extras/pull/12
[#14]: https://github.com/skornehl/ha-vicare-extras/pull/14
[#15]: https://github.com/skornehl/ha-vicare-extras/pull/15
[#16]: https://github.com/skornehl/ha-vicare-extras/pull/16
[#17]: https://github.com/skornehl/ha-vicare-extras/pull/17
[#18]: https://github.com/skornehl/ha-vicare-extras/pull/18
[#20]: https://github.com/skornehl/ha-vicare-extras/pull/20
[#22]: https://github.com/skornehl/ha-vicare-extras/pull/22
[#25]: https://github.com/skornehl/ha-vicare-extras/pull/25
[#26]: https://github.com/skornehl/ha-vicare-extras/pull/26
[#29]: https://github.com/skornehl/ha-vicare-extras/pull/29
[#30]: https://github.com/skornehl/ha-vicare-extras/pull/30
[#32]: https://github.com/skornehl/ha-vicare-extras/pull/32
[#34]: https://github.com/skornehl/ha-vicare-extras/pull/34
[#38]: https://github.com/skornehl/ha-vicare-extras/pull/38
[#40]: https://github.com/skornehl/ha-vicare-extras/pull/40
[#42]: https://github.com/skornehl/ha-vicare-extras/pull/42
[#44]: https://github.com/skornehl/ha-vicare-extras/pull/44
[#50]: https://github.com/skornehl/ha-vicare-extras/pull/50
[#52]: https://github.com/skornehl/ha-vicare-extras/pull/52
[#53]: https://github.com/skornehl/ha-vicare-extras/pull/53
[#55]: https://github.com/skornehl/ha-vicare-extras/pull/55
[#56]: https://github.com/skornehl/ha-vicare-extras/pull/56
[#59]: https://github.com/skornehl/ha-vicare-extras/pull/59
[#60]: https://github.com/skornehl/ha-vicare-extras/pull/60
[#61]: https://github.com/skornehl/ha-vicare-extras/pull/61
[#62]: https://github.com/skornehl/ha-vicare-extras/pull/62
[#63]: https://github.com/skornehl/ha-vicare-extras/pull/63
[#66]: https://github.com/skornehl/ha-vicare-extras/pull/66
[#70]: https://github.com/skornehl/ha-vicare-extras/pull/70
[#71]: https://github.com/skornehl/ha-vicare-extras/pull/71
[#75]: https://github.com/skornehl/ha-vicare-extras/pull/75
[#76]: https://github.com/skornehl/ha-vicare-extras/pull/76
[#77]: https://github.com/skornehl/ha-vicare-extras/pull/77
[#78]: https://github.com/skornehl/ha-vicare-extras/pull/78
[#81]: https://github.com/skornehl/ha-vicare-extras/pull/81
[#82]: https://github.com/skornehl/ha-vicare-extras/pull/82
[#87]: https://github.com/skornehl/ha-vicare-extras/pull/87
[#88]: https://github.com/skornehl/ha-vicare-extras/pull/88
[#93]: https://github.com/skornehl/ha-vicare-extras/pull/93
[#94]: https://github.com/skornehl/ha-vicare-extras/pull/94
[#97]: https://github.com/skornehl/ha-vicare-extras/pull/97
[#99]: https://github.com/skornehl/ha-vicare-extras/pull/99
[#105]: https://github.com/skornehl/ha-vicare-extras/pull/105
[#110]: https://github.com/skornehl/ha-vicare-extras/pull/110
[#112]: https://github.com/skornehl/ha-vicare-extras/pull/112
[#113]: https://github.com/skornehl/ha-vicare-extras/pull/113
[#115]: https://github.com/skornehl/ha-vicare-extras/pull/115
[#119]: https://github.com/skornehl/ha-vicare-extras/pull/119
[#121]: https://github.com/skornehl/ha-vicare-extras/pull/121
[#124]: https://github.com/skornehl/ha-vicare-extras/pull/124
[#126]: https://github.com/skornehl/ha-vicare-extras/pull/126
[#127]: https://github.com/skornehl/ha-vicare-extras/pull/127
[#132]: https://github.com/skornehl/ha-vicare-extras/pull/132
