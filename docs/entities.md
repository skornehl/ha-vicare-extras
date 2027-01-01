# Entities

[README](../README.md) · [All pages](README.md)

What each entity shows and which feature of the Viessmann API is behind it.

## Sensors

Enabled by default:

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
| Connection (diagnostic, one per device) | `gateway.devices`: whether the gateway reports the device as online |

Burner stops come in two windows: "total" counts since the counter reset,
"last stops" covers the most recent stops, not a time span, so it can go
down. The same features also report the burner runtime in seconds over both
windows (`timeAllStops`, `timeLastStops`). These are duration sensors ("Burner
runtime"), disabled by default.

Each schedule also has a sensor *Schedule … today* with today's slots.

*Connection* shows what Viessmann reports, for example for a wireless room
control or a radiator thermostat with an empty battery. How long a lost
connection takes to show up there is not known. A device can also be reported
offline while its values still arrive. When the gateway itself is not reachable,
the entity goes unavailable like all others.
A device the gateway does not list, or that the core leaves out (for example
`E3_RoomControl_One_522`), has no *Connection*. Before Home Assistant
2026.10 the core does not read that list together with most devices, so a room
control or a radiator thermostat has none there. For a message when a device is
offline, see
[Notification when a device is offline](actions.md#notification-when-a-device-is-offline).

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

## More data points

From the Viessmann data point list. The right column says what the entity
means according to Viessmann.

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
| Cooling hysteresis activation / deactivation threshold circuit N (diagnostic) | `heating.circuits.N.cooling.hysteresis` | with the unit the device reports |
| COP photovoltaic | `heating.cop.photovoltaic` | the heat pump's own figure, by its name for operation with photovoltaic power. It replaces `heating.cop.green`; how it is calculated is not known. It was 0 in all public data seen so far |
| SEER cooling | `heating.seer.cooling` | seasonal energy efficiency ratio of cooling, reported by the heat pump |
| Defrosting thermal energy | `heating.outdoor.defrosting.thermalEnergy` | thermal energy of defrosting the outdoor unit, with the unit the device reports. Whether it is the last defrosting or a total is not known, so it has no long-term statistics |
| Solar yield total | `heating.solar.power.cumulativeProduced` | total yield of the solar thermal system, with the unit the device reports. Day, week, month and year are in the core |
| Secondary circulation pump circuit N, dew point detector circuit N (diagnostic) | `heating.circuits.N.circulation.secondaryPump`, `.sensors.humidity.dewpoint` | |
| Room temperature sensor status circuit N (diagnostic) | `heating.circuits.N.sensors.temperature.room`, property `status` | whether the room temperature sensor of the circuit is connected, as reported by Viessmann: `connected`, on other temperature sensors also `notConnected` and `error`. The temperature itself is in the core |
| Schedule hot water circuit N (+ today) | `heating.circuits.N.dhw.schedule` | hot water schedule of one circuit |

Some property names are only known from Viessmann's description. Such an entity
is created only when the property it reads is there; otherwise the feature
stays a generic diagnostic.

A circuit that does not report `status` gets no *Room temperature sensor
status*. In automations check whether it is `connected`; it is not known which
other values a room sensor reports. It stayed `connected` when a Vitotrol 100-E
had no batteries, so use *Connection* of the room control for that.

## Other data points

Every other enabled feature property that the core integration does not
cover is created as a **disabled diagnostic entity**, so everything the API
reports is reachable. Excluded on purpose: `device.setDefaultValues`
(factory reset), house location, daylight saving, serial numbers.

What the core integration covers is derived from the PyViCare getters it
calls, last updated for Home Assistant 2026.12.2 (heat pumps, buffers,
ventilation, solar, ESS, TRVs, rooms, water softeners).

## Controls

Every command is validated against the definition the API ships with the
feature (`isExecutable`, min/max/stepping/enum/regEx, schedule rules) before
it is sent. One command costs one API call plus one refresh.

| Entity | Command |
|---|---|
| Switch *Legionella protection* | `heating.dhw.hygiene` `setEnabled` |
| Button *Start legionella protection now* | `heating.dhw.hygiene` `activate` |
| Number *Legionella protection temperature* | `heating.dhw.temperature.hygiene` `setTemperature` |
| Select *Legionella protection day* (daily or a weekday) + Time *Legionella protection start time* (10-minute steps) | `heating.dhw.hygiene.trigger` `triggerDaily` / `triggerOncePerWeek` |
| Switch *Hold schedule program circuit N*: keeps the program the schedule started running until switched off | `heating.circuits.N.operating.programs.forcedLastFromSchedule` `activate` / `deactivate` |

A legionella trigger that runs on several (but not all) weekdays, set in the
ViCare app, shows no day option; changing only its time is refused instead of
silently turning it into a daily trigger.

Holidays, schedules and every other command are [actions](actions.md#actions).
